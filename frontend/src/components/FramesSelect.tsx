import { FPS, GRID_FRAMES, renderedFrames } from "../lib/frames";

// A clip's length picked from the lengths H3 renders exactly (17k+5 frames), so a clip never gets silently rounded down.
// A value already set off the grid stays selectable, marked with what it really renders.
export default function FramesSelect({
  value,
  onChange,
  className = "w-40",
}: {
  value: number;
  onChange: (frames: number) => void;
  className?: string;
}) {
  const offGrid = !GRID_FRAMES.includes(value);
  return (
    <select className={className} value={value} onChange={(e) => onChange(Number(e.target.value))} title="Lengths H3 renders exactly (17k+5 frames at 24 fps)">
      {offGrid && (
        <option value={value}>
          {value}f (renders {renderedFrames(value)}f)
        </option>
      )}
      {GRID_FRAMES.map((n) => (
        <option key={n} value={n}>
          {n}f · {(n / FPS).toFixed(1)} s
        </option>
      ))}
    </select>
  );
}
