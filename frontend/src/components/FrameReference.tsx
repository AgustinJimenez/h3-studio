import { useRef, useState } from "react";
import { API_BASE } from "../lib/api";
import type { Clip } from "../schemas";

type Crop = [number, number, number, number];
type FrameRef = { clip_id: string | null; at: "start" | "end" | number; note: string; crop: Crop | null };

const clamp = (v: number) => Math.min(1, Math.max(0, v));

// The clip's frame reference; clips saved with the older "end of previous clip" field read as one.
function currentRef(clip: Clip): FrameRef | null {
  if (clip.frame_reference) return clip.frame_reference as FrameRef;
  const old = clip.previous_end_reference;
  return old ? { clip_id: null, at: "end", note: old.note, crop: (old.crop as Crop | null) ?? null } : null;
}

// "Frame from a clip": one frame of another clip (by default the end of the previous one) as an image reference for this
// shot, so a cut lands in the same place, or a reverse shot keeps the room seen earlier. The backend takes the frame again
// at every generation from that clip's current take, so it never goes stale. Drag on the frame to keep only part of it
// (the room behind someone, without another person or a shoulder in it).
export default function FrameReference({
  clip,
  clips,
  onUpdate,
}: {
  clip: Clip;
  clips: Clip[];
  onUpdate: (body: Partial<Clip>) => void;
}) {
  const ref = currentRef(clip);
  const previous = clips.find((c) => c.order === clip.order - 1);
  const others = clips.filter((c) => c.id !== clip.id);
  const save = (next: FrameRef | null) => onUpdate({ frame_reference: next });
  const source = ref ? (ref.clip_id ? clips.find((c) => c.id === ref.clip_id) : previous) : undefined;
  const ready = source?.status === "done" && !!source.output_path;

  function turnOn() {
    // The first clip has no previous one: start from the next clip instead.
    save({ clip_id: previous ? null : (others[0]?.id ?? null), at: "end", note: "", crop: null });
  }

  return (
    <div className="flex flex-col gap-2">
      <span className="flex flex-wrap items-center gap-2">
        <label
          className="flex items-center gap-2"
          title="Use one frame of another clip's current take as an image reference for this shot (taken again at every generation)"
        >
          <input type="checkbox" checked={!!ref} disabled={!others.length} onChange={(e) => (e.target.checked ? turnOn() : save(null))} />
          Frame from a clip
        </label>
        {ref && (
          <>
            <select
              style={{ width: "auto" }}
              value={ref.clip_id ?? ""}
              onChange={(e) => save({ ...ref, clip_id: e.target.value || null, crop: null })}
            >
              {previous && <option value="">Previous clip ({previous.order + 1})</option>}
              {others
                .filter((c) => c.id !== previous?.id || ref.clip_id === c.id)
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    Clip {c.order + 1}
                  </option>
                ))}
            </select>
            <select
              style={{ width: "auto" }}
              value={typeof ref.at === "number" ? "time" : ref.at}
              onChange={(e) => {
                const v = e.target.value;
                save({ ...ref, at: v === "time" ? 1 : (v as "start" | "end"), crop: null });
              }}
            >
              <option value="end">its last frame</option>
              <option value="start">its first frame</option>
              <option value="time">the frame at...</option>
            </select>
            {typeof ref.at === "number" && (
              <span className="flex items-center gap-1">
                <input
                  type="number"
                  min={0}
                  step={0.1}
                  style={{ width: "5rem" }}
                  defaultValue={ref.at}
                  key={ref.at}
                  onBlur={(e) => {
                    const n = Math.max(0, Number(e.target.value) || 0);
                    if (n !== ref.at) save({ ...ref, at: n });
                  }}
                />
                s
              </span>
            )}
          </>
        )}
      </span>
      {ref &&
        (ready ? (
          <div className="flex flex-wrap items-start gap-3">
            <CropPicker
              src={`${API_BASE}/clips/${clip.id}/frame-reference-preview?source=${ref.clip_id ?? ""}&at=${ref.at}&v=${encodeURIComponent(source!.output_path ?? "")}`}
              crop={ref.crop}
              onChange={(crop) => save({ ...ref, crop })}
            />
            <div className="flex flex-col gap-1.5 text-xs">
              <span className="text-text-muted">
                {ref.crop ? "Only the highlighted part is used." : "The whole frame is used."} Drag on the frame to keep part of it.
              </span>
              {ref.crop && (
                <button type="button" className="self-start py-0.5 text-xs" onClick={() => save({ ...ref, crop: null })}>
                  Use the whole frame
                </button>
              )}
              <input
                className="text-xs"
                style={{ width: "16rem" }}
                placeholder="what it is for (default: the same place and what is behind the people)"
                defaultValue={ref.note}
                key={ref.note}
                onBlur={(e) => {
                  if (e.target.value !== ref.note) save({ ...ref, note: e.target.value });
                }}
              />
            </div>
          </div>
        ) : (
          <span className="text-xs text-text-muted">That clip has no finished take yet: the frame is taken when this clip is generated.</span>
        ))}
    </div>
  );
}

function CropPicker({ src, crop, onChange }: { src: string; crop: Crop | null; onChange: (crop: Crop | null) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const start = useRef<[number, number] | null>(null);
  const [draft, setDraft] = useState<Crop | null>(null);
  const shown = draft ?? crop;

  function point(e: React.PointerEvent): [number, number] {
    const r = box.current!.getBoundingClientRect();
    return [clamp((e.clientX - r.left) / r.width), clamp((e.clientY - r.top) / r.height)];
  }
  function rect(a: [number, number], b: [number, number]): Crop {
    return [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.abs(a[0] - b[0]), Math.abs(a[1] - b[1])];
  }

  return (
    <div
      ref={box}
      className="relative cursor-crosshair touch-none select-none overflow-hidden rounded border border-border"
      style={{ width: "18rem" }}
      onPointerDown={(e) => {
        try {
          e.currentTarget.setPointerCapture(e.pointerId); // keep the drag when the pointer leaves the frame
        } catch {
          // no active pointer to capture (some pens / synthetic events): the drag still works inside the frame
        }
        start.current = point(e);
        setDraft(null);
      }}
      onPointerMove={(e) => {
        if (start.current) setDraft(rect(start.current, point(e)));
      }}
      onPointerUp={(e) => {
        if (!start.current) return;
        const r = rect(start.current, point(e));
        start.current = null;
        setDraft(null);
        // A click or a tiny drag is not a crop
        if (r[2] > 0.04 && r[3] > 0.04) onChange(r.map((v) => Math.round(v * 1000) / 1000) as Crop);
      }}
    >
      <img src={src} alt="The chosen frame" className="block w-full" draggable={false} />
      {shown && (
        <div
          className="pointer-events-none absolute border-2 border-accent"
          style={{
            left: `${shown[0] * 100}%`,
            top: `${shown[1] * 100}%`,
            width: `${shown[2] * 100}%`,
            height: `${shown[3] * 100}%`,
            boxShadow: "0 0 0 9999px rgba(0,0,0,0.55)",
          }}
        />
      )}
    </div>
  );
}
