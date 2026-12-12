import { useState } from "react";

export type SceneCrop = { x: number; y: number; w: number; h: number; zoom: number; follow?: boolean };

// "Render people larger": a box of the source frame is cut out, enlarged, swapped and pasted back (backend/swap/runner.py crop_clip/paste_back).
// With "follow", the window moves with the person who has a manual mask (their tracked box) instead of staying put.
export function SceneCropField({
  crop,
  disabled,
  onChange,
}: {
  crop: SceneCrop | null | undefined;
  disabled?: boolean;
  onChange: (crop: SceneCrop | null) => void;
}) {
  const [draft, setDraft] = useState<SceneCrop>(crop ?? { x: 0, y: 0, w: 480, h: 280, zoom: 3 });
  const set = (k: keyof SceneCrop, v: string) => setDraft({ ...draft, [k]: Number(v) || 0 });
  const follow = !!draft.follow;
  const toggleFollow = (on: boolean) => {
    const next = on ? { ...draft, follow: true, w: 320, h: 192, zoom: 4 } : { ...draft, follow: false, w: 480, h: 280, zoom: 3 };
    setDraft(next);
    if (crop) onChange(next);
  };
  return (
    <div className="space-y-1 text-xs">
      <label className="flex items-start gap-2">
        <input
          type="checkbox"
          className="mt-0.5"
          checked={!!crop}
          disabled={disabled}
          onChange={(e) => onChange(e.target.checked ? draft : null)}
        />
        <span title="For people who are small or far from the camera (under ~100 px): the box is cut out, enlarged, swapped there and pasted back, only where the swap changed something.">
          Render people larger (crop and enlarge)
        </span>
      </label>
      {crop && (
        <div className="space-y-1 pl-6">
          <label className="flex items-start gap-2">
            <input type="checkbox" className="mt-0.5" checked={follow} disabled={disabled} onChange={(e) => toggleFollow(e.target.checked)} />
            <span title="The window follows the first person in the scene: with a manual mask it follows that box, otherwise SAM finds them on the first frame they show up on and SAM 2.1 tracks them from there. Use it when the person is small and crosses the frame.">
              Follow the person (moving window, found automatically)
            </span>
          </label>
          <div className="flex flex-wrap items-center gap-2">
            {(follow ? (["w", "h"] as const) : (["x", "y", "w", "h"] as const)).map((k) => (
              <label key={k} className="flex items-center gap-1">
                {follow ? (k === "w" ? "window w" : "window h") : k}
                <input className="w-16 text-xs" type="number" value={draft[k]} onChange={(e) => set(k, e.target.value)} />
              </label>
            ))}
            <label className="flex items-center gap-1">
              zoom
              <select className="w-14 text-xs" value={draft.zoom} onChange={(e) => set("zoom", e.target.value)}>
                {[2, 3, 4].map((z) => <option key={z}>{z}</option>)}
              </select>
            </label>
            <button className="py-0.5 text-xs" disabled={disabled} onClick={() => onChange(draft)}>Apply</button>
            <span className="text-text-muted">
              {follow ? "window size in source pixels; nothing to draw" : "source pixels; keep the box wide enough for the whole path"}
            </span>
          </div>
        </div>
      )}
    </div>
  );
}
