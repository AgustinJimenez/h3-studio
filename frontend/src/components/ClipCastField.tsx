import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Plus, X } from "lucide-react";
import { api } from "../lib/api";
import FrameReference from "./FrameReference";
import ReferenceThumb from "./ReferenceThumb";
import type { Character, Clip } from "../schemas";

const isPlace = (c: Character) => c.kind === "environment";

// "In this shot": the characters in it, its place, and images that belong to this shot only. New characters and places can be
// made here without leaving the clip (a place can be cut from a frame of another clip, with the people removed by Qwen).
export default function ClipCastField({
  videoId,
  clip,
  clips,
  characters,
  onUpdate,
}: {
  videoId: string;
  clip: Clip;
  clips: Clip[];
  characters: Character[];
  onUpdate: (body: Partial<Clip>) => void;
}) {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["video", videoId] });
  const activeIds = clip.active_character_ids ?? characters.map((c) => c.id);
  const people = characters.filter((c) => !isPlace(c));
  const places = characters.filter(isPlace);
  const placeId = places.find((p) => activeIds.includes(p.id))?.id ?? "";
  const [adding, setAdding] = useState<"" | "character" | "place" | "ref">("");

  function setActive(next: string[]) {
    const full = characters.every((c) => next.includes(c.id));
    onUpdate({ active_character_ids: full ? null : next });
  }
  const toggle = (id: string) => setActive(activeIds.includes(id) ? activeIds.filter((x) => x !== id) : [...activeIds, id]);
  const choosePlace = (id: string) => setActive([...activeIds.filter((x) => !places.some((p) => p.id === x)), ...(id ? [id] : [])]);
  // A new character or place starts in this shot; the others keep their current state
  const addToShot = (id: string) => setActive([...activeIds, id]);

  return (
    <div className="flex flex-col gap-2 text-sm">
      <Row label="Characters" hint="Who is in this shot. Characters left out are not mentioned in its prompt at all.">
        {people.map((c) => (
          <Chip key={c.id} on={activeIds.includes(c.id)} onClick={() => toggle(c.id)}>
            {c.name || "(unnamed)"}
          </Chip>
        ))}
        <AddButton onClick={() => setAdding(adding === "character" ? "" : "character")}>Add character</AddButton>
      </Row>
      {adding === "character" && (
        <NewCharacterForm
          videoId={videoId}
          onDone={(id) => {
            setAdding("");
            refresh();
            if (id) addToShot(id);
          }}
        />
      )}

      <Row label="Place" hint="The room or location of this shot, from its picture: shots that share a place stay in the same room.">
        <select style={{ width: "auto", minWidth: "10rem" }} value={placeId} onChange={(e) => choosePlace(e.target.value)}>
          <option value="">none</option>
          {places.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name || "(unnamed place)"}
              {p.references.length === 0 ? " (no picture yet)" : ""}
            </option>
          ))}
        </select>
        <AddButton onClick={() => setAdding(adding === "place" ? "" : "place")}>New place</AddButton>
      </Row>
      {adding === "place" && (
        <NewPlaceForm
          videoId={videoId}
          clips={clips}
          onDone={(id) => {
            setAdding("");
            refresh();
            if (id) choosePlace(id);
          }}
        />
      )}

      <Row label="Shot refs" hint="Images or videos for this shot only (a prop, a layout, a lighting look, another clip's movement), each with a note on what it is for. They do not change other shots.">
        {clip.shot_references.map((r) => (
          <span key={r.id} className="flex items-center gap-1.5 rounded border border-border px-1.5 py-1">
            <ReferenceThumb type={r.type === "video" ? "video" : "image"} path={r.path} />
            <input
              className="text-xs"
              style={{ width: "14rem" }}
              placeholder="what it is for"
              defaultValue={r.note}
              key={`${r.id}-${r.note}`}
              onBlur={(e) => {
                if (e.target.value !== r.note)
                  onUpdate({ shot_references: clip.shot_references.map((x) => (x.id === r.id ? { ...x, note: e.target.value } : x)) });
              }}
            />
            <button
              className="border-0 bg-transparent px-0.5 py-0 text-danger"
              title="Remove this shot reference"
              onClick={() => onUpdate({ shot_references: clip.shot_references.filter((x) => x.id !== r.id) })}
            >
              <X size={13} />
            </button>
          </span>
        ))}
        <AddButton onClick={() => setAdding(adding === "ref" ? "" : "ref")}>Add reference</AddButton>
      </Row>
      {adding === "ref" && (
        <NewShotRefForm
          videoId={videoId}
          clip={clip}
          clips={clips}
          onAddClip={(path, note) =>
            onUpdate({ shot_references: [...clip.shot_references, { id: "", type: "video", path, note }] })
          }
          onDone={() => {
            setAdding("");
            refresh();
          }}
        />
      )}
      <div className="ml-24">
        <FrameReference clip={clip} clips={clips} onUpdate={onUpdate} />
      </div>
    </div>
  );
}

function Row({ label, hint, children }: { label: string; hint: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="w-24 shrink-0 text-xs text-text-muted" title={hint}>
        {label}
      </span>
      {children}
    </div>
  );
}

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`rounded-full px-2.5 py-0.5 text-xs ${on ? "border-accent bg-accent/20 text-text-h" : "opacity-60"}`}
      title={on ? "In this shot (click to leave out)" : "Not in this shot (click to add)"}
    >
      {children}
    </button>
  );
}

function AddButton({ onClick, children }: { onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" className="flex items-center gap-1 py-0.5 text-xs" onClick={onClick}>
      <Plus size={12} />
      {children}
    </button>
  );
}

function Panel({ children }: { children: React.ReactNode }) {
  return <div className="ml-24 flex flex-col gap-2 rounded border border-border bg-bg-alt p-2 text-xs">{children}</div>;
}

function NewCharacterForm({ videoId, onDone }: { videoId: string; onDone: (id: string | null) => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  async function create() {
    if (!name.trim()) return toast.error("Give the character a name");
    setBusy(true);
    try {
      const character = await api.createCharacter(videoId, { kind: "person", name: name.trim(), identity_description: description.trim() });
      const photo = file.current?.files?.[0];
      if (photo) await api.uploadReference(videoId, character.id, "image", photo);
      toast.success(`${character.name} added to this shot`);
      onDone(character.id);
    } catch (e) {
      toast.error((e as Error).message);
      setBusy(false);
    }
  }
  return (
    <Panel>
      <input placeholder="Name" value={name} onChange={(e) => setName(e.target.value)} />
      <input placeholder="Looks (face, build, hair...), optional" value={description} onChange={(e) => setDescription(e.target.value)} />
      <label className="flex items-center gap-2">
        Photo <input ref={file} type="file" accept="image/*" />
      </label>
      <span className="flex gap-2">
        <button disabled={busy} onClick={() => void create()}>
          {busy ? "Adding..." : "Add character"}
        </button>
        <button className="border-0 bg-transparent" onClick={() => onDone(null)}>
          Cancel
        </button>
      </span>
    </Panel>
  );
}

function NewPlaceForm({ videoId, clips, onDone }: { videoId: string; clips: Clip[]; onDone: (id: string | null) => void }) {
  const done = clips.filter((c) => c.status === "done" && c.output_url);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [source, setSource] = useState<"frame" | "image">(done.length ? "frame" : "image");
  const [clipId, setClipId] = useState(done[0]?.id ?? "");
  const [seconds, setSeconds] = useState("0.5");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  async function create() {
    if (!name.trim()) return toast.error("Give the place a name");
    setBusy(true);
    try {
      let id: string;
      if (source === "frame") {
        const place = await api.placeFromFrame(videoId, { clip_id: clipId, seconds: Number(seconds) || 0, name: name.trim(), description: description.trim() });
        id = place.id;
        toast.success("Place created: its picture is being made (the people are removed from the frame)");
      } else {
        const photo = file.current?.files?.[0];
        if (!photo) throw new Error("Pick an image of the place");
        const place = await api.createCharacter(videoId, { kind: "environment", name: name.trim(), identity_description: description.trim() });
        await api.uploadReference(videoId, place.id, "image", photo);
        id = place.id;
        toast.success("Place created");
      }
      onDone(id);
    } catch (e) {
      toast.error((e as Error).message);
      setBusy(false);
    }
  }
  return (
    <Panel>
      <input placeholder="Name, e.g. Kitchen" value={name} onChange={(e) => setName(e.target.value)} />
      <input placeholder="What it looks like (walls, furniture, light), optional" value={description} onChange={(e) => setDescription(e.target.value)} />
      <span className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-1.5">
          <input type="radio" checked={source === "frame"} disabled={!done.length} onChange={() => setSource("frame")} />
          From a frame of a clip (people removed)
        </label>
        <label className="flex items-center gap-1.5">
          <input type="radio" checked={source === "image"} onChange={() => setSource("image")} />
          From an image
        </label>
      </span>
      {source === "frame" ? (
        <span className="flex flex-wrap items-center gap-2">
          <select style={{ width: "auto" }} value={clipId} onChange={(e) => setClipId(e.target.value)}>
            {done.map((c) => (
              <option key={c.id} value={c.id}>
                Clip {c.order + 1}
              </option>
            ))}
          </select>
          at
          <input style={{ width: "5rem" }} type="number" min={0} step={0.1} value={seconds} onChange={(e) => setSeconds(e.target.value)} />s
        </span>
      ) : (
        <input ref={file} type="file" accept="image/*" />
      )}
      <span className="flex gap-2">
        <button disabled={busy} onClick={() => void create()}>
          {busy ? "Creating..." : "Create place"}
        </button>
        <button className="border-0 bg-transparent" onClick={() => onDone(null)}>
          Cancel
        </button>
      </span>
    </Panel>
  );
}

function NewShotRefForm({
  videoId,
  clip,
  clips,
  onAddClip,
  onDone,
}: {
  videoId: string;
  clip: Clip;
  clips: Clip[];
  onAddClip: (path: string, note: string) => void;
  onDone: () => void;
}) {
  const others = clips.filter((c) => c.id !== clip.id && c.status === "done" && c.output_path);
  const [note, setNote] = useState("");
  const [source, setSource] = useState<"file" | "clip">("file");
  const [sourceClipId, setSourceClipId] = useState(others[0]?.id ?? "");
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  async function add() {
    if (source === "clip") {
      const from = others.find((c) => c.id === sourceClipId);
      if (!from?.output_path) return toast.error("Pick a finished clip");
      onAddClip(from.output_path, note.trim() || `the movement and camera motion of clip ${from.order + 1}`);
      return onDone();
    }
    const media = file.current?.files?.[0];
    if (!media) return toast.error("Pick an image or a video");
    setBusy(true);
    try {
      await api.uploadShotReference(videoId, clip.id, media, note.trim());
      onDone();
    } catch (e) {
      toast.error((e as Error).message);
      setBusy(false);
    }
  }
  return (
    <Panel>
      <span className="flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-1.5">
          <input type="radio" checked={source === "file"} onChange={() => setSource("file")} />
          An image or video file
        </label>
        <label className="flex items-center gap-1.5" title="A finished clip of this video, cited as <Video N>: its movement and camera motion carry over to this shot">
          <input type="radio" checked={source === "clip"} disabled={!others.length} onChange={() => setSource("clip")} />
          Another clip
        </label>
      </span>
      {source === "file" ? (
        <input ref={file} type="file" accept="image/*,video/*" />
      ) : (
        <select style={{ width: "auto" }} value={sourceClipId} onChange={(e) => setSourceClipId(e.target.value)}>
          {others.map((c) => (
            <option key={c.id} value={c.id}>
              Clip {c.order + 1}
            </option>
          ))}
        </select>
      )}
      <input placeholder="What it is for, e.g. the lamp on the table / his swaying movement" value={note} onChange={(e) => setNote(e.target.value)} />
      <span className="flex gap-2">
        <button disabled={busy} onClick={() => void add()}>
          {busy ? "Adding..." : "Add to this shot"}
        </button>
        <button className="border-0 bg-transparent" onClick={onDone}>
          Cancel
        </button>
      </span>
    </Panel>
  );
}
