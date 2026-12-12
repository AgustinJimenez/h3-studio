import { useState } from "react";
import { mediaUrl, referencePreviewUrl } from "../lib/api";
import { useDeleteClipStill, useRenderClipStills } from "../lib/queries";
import type { Character, Clip } from "../schemas";

const ACTIVE_STATUSES = new Set(["queued", "running"]);

// Storyboard first frame for a clip (H3 image_start). Candidates: this clip's own H3 stills (one frame rendered from
// the clip's prompt and references, ~1 min each through ComfyUI) and the video's finished character images (e.g. a
// Qwen edit of the set image, so every cut opens in the same room).
export default function StartFramePicker({
  videoId,
  clip,
  characters,
  onChange,
}: {
  videoId: string;
  clip: Clip;
  characters: Character[];
  onChange: (path: string) => void;
}) {
  const renderStills = useRenderClipStills(videoId);
  const deleteStill = useDeleteClipStill(videoId);
  const [count, setCount] = useState(1);
  const stills = [...clip.stills].reverse();
  const candidates = characters.flatMap((c) =>
    c.generated_images
      .filter((i) => i.status === "done" && i.output_path)
      .map((i) => ({ path: i.output_path as string, label: `${c.name || "?"} · seed ${i.seed}`, prompt: i.prompt }))
  );
  const selected = clip.start_frame_path ?? "";
  const rendering = clip.stills.filter((s) => ACTIVE_STATUSES.has(s.status)).length;
  // A still of this clip reads as "still · seed N"; any other image by its label or its (shortened) file name.
  const selectedStill = clip.stills.find((s) => s.output_path && s.output_path === selected);
  const selectedName = selected.split(/[\\/]/).pop() ?? "";
  const selectedLabel = selectedStill
    ? `still · seed ${selectedStill.seed}`
    : (candidates.find((c) => c.path === selected)?.label ?? (selectedName.length > 28 ? `${selectedName.slice(0, 25)}…` : selectedName));

  return (
    <details className="text-sm" open={!!selected || clip.stills.length > 0}>
      <summary className="cursor-pointer">
        First frame (storyboard){selected ? `: ${selectedLabel}` : " — none"}
        {clip.stills.length > 0 && ` · ${clip.stills.length} still${clip.stills.length > 1 ? "s" : ""}`}
        {rendering > 0 && ` (${rendering} rendering)`}
      </summary>
      <p className="my-1 text-xs opacity-75">
        The clip opens exactly on this image (H3 start image). "Render still" draws one frame of this clip with H3 itself, from
        its prompt and image references (no first frame, control video or continuation), in about a minute: use one as the
        first frame, or just to see what the prompt gives before rendering the clip.
      </p>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={renderStills.isPending}
          title="One-frame H3 render of this clip's prompt at the clip's aspect (~2 MP), through ComfyUI"
          onClick={() => renderStills.mutate({ clipId: clip.id, count })}
        >
          Render still
        </button>
        <select style={{ width: "auto" }} value={count} onChange={(e) => setCount(Number(e.target.value))} title="How many (seeds in a row)">
          {[1, 2, 3, 4].map((n) => (
            <option key={n} value={n}>
              {n}
            </option>
          ))}
        </select>
      </div>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => onChange("")}
          className={`flex h-[74px] w-[110px] items-center justify-center rounded border text-xs ${selected ? "border-border opacity-70" : "border-accent"}`}
        >
          None
        </button>
        {stills.map((s) => {
          const isSelected = !!s.output_path && selected === s.output_path;
          return (
            <div key={s.id} className="flex flex-col items-center gap-0.5 text-[10px]">
              {s.status === "done" && s.output_path ? (
                <button
                  type="button"
                  title={`Still · seed ${s.seed}${s.width ? ` · ${s.width}x${s.height}` : ""}${s.generation_duration_seconds ? ` · ${Math.round(s.generation_duration_seconds)} s` : ""}\nClick to use it as the first frame`}
                  onClick={() => onChange(s.output_path as string)}
                  className={`rounded border p-0.5 ${isSelected ? "border-accent ring-2 ring-accent" : "border-border opacity-80"}`}
                >
                  <img src={mediaUrl(s.output_url ?? null) ?? undefined} alt="" className="h-[58px] w-[104px] rounded object-cover" />
                </button>
              ) : (
                <div
                  title={s.error ?? undefined}
                  className={`flex h-[64px] w-[110px] items-center justify-center rounded border border-border text-center ${s.error ? "text-danger" : "opacity-70"}`}
                >
                  {ACTIVE_STATUSES.has(s.status) ? `${s.status}…` : s.error ? "failed" : s.status}
                </div>
              )}
              <span className="flex max-w-[110px] items-center gap-1">
                <span className="truncate">still · seed {s.seed}</span>
                {s.output_url && (
                  <a href={mediaUrl(s.output_url) ?? undefined} target="_blank" rel="noreferrer" title="Open full size">
                    ↗
                  </a>
                )}
                {!ACTIVE_STATUSES.has(s.status) && (
                  <button
                    type="button"
                    className="border-0 bg-transparent p-0 text-danger"
                    title={isSelected ? "Delete this still (the file stays while it is the first frame)" : "Delete this still"}
                    onClick={() => deleteStill.mutate({ clipId: clip.id, stillId: s.id })}
                  >
                    ×
                  </button>
                )}
              </span>
            </div>
          );
        })}
        {candidates.map((c) => (
          <button
            key={c.path}
            type="button"
            title={`${c.label}\n${c.prompt}`}
            onClick={() => onChange(c.path)}
            className={`flex flex-col items-center gap-0.5 rounded border p-0.5 text-[10px] ${selected === c.path ? "border-accent ring-2 ring-accent" : "border-border opacity-70"}`}
          >
            <img src={referencePreviewUrl(c.path) ?? undefined} alt="" className="h-[58px] w-[104px] rounded object-cover" />
            <span className="max-w-[104px] truncate">{c.label}</span>
          </button>
        ))}
      </div>
    </details>
  );
}
