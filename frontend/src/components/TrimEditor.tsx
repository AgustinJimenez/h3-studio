import { useRef, useState } from "react";
import { referencePreviewUrl } from "../lib/api";

// Pick [start, end] of a video or audio reference while watching it: H3 takes 2-15 s per reference (and 15 s for all of
// a type together), so long clips need cutting to the part that matters. Saving makes a cut copy; the original is kept.
export default function TrimEditor({
  type,
  path,
  saving,
  onSave,
  onCancel,
}: {
  type: "video" | "audio";
  path: string;
  saving: boolean;
  onSave: (start: number, end: number) => void;
  onCancel: () => void;
}) {
  const media = useRef<HTMLVideoElement & HTMLAudioElement>(null);
  const [duration, setDuration] = useState(0);
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(0);
  const length = end - start;
  const valid = length >= 2 && length <= 15;
  const src = referencePreviewUrl(path) ?? undefined;
  const now = () => Math.round((media.current?.currentTime ?? 0) * 10) / 10;
  const onLoaded = () => {
    const d = media.current?.duration ?? 0;
    setDuration(d);
    setEnd(Math.min(d, 15));
  };

  return (
    <div className="flex flex-col gap-1.5 rounded border border-accent p-1.5 text-[11px]">
      {type === "video" ? (
        <video ref={media} src={src} controls className="w-full rounded" onLoadedMetadata={onLoaded} />
      ) : (
        <audio ref={media} src={src} controls className="w-full" onLoadedMetadata={onLoaded} />
      )}
      <div className="grid grid-cols-2 gap-1">
        <label className="flex flex-col gap-0.5">
          Start (s)
          <input type="number" step={0.1} min={0} value={start} onChange={(e) => setStart(Number(e.target.value))} className="text-[11px]" />
        </label>
        <label className="flex flex-col gap-0.5">
          End (s)
          <input type="number" step={0.1} min={0} value={end} onChange={(e) => setEnd(Number(e.target.value))} className="text-[11px]" />
        </label>
        <button type="button" className="py-0.5 text-[11px]" onClick={() => setStart(now())}>
          Start here
        </button>
        <button type="button" className="py-0.5 text-[11px]" onClick={() => setEnd(now())}>
          End here
        </button>
      </div>
      <span className={valid ? "opacity-75" : "text-danger"}>
        {length.toFixed(1)} s of {duration.toFixed(1)} s {valid ? "" : "(H3 takes 2-15 s)"}
      </span>
      <div className="flex gap-1">
        <button type="button" disabled={!valid || saving} className="flex-1 py-0.5 text-[11px]" onClick={() => onSave(start, end)}>
          {saving ? "Cutting…" : "Save cut"}
        </button>
        <button type="button" className="py-0.5 text-[11px]" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}
