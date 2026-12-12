import type { SwapScene } from "../schemas";

// One row for the whole project: which scenes were checked with "Preview masks", which have a warning (a person lost, picked twice),
// and a button that checks every scene that has people, one after the other (SAM only, ~30 s each, nothing is rendered).
export default function MaskCheckSummary({
  scenes,
  checking,
  disabled,
  onCheckAll,
}: {
  scenes: SwapScene[];
  checking: { done: number; total: number } | null;
  disabled: boolean;
  onCheckAll: () => void;
}) {
  const withPeople = scenes.filter((s) => !s.removed && s.people.length > 0);
  if (withPeople.length === 0) return null;
  return (
    <div className="mb-3 flex flex-wrap items-center gap-2 rounded border border-border bg-bg-alt px-3 py-2 text-xs">
      <button className="py-0.5 text-xs" disabled={disabled || checking !== null} onClick={onCheckAll}
        title="Runs the SAM-only mask check on every scene that has people: shows who would be replaced, and where someone is lost">
        {checking ? `Checking masks ${checking.done}/${checking.total}…` : "Check all masks"}
      </button>
      {withPeople.map((s) => {
        const mp = s.mask_preview;
        const state = !mp ? "unchecked" : mp.warnings.length > 0 ? "warning" : "ok";
        return (
          <span
            key={s.index}
            className={`rounded px-1.5 py-0.5 ${state === "ok" ? "text-status-done" : state === "warning" ? "text-amber-400" : "text-text-muted"}`}
            title={state === "warning" ? mp?.warnings.join("\n") : state === "ok" ? "Everyone was found on every frame" : "Not checked yet"}
          >
            S{s.index + 1} {state === "ok" ? "✓" : state === "warning" ? "⚠" : "·"}
          </span>
        );
      })}
    </div>
  );
}
