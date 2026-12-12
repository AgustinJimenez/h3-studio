import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AudioWaveform, HelpCircle, Plus, Scissors, Sparkles, Upload, X } from "lucide-react";
import { api, referencePreviewUrl } from "../lib/api";
import { useRenderClipStills } from "../lib/queries";
import ReferenceThumb from "./ReferenceThumb";
import TrimEditor from "./TrimEditor";
import type { Character, Clip } from "../schemas";

type RefType = "image" | "video" | "audio";
type Item = NonNullable<Clip["reference_list"]>["items"][number];
const OUTFIT_NOTE = "wardrobe and outfit";
const ACCEPT: Record<RefType, string> = { image: "image/*", video: "video/*", audio: "audio/*" };
const HELP: Record<RefType, string> = {
  image: "Faces, outfits, places and props. Each is cited in the prompt by the tag on its thumbnail.",
  video: "Movement or camera references, 2-15 s each; H3 takes at most 2 (15 s together).",
  audio: "Voices, 2-15 s each; H3 takes at most 2 and needs at least as many images/videos as audio files.",
};

function mmss(seconds: number) {
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
}

function Tag({ item }: { item: Item }) {
  return <span className="pointer-events-none absolute bottom-1 left-1 rounded bg-black/70 px-1 font-mono text-[10px] text-white">{item.tag.replace(/[<>]/g, "")}</span>;
}

// The clip's references, as in the design: Image / Video / Audio sections with counts against H3's limits, compact
// thumbnails tagged with the tag the prompt uses (<Picture 3>...; numbered by the backend, prompt.clip_reference_list,
// exactly as generation numbers them), and the actions next to each section. New files go to this shot only, or to a
// character or place in the shot (then every clip with that character gets them).
export default function ClipReferencesPanel({
  videoId,
  clip,
  characters,
  onUpdate,
}: {
  videoId: string;
  clip: Clip;
  characters: Character[];
  onUpdate: (body: Partial<Clip>) => void;
}) {
  const qc = useQueryClient();
  const renderStills = useRenderClipStills(videoId);
  // Whose voice an audio file is, when the shot has more than one person (asked before the file picker opens).
  const [voiceOf, setVoiceOf] = useState("");
  const [askVoice, setAskVoice] = useState(false);
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<{ video: string; audio: string }>({ video: "", audio: "" });
  const [trimming, setTrimming] = useState<RefType | "">("");
  const [durations, setDurations] = useState<Record<string, number>>({});
  const fileInput = useRef<HTMLInputElement>(null);
  const [uploadType, setUploadType] = useState<RefType>("image");
  const [jump, setJump] = useState<RefType>("image");
  const list = clip.reference_list;
  const items = list?.items ?? [];
  const activeIds = clip.active_character_ids ?? characters.map((c) => c.id);
  const inShot = characters.filter((c) => activeIds.includes(c.id));
  const voices = inShot.filter((c) => c.kind !== "environment");
  const frameInput = useRef<HTMLInputElement>(null);
  const [frameKind, setFrameKind] = useState<"first_frame" | "last_frame">("first_frame");

  function pickFrame(kind: "first_frame" | "last_frame") {
    setFrameKind(kind);
    setTimeout(() => frameInput.current?.click(), 0);
  }

  // A picked image becomes the clip's first or last frame: uploaded into the clip like any new file, then given the role
  // (which takes it back out of the shot references, and turns Bridge off for a last frame).
  async function uploadFrame(file: File) {
    setBusy(true);
    try {
      const updated = await api.uploadShotReference(videoId, clip.id, file, "");
      const added = updated.shot_references[updated.shot_references.length - 1];
      if (!added) throw new Error("the upload did not come back");
      await api.setReferenceRole(clip.id, { path: added.path, role: frameKind });
      qc.invalidateQueries({ queryKey: ["video", videoId] });
      toast.success(frameKind === "first_frame" ? "First frame set: the clip opens on it" : "Last frame set: the clip ends on it");
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setBusy(false);
      if (frameInput.current) frameInput.current.value = "";
    }
  }

  // New images and videos land as shot references of this clip (they touch nothing else); the role menu on a thumbnail
  // then makes one an identity, outfit, place, first or last frame. Audio is a voice, so it goes to a person.
  function pick(type: RefType, person?: string) {
    if (type === "audio") {
      if (!voices.length) {
        toast.error("Add a person to this shot to attach a voice.");
        return;
      }
      if (!person && voices.length > 1) {
        setAskVoice(true);
        return;
      }
      setVoiceOf(person ?? voices[0].id);
      setAskVoice(false);
    }
    setUploadType(type);
    setTimeout(() => fileInput.current?.click(), 0);
  }

  async function upload(file: File) {
    setBusy(true);
    const person = characters.find((c) => c.id === voiceOf);
    try {
      if (uploadType === "audio" && person) await api.uploadReference(videoId, person.id, "audio", file, "");
      else await api.uploadShotReference(videoId, clip.id, file, "");
      qc.invalidateQueries({ queryKey: ["video", videoId] });
      toast.success(
        uploadType === "audio" ? `Voice added to ${person?.name}` : "Added to this shot. Change its role from the menu under it.",
      )
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function trim(item: Item, start: number, end: number) {
    setBusy(true);
    try {
      if (item.owner_kind === "shot") await api.trimShotReference(clip.id, item.ref_id as string, start, end);
      else await api.trimCharacterReference(videoId, item.character_id as string, item.ref_id as string, start, end);
      qc.invalidateQueries({ queryKey: ["video", videoId] });
      setTrimming("");
      toast.success(`Cut to ${start.toFixed(1)}–${end.toFixed(1)} s (the original file is kept)`);
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const FRAME_KINDS = ["first_frame", "last_frame", "bridge"];
  const people = characters.filter((c) => c.kind !== "environment");
  const places = characters.filter((c) => c.kind === "environment");

  // The role an image has now, as a value of the role menu ("identity:<character id>", "shot", "first_frame"...).
  function roleOf(item: Item): string {
    if (item.owner_kind === "first_frame" || item.owner_kind === "last_frame") return item.owner_kind;
    if (item.owner_kind === "shot") return "shot";
    if (item.owner_kind === "place") return `place:${item.character_id}`;
    if (item.owner_kind === "person") return `${item.role === OUTFIT_NOTE ? "outfit" : item.role === "identity" ? "identity" : "custom"}:${item.character_id}`;
    return "";
  }

  async function assignRole(item: Item, value: string) {
    if (!item.path || !value || value === roleOf(item)) return;
    const [role, characterId] = value.split(":");
    try {
      await api.setReferenceRole(clip.id, {
        path: item.path,
        role,
        character_id: characterId || null,
        from_character_id: item.owner_kind === "person" || item.owner_kind === "place" ? item.character_id : null,
        note: role === "shot" && item.owner_kind === "shot" ? item.role : "",
      });
      qc.invalidateQueries({ queryKey: ["video", videoId] });
    } catch (err) {
      toast.error((err as Error).message);
    }
  }

  function roleMenu(item: Item) {
    if (!item.path || item.type !== "image") return null;
    const current = roleOf(item);
    return (
      <select
        className="mt-0.5 w-full px-1 py-0.5 text-[10px]"
        value={current}
        title="What this image is for in this clip"
        onChange={(e) => assignRole(item, e.target.value)}
      >
        {current.startsWith("custom:") && <option value={current}>{item.role} ({item.owner})</option>}
        {people.map((c) => [
          <option key={`i${c.id}`} value={`identity:${c.id}`}>
            Identity · {c.name}
          </option>,
          <option key={`o${c.id}`} value={`outfit:${c.id}`}>
            Outfit · {c.name}
          </option>,
        ])}
        {places.map((c) => (
          <option key={`p${c.id}`} value={`place:${c.id}`}>
            Place · {c.name}
          </option>
        ))}
        <option value="shot">Shot reference (this clip)</option>
        <option value="first_frame">First frame</option>
        <option value="last_frame">Last frame</option>
      </select>
    );
  }

  const removable = (item: Item) => item.owner_kind === "shot" && !!item.ref_id;
  const remove = (item: Item) => onUpdate({ shot_references: clip.shot_references.filter((r) => r.id !== item.ref_id) });
  const title = (item: Item) =>
    `${item.tag} · ${item.owner}${item.subject ? ` ${item.subject}` : ""}\n${item.role}${item.owner_kind === "person" || item.owner_kind === "place" ? `\n(in every clip with ${item.owner})` : ""}`;
  const of = (type: RefType) => items.filter((i) => i.type === type);
  const selectedItem = (type: "video" | "audio") => of(type).find((i) => i.tag === selected[type]);
  const trimmable = (item?: Item) => !!item?.ref_id && (item.owner_kind === "shot" || item.owner_kind === "person");

  function header(type: RefType, label: string) {
    const n = list?.counts[type] ?? 0;
    const limit = type === "image" ? null : (list?.limits[type] ?? 2);
    return (
      <div className="mb-1.5 flex items-center justify-between text-sm">
        <span className="flex items-center gap-1.5 font-medium text-text-h">
          {label}
          {limit != null && <span className="text-xs font-normal text-text-muted">(up to {limit})</span>}
          <span title={HELP[type]} className="text-text-muted">
            <HelpCircle size={13} />
          </span>
        </span>
        <span className={`text-xs ${limit != null && n > limit ? "text-danger" : "text-text-muted"}`}>{limit != null ? `${n} / ${limit}` : n}</span>
      </div>
    );
  }

  const removeButton = (item: Item) =>
    removable(item) && (
      <button
        type="button"
        title="Remove from this shot"
        onClick={(e) => {
          e.stopPropagation();
          remove(item);
        }}
        className="absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full border-0 bg-black/70 p-0 text-white"
      >
        <X size={11} />
      </button>
    );

  return (
    <div className="flex flex-col gap-3">
      <span className="text-base font-semibold text-text-h">
        References <span className="text-xs font-normal text-text-muted">(as sent to H3)</span>
      </span>

      {/* As in the design: tabs that jump to each section while all three stay visible. */}
      <div className="grid grid-cols-3 gap-1 rounded-lg border border-border p-1 text-xs">
        {(
          [
            ["image", "Images"],
            ["video", "Videos"],
            ["audio", "Audio"],
          ] as [RefType, string][]
        ).map(([type, label]) => (
          <button
            key={type}
            type="button"
            onClick={() => {
              setJump(type);
              document.getElementById(`refs-${type}-${clip.id}`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
            }}
            className={`py-1 text-xs ${jump === type ? "border-accent bg-accent/20 text-text-h" : "border-transparent bg-transparent text-text-muted"}`}
          >
            {label} <span className="opacity-60">{list?.counts[type] ?? 0}</span>
          </button>
        ))}
      </div>

      <input ref={frameInput} type="file" className="hidden" accept="image/*" onChange={(e) => e.target.files?.[0] && uploadFrame(e.target.files[0])} />
      <input ref={fileInput} type="file" className="hidden" accept={ACCEPT[uploadType]} onChange={(e) => e.target.files?.[0] && upload(e.target.files[0])} />

      {(list?.warnings ?? []).map((w) => (
        <div key={w} className="rounded border border-danger px-2 py-1 text-xs text-danger">
          {w}
        </div>
      ))}

      {/* Frames: the images the clip opens and ends on (H3 image_start / image_end), apart from the references. */}
      <section className="panel p-2.5">
        <div className="mb-1.5 flex items-center justify-between text-sm">
          <span className="flex items-center gap-1.5 font-medium text-text-h">
            Frames
            <span title="The clip opens exactly on the first frame and ends exactly on the last one. An image used here is not also sent as a reference in this clip." className="text-text-muted">
              <HelpCircle size={13} />
            </span>
          </span>
        </div>
        <div className="grid grid-cols-2 gap-2">
          {(["first_frame", "last_frame"] as const).map((kind) => {
            const item = items.find((i) => i.owner_kind === kind || (kind === "last_frame" && i.owner_kind === "bridge"));
            const label = kind === "first_frame" ? "First frame" : "Last frame";
            return (
              <div key={kind} title={item ? title(item) : undefined}>
                <div className="relative">
                  {item?.path ? (
                    <ReferenceThumb type="image" path={item.path} size="fill" />
                  ) : (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => pickFrame(kind)}
                      title={`Choose an image file: the clip ${kind === "first_frame" ? "opens" : "ends"} exactly on it`}
                      className="flex aspect-video w-full flex-col items-center justify-center gap-1 rounded border-2 border-dashed border-border bg-transparent px-1 text-center text-[10px] text-text-muted hover:border-accent hover:text-text-h"
                    >
                      <Upload size={16} />
                      {item?.owner_kind === "bridge" ? "next clip's first frame (Bridge) · click to use your own" : `Choose ${label.toLowerCase()}`}
                    </button>
                  )}
                  {item?.path && (
                    <button
                      type="button"
                      disabled={busy}
                      title={`Replace the ${label.toLowerCase()} with another image file`}
                      onClick={() => pickFrame(kind)}
                      className="absolute left-1 top-1 flex h-5 items-center gap-0.5 rounded-full border-0 bg-black/70 px-1.5 text-[10px] text-white"
                    >
                      <Upload size={10} /> Replace
                    </button>
                  )}
                  {item && <Tag item={item} />}
                  {item?.path && (
                    <button
                      type="button"
                      title={`No ${label.toLowerCase()}`}
                      onClick={() => onUpdate(kind === "first_frame" ? { start_frame_path: "" } : { end_frame_path: "" })}
                      className="absolute right-1 top-1 flex h-5 w-5 items-center justify-center rounded-full border-0 bg-black/70 p-0 text-white"
                    >
                      <X size={11} />
                    </button>
                  )}
                </div>
                <div className="mt-0.5 text-[10px] opacity-70">{label}</div>
                {item?.path && roleMenu(item)}
              </div>
            );
          })}
        </div>
      </section>

      {/* Images */}
      <section id={`refs-image-${clip.id}`} className="panel scroll-mt-20 p-2.5">
        {header("image", "Image References")}
        <div className="grid grid-cols-3 gap-1.5">
          {of("image").filter((item) => !FRAME_KINDS.includes(item.owner_kind)).map((item, i) => (
            <div key={`${item.tag}-${i}`} title={title(item)}>
              <div className="relative">
                {item.path ? (
                  <ReferenceThumb type="image" path={item.path} size="fill" />
                ) : (
                  <span className="flex aspect-square w-full items-center justify-center rounded border border-dashed border-border text-center text-[9px] opacity-60">
                    at generation
                  </span>
                )}
                <Tag item={item} />
                {removeButton(item)}
              </div>
              <div className="mt-0.5 truncate text-[10px] opacity-70">{item.owner}</div>
              {roleMenu(item)}
            </div>
          ))}
        </div>
        <div className="mt-2 grid grid-cols-2 gap-1.5">
          <button type="button" disabled={busy} className="flex items-center justify-center gap-1 py-1.5 text-xs" onClick={() => pick("image")}>
            <Plus size={13} /> Add Images
          </button>
          <button
            type="button"
            disabled={renderStills.isPending}
            className="flex items-center justify-center gap-1 border-accent py-1.5 text-xs text-text-h"
            title="One H3 frame of this clip from exactly these references and the prompt (about a minute): see what they give before rendering the clip"
            onClick={() => renderStills.mutate({ clipId: clip.id, count: 1 })}
          >
            <Sparkles size={13} /> Generate Image from References
          </button>
        </div>
        {clip.stills.length > 0 && (
          <div className="mt-1 text-[11px] opacity-60">
            {clip.stills.filter((s) => s.status === "done").length} generated, see Image Tools
            {clip.stills.some((s) => s.status === "queued" || s.status === "running") ? " · rendering…" : ""}
          </div>
        )}
      </section>

      {/* Videos */}
      <section id={`refs-video-${clip.id}`} className="panel scroll-mt-20 p-2.5">
        {header("video", "Video References")}
        {of("video").length > 0 && (
          <div className="grid grid-cols-3 gap-1.5">
            {of("video").map((item, i) => (
              <button
                key={`${item.tag}-${i}`}
                type="button"
                title={title(item)}
                onClick={() => setSelected((s) => ({ ...s, video: s.video === item.tag ? "" : item.tag }))}
                className={`relative overflow-hidden rounded border-2 bg-black p-0 ${selected.video === item.tag ? "border-accent" : "border-transparent"}`}
              >
                {item.path ? (
                  <video
                    src={referencePreviewUrl(item.path) ?? undefined}
                    muted
                    preload="metadata"
                    className="aspect-video w-full object-cover"
                    onLoadedMetadata={(e) => {
                      const d = e.currentTarget.duration;
                      setDurations((prev) => ({ ...prev, [item.tag]: d }));
                    }}
                  />
                ) : (
                  <span className="flex aspect-video w-full items-center justify-center text-[9px] opacity-60">at generation</span>
                )}
                <Tag item={item} />
                {durations[item.tag] != null && (
                  <span className="absolute bottom-1 right-1 rounded bg-black/70 px-1 text-[10px] text-white">{mmss(durations[item.tag])}</span>
                )}
                {removeButton(item)}
              </button>
            ))}
          </div>
        )}
        {trimming === "video" && selectedItem("video")?.path && (
          <div className="mt-2">
            <TrimEditor
              type="video"
              path={selectedItem("video")!.path as string}
              saving={busy}
              onCancel={() => setTrimming("")}
              onSave={(a, b) => trim(selectedItem("video")!, a, b)}
            />
          </div>
        )}
        <div className="mt-2 grid grid-cols-2 gap-1.5">
          <button type="button" disabled={busy} className="flex items-center justify-center gap-1 py-1.5 text-xs" onClick={() => pick("video")}>
            <Plus size={13} /> Add Videos
          </button>
          <button
            type="button"
            className="flex items-center justify-center gap-1 py-1.5 text-xs"
            disabled={!trimmable(selectedItem("video"))}
            title={selectedItem("video") ? "Cut the selected video to the part that matters (2-15 s)" : "Select a video first"}
            onClick={() => setTrimming(trimming === "video" ? "" : "video")}
          >
            <Scissors size={13} /> Trim
          </button>
        </div>
      </section>

      {/* Audio */}
      <section id={`refs-audio-${clip.id}`} className="panel scroll-mt-20 p-2.5">
        {header("audio", "Audio References")}
        <div className="grid grid-cols-3 gap-1.5">
          {of("audio").map((item, i) => (
            <button
              key={`${item.tag}-${i}`}
              type="button"
              title={title(item)}
              onClick={() => setSelected((s) => ({ ...s, audio: s.audio === item.tag ? "" : item.tag }))}
              className={`flex flex-col items-start gap-0.5 rounded border-2 bg-bg p-1.5 text-left ${selected.audio === item.tag ? "border-accent" : "border-border"}`}
            >
              <AudioWaveform size={22} className="text-accent" />
              <span className="w-full truncate text-[10px]">{item.path?.split(/[\\/]/).pop()}</span>
              <span className="text-[10px] opacity-60">
                {item.tag.replace(/[<>]/g, "")} · {item.owner}
              </span>
            </button>
          ))}
          <button
            type="button"
            disabled={busy}
            onClick={() => pick("audio")}
            className="flex min-h-[4.5rem] flex-col items-center justify-center gap-1 rounded border-2 border-dashed border-border bg-transparent text-[11px]"
          >
            <AudioWaveform size={18} className="opacity-60" />
            Add Audio
          </button>
        </div>
        {askVoice && (
          <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs">
            <span className="opacity-75">Whose voice?</span>
            {voices.map((c) => (
              <button key={c.id} type="button" className="px-2 py-0.5 text-xs" onClick={() => pick("audio", c.id)}>
                {c.name}
              </button>
            ))}
            <button type="button" className="border-0 bg-transparent p-0 text-xs opacity-60" onClick={() => setAskVoice(false)}>
              cancel
            </button>
          </div>
        )}
        {selectedItem("audio")?.path && trimming !== "audio" && (
          <div className="mt-2 flex items-center gap-1.5">
            <audio src={referencePreviewUrl(selectedItem("audio")!.path) ?? undefined} controls className="h-8 min-w-0 flex-1" />
            {trimmable(selectedItem("audio")) && (
              <button type="button" className="flex items-center gap-1 py-1 text-xs" onClick={() => setTrimming("audio")}>
                <Scissors size={12} /> Trim
              </button>
            )}
          </div>
        )}
        {trimming === "audio" && selectedItem("audio")?.path && (
          <div className="mt-2">
            <TrimEditor
              type="audio"
              path={selectedItem("audio")!.path as string}
              saving={busy}
              onCancel={() => setTrimming("")}
              onSave={(a, b) => trim(selectedItem("audio")!, a, b)}
            />
          </div>
        )}
      </section>
    </div>
  );
}
