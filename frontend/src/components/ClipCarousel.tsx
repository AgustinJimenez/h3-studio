import { useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronLeft, ChevronRight, Eye, Link2, Plus, RefreshCw, Sparkles } from "lucide-react";
import { api, mediaUrl, referencePreviewUrl } from "../lib/api";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import FramesSelect from "./FramesSelect";
import { useRenderClipStills } from "../lib/queries";
import {
  wordCount,
  wordCountClass,
  WORD_TARGET_MIN,
  WORD_TARGET_MAX,
} from "../lib/wordCount";
import StatusBadge from "./StatusBadge";
import GenerationParams from "./GenerationParams";
import ShotPromptEditor from "./ShotPromptEditor";
import VideoPlayer from "./VideoPlayer";
import type { Clip, ModelTag, Character } from "../schemas";
import { jobTargetDomId, useFocusTarget } from "../lib/jobFocus";
import ClipOpeningField from "./ClipOpeningField";
import ControlVideoField from "./ControlVideoField";
import ClipHistory from "./ClipHistory";
import ClipUpscale, { isUpscaleCurrent } from "./ClipUpscale";
import ClipQualityField, { ClipAdvancedFields, advancedSummary } from "./ClipQualityField";
import ClipCastField from "./ClipCastField";
import ClipTimeline from "./ClipTimeline";
import ClipPresetField from "./ClipPresetField";
import ClipLoraField from "./ClipLoraField";
import ClipReferencesPanel from "./ClipReferencesPanel";
import ClipSidePanel from "./ClipSidePanel";
import { formatFrames, renderedFrames } from "../lib/frames";

// Solid fill + white text, same treatment as StatusBadge elsewhere in the
// app -- a dark outline-only ring read as murky/low-contrast on the dark
// background (bg-alt is near-black), a solid fill doesn't have that problem.
const STATUS_FILL: Record<string, string> = {
  draft: "bg-status-draft",
  queued: "bg-status-queued",
  running: "bg-status-running",
  done: "bg-status-done",
  failed: "bg-status-failed",
};

type ClipFieldsHandlers = {
  onUpdate: (clipId: string, body: Partial<Clip>) => void;
  onGenerate: (clipId: string) => void;
  onAnalyze: (clipId: string) => void;
  onDelete: (clipId: string) => void;
};

// The clip's own video, with the same own-segment/full-chain toggle the List
// view's ClipRow has. Self-contained (owns its own previewFull state) so it
// can be reused unmodified for both the current clip and every peeking
// neighbor in the row.
function ClipVideoBlock({
  clip,
  selected = true,
  widthRem = 28,
}: {
  clip: Clip;
  selected?: boolean;
  widthRem?: number; // the player's widest size (the three-column layout gives it more room)
}) {
  const [previewFull, setPreviewFull] = useState(false);
  // Once a FlashVSR upscale exists the player shows it by default; it is made from the full output, so no own-segment toggle there.
  const upscaledUrl = isUpscaleCurrent(clip) ? clip.upscale?.output_url : null;
  const [showUpscaled, setShowUpscaled] = useState(true);
  const upscaled = !!upscaledUrl && showUpscaled;
  const hasOwnSegment =
    !!clip.own_segment_url && clip.own_segment_url !== clip.output_url;
  const previewUrl = upscaled
    ? upscaledUrl
    : previewFull || !hasOwnSegment
      ? clip.output_url
      : clip.own_segment_url;
  // The player takes the clip's own shape (from its render size) so a portrait clip is not letterboxed inside a 16:9 box.
  const size = /^(\d+)x(\d+)$/.exec(
    String(clip.last_generation_settings?.resolution ?? ""),
  );
  const ratio = size ? Number(size[1]) / Number(size[2]) : 16 / 9;
  const box = {
    aspectRatio: ratio,
    height: `min(74vh, ${widthRem / ratio}rem)`,
    width: "auto",
    maxWidth: "100%",
  } as const;

  if (!previewUrl) {
    // Nothing rendered yet: the clip's number, not an image (a first frame or still here read as a finished take).
    const generating = clip.status === "running" || clip.status === "queued";
    const stills = clip.stills.filter((st) => st.status === "done").length;
    return (
      <div
        style={box}
        className="mx-auto flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border bg-bg-alt/50"
      >
        <span className="text-7xl font-bold leading-none text-text-muted opacity-60">{clip.order + 1}</span>
        <span className="text-sm text-text-muted">{generating ? "Generating…" : "Not generated yet"}</span>
        {(clip.start_frame_path || stills > 0) && (
          <span className="text-xs text-text-muted opacity-70">
            {clip.start_frame_path ? "Opens on a chosen first frame" : `${stills} still${stills > 1 ? "s" : ""}`} · see Image Tools
          </span>
        )}
      </div>
    );
  }
  return (
    <div className="flex flex-col items-center gap-1">
      {upscaledUrl && selected && (
        <div className="flex items-center gap-1 text-xs">
          <button
            type="button"
            className={`py-0.5 text-xs ${upscaled ? "" : "opacity-60"}`}
            onClick={() => setShowUpscaled(true)}
          >
            Upscaled
          </button>
          <button
            type="button"
            className={`py-0.5 text-xs ${upscaled ? "opacity-60" : ""}`}
            onClick={() => setShowUpscaled(false)}
          >
            Original
          </button>
          {upscaled && hasOwnSegment && (
            <span className="text-text-muted">full output</span>
          )}
        </div>
      )}
      <VideoPlayer
        key={previewUrl}
        className="mx-auto rounded"
        style={box}
        src={mediaUrl(previewUrl)}
        controls={selected}
        showResolution
      />
      {hasOwnSegment && !upscaled && (
        <button onClick={() => setPreviewFull(!previewFull)}>
          {previewFull
            ? "Show this clip's own segment only"
            : "Show full chain up to this clip"}
        </button>
      )}
    </div>
  );
}

// Seed, frames and the actions of one clip, under its prompt.
function ClipActions({
  clip,
  anyActive,
  analyzing,
  onUpdate,
  onGenerate,
  onAnalyze,
  onDelete,
  onExtend,
}: {
  clip: Clip;
  anyActive: boolean;
  analyzing: boolean;
  onExtend?: () => void;
} & ClipFieldsHandlers) {
  return (
    <div className="flex flex-wrap items-end gap-3">
      <label className="flex flex-col gap-1 text-xs text-text-muted">
        Seed
        <input
          className="w-28"
          type="number"
          value={clip.seed}
          onChange={(e) => onUpdate(clip.id, { seed: Number(e.target.value) })}
        />
      </label>
      <label className="flex flex-col gap-1 text-xs text-text-muted">
        Length
        <FramesSelect value={clip.video_length} onChange={(n) => onUpdate(clip.id, { video_length: n })} />
      </label>
      <span className="ml-auto flex items-center gap-2 pb-0.5">
        <button disabled={anyActive} onClick={() => onGenerate(clip.id)}>
          {clip.status === "done" ? "Regenerate" : "Generate"}
        </button>
        {onExtend && (
          <button
            type="button"
            onClick={onExtend}
            title="Add a clip right after this one that continues it (same cast, size and model; no cut). Nothing is generated."
          >
            Extend
          </button>
        )}
        {clip.status === "done" && (
          <button
            disabled={anyActive || analyzing}
            onClick={() => onAnalyze(clip.id)}
            title="Check for duplicated/cloned people, ghosting artifacts, and voice consistency"
          >
            {analyzing
              ? "Analyzing…"
              : clip.qa_report
                ? "Re-analyze"
                : "Analyze"}
          </button>
        )}
        <button
          className="border-0 bg-transparent p-0 text-xs text-danger"
          onClick={() => onDelete(clip.id)}
        >
          Delete
        </button>
      </span>
    </div>
  );
}

// The row under the player, as in the design: Preview (a one-frame H3 still, ~1 min), Generate, Extend (a continuing
// clip right after this one) and Continue ▾ (the three ways to add the next shot). Nothing here runs by itself.
function ActionRow({
  videoId,
  clip,
  anyActive,
  analyzing,
  onGenerate,
  onAnalyze,
  onDelete,
  onAdded,
}: {
  videoId: string;
  clip: Clip;
  anyActive: boolean;
  analyzing: boolean;
  onGenerate: (clipId: string) => void;
  onAnalyze: (clipId: string) => void;
  onDelete: (clipId: string) => void;
  onAdded: (message: string) => void;
}) {
  const renderStills = useRenderClipStills(videoId);
  const [menu, setMenu] = useState(false);
  const menuRef = useRef<HTMLSpanElement>(null);
  // Close the Continue menu on a click anywhere else.
  useEffect(() => {
    if (!menu) return;
    const close = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setMenu(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [menu]);
  const seconds = (renderedFrames(clip.video_length) / 24).toFixed(1);
  const done = clip.status === "done" && !!clip.output_path;

  async function add(mode: "continue" | "last_frame" | "new") {
    setMenu(false);
    try {
      await api.extendClip(clip.id, mode);
      onAdded(
        mode === "continue"
          ? `Clip ${clip.order + 2} added: it continues this one (no cut)`
          : mode === "last_frame"
            ? `Clip ${clip.order + 2} added: a cut that opens on this clip's last frame`
            : `Clip ${clip.order + 2} added: the next shot`,
      );
    } catch (err) {
      toast.error((err as Error).message);
    }
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      <button
        type="button"
        disabled={renderStills.isPending}
        onClick={() => renderStills.mutate({ clipId: clip.id, count: 1 })}
        className="flex items-center gap-1.5 px-3 py-2"
        title="One H3 frame of this clip (about a minute): check the prompt and references before rendering it. See Image Tools."
      >
        <Eye size={15} /> Preview (still)
      </button>
      <button
        type="button"
        disabled={anyActive}
        onClick={() => onGenerate(clip.id)}
        className="btn-primary flex items-center gap-1.5 px-4 py-2 font-semibold"
      >
        <Sparkles size={15} /> {clip.status === "done" ? "Regenerate" : "Generate"} ({seconds} s)
      </button>
      <span className="ml-auto flex items-center gap-2">
        <button type="button" onClick={() => add("continue")} className="flex items-center gap-1.5 px-3 py-2" title="Add a clip right after this one that continues it (no cut)">
          <RefreshCw size={15} /> Extend
        </button>
        <span className="relative" ref={menuRef}>
          <button type="button" onClick={() => setMenu(!menu)} className="flex items-center gap-1.5 px-3 py-2">
            <Link2 size={15} /> Continue <ChevronDown size={14} />
          </button>
          {menu && (
            <span className="absolute right-0 top-full z-30 mt-1 flex w-72 flex-col overflow-hidden rounded-lg border border-border bg-bg-alt text-left text-sm shadow-lg">
              <button type="button" className="rounded-none border-0 bg-transparent px-3 py-2 text-left hover:bg-bg" onClick={() => add("continue")}>
                From last frame, no cut
                <span className="block text-[11px] text-text-muted">the camera carries on (video continuation)</span>
              </button>
              <button
                type="button"
                disabled={!done}
                className="rounded-none border-0 bg-transparent px-3 py-2 text-left hover:bg-bg disabled:opacity-40"
                onClick={() => add("last_frame")}
                title={done ? undefined : "This clip has no finished take yet"}
              >
                From last frame, as a cut
                <span className="block text-[11px] text-text-muted">a new shot that opens exactly on this clip's last frame</span>
              </button>
              <button type="button" className="rounded-none border-0 bg-transparent px-3 py-2 text-left hover:bg-bg" onClick={() => add("new")}>
                New shot
                <span className="block text-[11px] text-text-muted">independent; pick or render its first frame in Image Tools</span>
              </button>
            </span>
          )}
        </span>
        {clip.status === "done" && (
          <button type="button" disabled={anyActive || analyzing} onClick={() => onAnalyze(clip.id)} className="px-3 py-2" title="Check for duplicated/cloned people, ghosting artifacts, and voice consistency">
            {analyzing ? "Analyzing…" : clip.qa_report ? "Re-analyze" : "Analyze"}
          </button>
        )}
        <button type="button" className="border-0 bg-transparent p-0 text-xs text-danger" onClick={() => onDelete(clip.id)}>
          Delete
        </button>
      </span>
    </div>
  );
}

// Size, model, how the clip opens, control video and the rarely used options: the right column on wide screens, part of
// the collapsed "Shot setup" on narrow ones.
function ClipSettingsPanel({
  videoId,
  clip,
  clips,
  characters,
  isFirst,
  canBridge,
  onUpdate,
}: {
  videoId: string;
  clip: Clip;
  clips: Clip[];
  characters: Character[];
  isFirst: boolean;
  canBridge: boolean;
  onUpdate: (clipId: string, body: Partial<Clip>) => void;
}) {
  const info = clip.control_video_info;
  const controlName = clip.control_video_path ? clip.control_video_path.split(/[\/]/).pop() : "";
  const advanced = advancedSummary(clip);
  return (
    <>
        <ClipPresetField videoId={videoId} clip={clip} clips={clips} onChange={(b) => onUpdate(clip.id, b)} />
        <ClipQualityField clip={clip} onChange={(b) => onUpdate(clip.id, b)} />
        <ClipLoraField clip={clip} onChange={(b) => onUpdate(clip.id, b)} />
        <ClipOpeningField videoId={videoId} clip={clip} clips={clips} characters={characters} isFirst={isFirst} onChange={(b) => onUpdate(clip.id, b)} />
        <details className="text-sm" open={!!clip.control_video_path}>
          <summary className="cursor-pointer" title="A video whose depth drives this shot's camera move and where its people are; the look still comes from the prompt and references">
            Control video — {clip.control_video_path ? `${controlName}${info ? ` · ${info.frames} frames` : ""}${clip.control_video_enabled === false ? " (off)" : ""}` : "none"}
          </summary>
          <div className="mt-2">
            <ControlVideoField
              clip={clip}
              onChange={(path) => onUpdate(clip.id, { control_video_path: path })}
              onEnabledChange={(enabled) => onUpdate(clip.id, { control_video_enabled: enabled })}
            />
          </div>
        </details>
        <details className="text-sm" open={!!advanced}>
          <summary className="cursor-pointer">Advanced — {advanced || "defaults"}</summary>
          <div className="mt-2">
            <ClipAdvancedFields clip={clip} canBridge={canBridge} onChange={(b) => onUpdate(clip.id, b)} />
          </div>
        </details>
    </>
  );
}

// The settings that are set once per shot and rarely touched again, behind one collapsed section with a one-line summary.
function ClipSetup({
  videoId,
  clip,
  clips,
  characters,
  isFirst,
  canBridge,
  onUpdate,
}: {
  videoId: string;
  clip: Clip;
  clips: Clip[];
  characters: Character[];
  isFirst: boolean;
  canBridge: boolean;
  onUpdate: (clipId: string, body: Partial<Clip>) => void;
}) {
  const activeIds = clip.active_character_ids ?? characters.map((c) => c.id);
  const inShot = characters.filter((c) => activeIds.includes(c.id)).map((c) => c.name || "(unnamed)");
  const info = clip.control_video_info;
  const controlName = clip.control_video_path ? clip.control_video_path.split(/[\\/]/).pop() : "";
  const advanced = advancedSummary(clip);
  const bits = [
    inShot.length ? inShot.join(", ") : "nobody",
    clip.shot_references.length > 0 && `${clip.shot_references.length} shot ref${clip.shot_references.length > 1 ? "s" : ""}`,
    (clip.frame_reference || clip.previous_end_reference) && "frame from a clip",
    clip.start_frame_path && "opens on a first frame",
    clip.continue_from_previous && "continues a clip",
    clip.control_video_path && `control video${clip.control_video_enabled === false ? " (off)" : ""}`,
    advanced,
  ].filter(Boolean) as string[];

  return (
    <details className="rounded-lg border border-border">
      <summary className="cursor-pointer select-none px-3 py-2 text-sm">
        <span className="font-medium text-text-h">Shot setup</span>
        <span className="ml-2 text-xs text-text-muted">{bits.join(" · ")}</span>
      </summary>
      <div className="flex flex-col gap-3 border-t border-border p-3">
        <ClipCastField videoId={videoId} clip={clip} clips={clips} characters={characters} onUpdate={(b) => onUpdate(clip.id, b)} />
        <ClipSettingsPanel videoId={videoId} clip={clip} clips={clips} characters={characters} isFirst={isFirst} canBridge={canBridge} onUpdate={onUpdate} />
      </div>
    </details>
  );
}

// What came out of the last generation: the error if it failed, the tail frames, the QA report and the parameters.
function ClipResults({ clip }: { clip: Clip }) {
  const hasDetails = clip.tail_frame_urls.length > 0 || !!clip.qa_report;
  return (
    <>
      {clip.error && (
        <div className="whitespace-pre-wrap rounded border border-danger bg-red-950/30 px-3 py-2 text-sm text-danger">
          {clip.error}
        </div>
      )}
      {hasDetails && (
        <details className="rounded-lg border border-border">
          <summary className="cursor-pointer select-none px-3 py-2 text-sm">
            <span className="font-medium text-text-h">Results</span>
            <span className="ml-2 text-xs text-text-muted">
              {[
                clip.tail_frame_urls.length > 0 && "tail check",
                clip.qa_report && "QA report",
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </summary>
          <div className="flex flex-col gap-3 border-t border-border p-3">
            {clip.tail_frame_urls.length > 0 && (
              <div className="flex flex-col gap-1">
                <span
                  className="text-xs text-text-muted"
                  title="The literal last ~2s of this clip's output: check here for identity clones or blends before trusting it as a continuation source"
                >
                  Tail check (last ~2 s), click a frame to inspect it closely
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {clip.tail_frame_urls.map((url) => (
                    <a
                      key={url}
                      href={mediaUrl(url) ?? undefined}
                      target="_blank"
                      rel="noreferrer"
                    >
                      <img
                        src={mediaUrl(url) ?? undefined}
                        alt="Tail frame"
                        className="h-16 w-auto rounded border border-border object-cover hover:border-accent"
                      />
                    </a>
                  ))}
                </div>
              </div>
            )}
            {clip.qa_report && (
              <div className="flex flex-col gap-2 text-sm">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-text-h">QA report</span>
                  <span className="text-xs opacity-60">
                    {new Date(
                      clip.qa_report.analyzed_at * 1000,
                    ).toLocaleString()}
                  </span>
                </div>
                <div>
                  <div className="mb-1 text-xs font-semibold uppercase opacity-60">
                    Visual (duplicates / ghosting)
                  </div>
                  <p className="whitespace-pre-wrap">
                    {clip.qa_report.visual_analysis}
                  </p>
                </div>
                {clip.qa_report.voice_results.length > 0 && (
                  <div>
                    <div className="mb-1 text-xs font-semibold uppercase opacity-60">
                      Voice consistency
                    </div>
                    <div className="flex flex-col gap-1">
                      {clip.qa_report.voice_results.map((r) => (
                        <div
                          key={r.reference_path}
                          className="flex items-center gap-2"
                        >
                          <span
                            className={`rounded-full px-2 py-0.5 text-xs text-white ${r.same_speaker ? "bg-status-done" : "bg-status-failed"}`}
                          >
                            {r.same_speaker ? "matches" : "not detected"}
                          </span>
                          <span className="font-mono text-xs opacity-75">
                            {r.reference_path.split(/[\\/]/).pop()}
                          </span>
                          <span className="text-xs opacity-60">
                            score {r.score.toFixed(2)}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </details>
      )}
      <GenerationParams
        settings={clip.last_generation_settings}
        durationSeconds={clip.generation_duration_seconds}
      />
    </>
  );
}

// True while the media query matches (re-renders when the window crosses it).
function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(() => typeof window !== "undefined" && window.matchMedia(query).matches);
  useEffect(() => {
    const mq = window.matchMedia(query);
    const update = () => setMatches(mq.matches);
    update();
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, [query]);
  return matches;
}

function aspectLabel(size: string): string {
  const m = /^(\d+)x(\d+)$/.exec(size);
  if (!m) return "";
  const r = Number(m[1]) / Number(m[2]);
  return r > 1.3 ? "16:9" : r < 0.77 ? "9:16" : "1:1";
}

// What a clip's tile shows: its first frame if it has one, else its newest still, else the last frame it made.
function clipPoster(c: Clip): { url: string | null; label: string } {
  if (c.start_frame_path) return { url: referencePreviewUrl(c.start_frame_path), label: "first frame" };
  const still = [...c.stills].reverse().find((s) => s.status === "done" && s.output_url);
  if (still) return { url: mediaUrl(still.output_url ?? null), label: "still" };
  const tail = c.tail_frame_urls[c.tail_frame_urls.length - 1];
  if (tail) return { url: mediaUrl(tail), label: "last frame" };
  return { url: null, label: "" };
}

// The clip's width/height ratio, from its own size or the size it was rendered at (16:9 when unknown).
function clipRatio(c: Clip, templateResolution?: string): number {
  const size = /^(\d+)x(\d+)$/.exec(String(c.resolution_override || c.last_generation_settings?.resolution || templateResolution || ""));
  return size ? Number(size[1]) / Number(size[2]) : 16 / 9;
}

// The storyboard: one tile per clip with its first frame (or a still, or its last frame), number, status and length.
// "Preview stills" renders one H3 still for every clip that has none yet: the whole sequence in a few minutes.
function Filmstrip({
  videoId,
  clips,
  index,
  templateResolution,
  onSelect,
  onAddClip,
}: {
  videoId: string;
  clips: Clip[];
  index: number;
  templateResolution?: string;
  onSelect: (i: number) => void;
  onAddClip?: () => void;
}) {
  const renderStills = useRenderClipStills(videoId);
  const missing = clips.filter((c) => !c.start_frame_path && !c.stills.some((s) => s.status === "done" || s.status === "queued" || s.status === "running"));
  return (
    <div className="flex items-start gap-2 overflow-x-auto px-1 py-1">
      {clips.map((c, i) => {
        const poster = clipPoster(c);
        const on = i === index;
        const ratio = clipRatio(c, templateResolution);
        const rendering = c.stills.some((s) => s.status === "queued" || s.status === "running");
        return (
          <button
            key={c.id}
            onClick={() => onSelect(i)}
            title={`Clip ${c.order + 1} · ${c.status}${poster.label ? ` · showing its ${poster.label}` : ""}`}
            style={{ aspectRatio: ratio, height: "5.5rem" }}
            className={`relative shrink-0 overflow-hidden rounded-lg border-2 bg-bg-alt p-0 ${on ? "border-accent" : "border-border opacity-80 hover:opacity-100"}`}
          >
            {poster.url ? (
              <img src={poster.url} alt="" className="h-full w-full object-cover" />
            ) : (
              <span className="flex h-full w-full items-center justify-center px-2 text-[10px] leading-tight opacity-60">
                {rendering ? "still rendering…" : (c.shot_prompt || "empty").slice(0, 60)}
              </span>
            )}
            <span className="absolute left-1 top-1 rounded bg-black/65 px-1.5 text-[11px] font-semibold leading-5 text-white">{c.order + 1}</span>
            <span className={`absolute right-1.5 top-1.5 h-2.5 w-2.5 rounded-full ring-1 ring-black/40 ${STATUS_FILL[c.status] ?? "bg-status-draft"}`} />
            <span className="absolute bottom-1 left-1 right-1 flex justify-between gap-1 text-[10px] leading-4 text-white">
              <span className="rounded bg-black/65 px-1">{poster.label}</span>
              <span className="rounded bg-black/65 px-1">{(renderedFrames(c.video_length) / 24).toFixed(1)}s</span>
            </span>
          </button>
        );
      })}
      {onAddClip && (
        <button
          type="button"
          onClick={onAddClip}
          style={{ height: "5.5rem" }}
          className="flex w-28 shrink-0 flex-col items-center justify-center gap-1 rounded-lg border-2 border-dashed border-border text-xs"
          title="A new empty clip at the end"
        >
          <Plus size={18} /> Add Clip
        </button>
      )}
      <button
        type="button"
        disabled={missing.length === 0 || renderStills.isPending}
        onClick={() => missing.forEach((c) => renderStills.mutate({ clipId: c.id, count: 1 }))}
        title="One H3 still (about a minute each) for every clip that has no first frame or still yet: a storyboard of the whole video before rendering any clip"
        style={{ height: "5.5rem" }}
        className="flex w-28 shrink-0 flex-col items-center justify-center gap-1 rounded-lg border-2 border-dashed border-border text-xs"
      >
        Preview stills
        <span className="text-[10px] opacity-70">{missing.length ? `${missing.length} clip${missing.length > 1 ? "s" : ""} without one` : "all clips have one"}</span>
      </button>
    </div>
  );
}

/** One clip at a time (the point: a big preview and a calm editor, not 20 clips competing for space). A filmstrip of small
 * tiles moves between clips; everything that is set once per shot or only read after a generation sits in two collapsed
 * sections below the prompt. */
export default function ClipCarousel({
  videoId,
  clips,
  characters,
  modelTags,
  anyActive,
  analyzing,
  templateResolution,
  templateModel,
  onUpdate,
  onGenerate,
  onAnalyze,
  onDelete,
}: {
  videoId: string;
  templateResolution?: string;
  templateModel?: string;
  clips: Clip[];
  characters: Character[];
  modelTags: ModelTag[];
  anyActive: boolean;
  analyzing: boolean;
} & ClipFieldsHandlers) {
  const firstNotDone = clips.findIndex((c) => c.status !== "done");
  const [index, setIndex] = useState(firstNotDone >= 0 ? firstNotDone : 0);
  const [shotPromptDraft, setShotPromptDraft] = useState("");
  const wide = useMediaQuery("(min-width: 1280px)");
  const [fit, setFit] = useState<"fit" | "fill">("fit");
  const qc = useQueryClient();

  // Clip list can shrink (delete) or the whole thing can be empty briefly -- keep the index in bounds.
  useEffect(() => {
    if (index >= clips.length) setIndex(Math.max(0, clips.length - 1));
  }, [clips.length, index]);

  useFocusTarget(
    clips.map((c) => c.id),
    (id) => {
      const i = clips.findIndex((c) => c.id === id);
      if (i >= 0) setIndex(i);
    },
  );

  const clip = clips[index];
  useEffect(
    () => setShotPromptDraft(clip?.shot_prompt ?? ""),
    [clip?.id, clip?.shot_prompt],
  );
  if (!clip)
    return <div className="py-6 text-sm opacity-60">No clips yet.</div>;

  const isFirst = index === 0;
  const isLast = index === clips.length - 1;
  const canBridge = !isLast && clips[index + 1]?.status === "done";
  const handlers: ClipFieldsHandlers = {
    onUpdate,
    onGenerate,
    onAnalyze,
    onDelete,
  };
  async function afterAdd(message: string) {
    await qc.invalidateQueries({ queryKey: ["video", videoId] });
    setIndex(index + 1);
    toast.success(message);
  }
  async function addClip() {
    try {
      await api.createClip(videoId, { shot_prompt: "", seed: -1, video_length: 124 });
      await qc.invalidateQueries({ queryKey: ["video", videoId] });
      setIndex(clips.length);
      toast.success(`Clip ${clips.length + 1} added at the end`);
    } catch (err) {
      toast.error((err as Error).message);
    }
  }
  async function extend() {
    try {
      await api.extendClip(clip.id);
      await qc.invalidateQueries({ queryKey: ["video", videoId] });
      setIndex(index + 1);
      toast.success(`Clip ${index + 2} added: it continues clip ${index + 1}`);
    } catch (err) {
      toast.error((err as Error).message);
    }
  }
  const promptAndActions = (
    <>
      <ShotPromptEditor
        key={clip.id}
        initialValue={clip.shot_prompt}
        modelTags={modelTags}
        onChange={setShotPromptDraft}
        onBlur={() => onUpdate(clip.id, { shot_prompt: shotPromptDraft })}
      />
      <span className={`text-xs ${wordCountClass(wordCount(shotPromptDraft))}`}>
        {wordCount(shotPromptDraft)} / {WORD_TARGET_MIN}-{WORD_TARGET_MAX} words
      </span>
      <ClipActions clip={clip} anyActive={anyActive} analyzing={analyzing} onExtend={extend} {...handlers} />
    </>
  );

  return (
    <div
      id={jobTargetDomId(clip.id)}
      className="flex w-full flex-col gap-3"
    >
      {!wide && (
      <div className="flex items-center justify-center gap-2">
        <button
          className="border-0 bg-transparent p-1 disabled:opacity-30"
          disabled={isFirst}
          onClick={() => setIndex(index - 1)}
          title="Previous clip"
        >
          <ChevronLeft size={20} />
        </button>
        <Filmstrip videoId={videoId} clips={clips} index={index} templateResolution={templateResolution} onSelect={setIndex} onAddClip={addClip} />
        <button
          className="border-0 bg-transparent p-1 disabled:opacity-30"
          disabled={isLast}
          onClick={() => setIndex(index + 1)}
          title="Next clip"
        >
          <ChevronRight size={20} />
        </button>
      </div>
      )}

      <div className="panel p-4">
        {!wide && (
        <div className="mb-3 flex items-center gap-2">
          <span className="font-semibold text-text-h">
            Clip {index + 1} of {clips.length}
          </span>
          <StatusBadge status={clip.status} />
        </div>
        )}
        {wide ? (
          // Wide screens, as in the design: references | player, actions, clip strip and prompt | generation settings.
          <div className="grid grid-cols-[23rem_minmax(0,1fr)_23rem] gap-5">
            <aside className="flex min-w-0 flex-col gap-4">
              <ClipReferencesPanel videoId={videoId} clip={clip} characters={characters} onUpdate={(b) => onUpdate(clip.id, b)} />
              <div className="panel flex flex-col gap-2 p-2.5">
                <span className="text-sm font-medium text-text-h">Cast & place</span>
                <ClipCastField videoId={videoId} clip={clip} clips={clips} characters={characters} onUpdate={(b) => onUpdate(clip.id, b)} />
              </div>
            </aside>
            <div className="flex min-w-0 flex-col gap-3">
              <div className="flex items-center gap-2">
                <button className="flex items-center px-2 py-1.5 disabled:opacity-30" disabled={isFirst} onClick={() => setIndex(index - 1)} title="Previous clip">
                  <ChevronLeft size={18} />
                </button>
                <span className="font-semibold text-text-h">
                  Clip {index + 1} of {clips.length}
                </span>
                <button className="flex items-center px-2 py-1.5 disabled:opacity-30" disabled={isLast} onClick={() => setIndex(index + 1)} title="Next clip">
                  <ChevronRight size={18} />
                </button>
                <StatusBadge status={clip.status} />
                {clip.note && <span className="truncate text-sm text-text-muted">{clip.note}</span>}
                <span className="ml-auto flex items-center gap-2 text-xs">
                  <select style={{ width: "auto" }} className="text-xs" value={fit} onChange={(e) => setFit(e.target.value as "fit" | "fill")} title="Player size">
                    <option value="fit">Fit</option>
                    <option value="fill">Fill width</option>
                  </select>
                  <span className="rounded border border-border px-2 py-1 text-text-muted" title="The clip's output size">
                    {clip.resolution_override || templateResolution} · {aspectLabel(clip.resolution_override || templateResolution || "")}
                  </span>
                </span>
              </div>
              <ClipVideoBlock clip={clip} widthRem={fit === "fill" ? 200 : 52} />
              <ActionRow
                videoId={videoId}
                clip={clip}
                anyActive={anyActive}
                analyzing={analyzing}
                onGenerate={onGenerate}
                onAnalyze={onAnalyze}
                onDelete={onDelete}
                onAdded={afterAdd}
              />
              <Filmstrip videoId={videoId} clips={clips} index={index} templateResolution={templateResolution} onSelect={setIndex} onAddClip={addClip} />
              <div className="flex flex-col gap-1.5 border-t border-border pt-3">
                <span className="text-sm font-medium text-text-h">Prompt</span>
                <ShotPromptEditor
                  key={clip.id}
                  initialValue={clip.shot_prompt}
                  modelTags={modelTags}
                  onChange={setShotPromptDraft}
                  onBlur={() => onUpdate(clip.id, { shot_prompt: shotPromptDraft })}
                />
                <span className={`self-end text-xs ${wordCountClass(wordCount(shotPromptDraft))}`}>
                  {wordCount(shotPromptDraft)} / {WORD_TARGET_MIN}-{WORD_TARGET_MAX} words
                </span>
              </div>
            </div>
            <aside className="flex min-w-0 flex-col gap-3">
              <ClipSidePanel
                videoId={videoId}
                clip={clip}
                clips={clips}
                characters={characters}
                isFirst={isFirst}
                canBridge={canBridge}
                templateResolution={templateResolution ?? ""}
                templateModel={templateModel ?? ""}
                onUpdate={(b) => onUpdate(clip.id, b)}
              />
              <ClipResults clip={clip} />
              <ClipHistory clip={clip} />
              <ClipUpscale clip={clip} />
            </aside>
          </div>
        ) : (
          <>
            {/* prompt on the left, video on the right (on narrow screens the video stays on top) */}
            <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_minmax(20rem,28rem)]">
              <div className="md:order-2">
                <ClipVideoBlock clip={clip} />
              </div>
              <div className="flex min-w-0 flex-col gap-3">{promptAndActions}</div>
            </div>
            <div className="mt-4 flex flex-col gap-2">
              <details open className="rounded-lg border border-border">
                <summary className="cursor-pointer select-none px-3 py-2 text-sm font-medium text-text-h">References</summary>
                <div className="border-t border-border p-3">
                  <ClipReferencesPanel videoId={videoId} clip={clip} characters={characters} onUpdate={(b) => onUpdate(clip.id, b)} />
                </div>
              </details>
              <ClipSetup
                videoId={videoId}
                clip={clip}
                clips={clips}
                characters={characters}
                isFirst={isFirst}
                canBridge={canBridge}
                onUpdate={onUpdate}
              />
              <ClipResults clip={clip} />
              <ClipHistory clip={clip} />
              <ClipUpscale clip={clip} />
            </div>
          </>
        )}
      </div>
      <ClipTimeline videoId={videoId} onAddClip={addClip} clips={clips} index={index} onSelect={setIndex} onNote={(clipId, note) => onUpdate(clipId, { note })} />
    </div>
  );
}
