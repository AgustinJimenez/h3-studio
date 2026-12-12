import { mediaUrl } from "../lib/api";
import type { SwapProject } from "../schemas";

// The burned-in logo / watermark of the source: found automatically (backend/swap/overlay.py) and redrawn by a background job
// (overlay_clean.py). The scene steps wait until it finishes, because scenes are cut from the cleaned video.
export default function OverlayStatus({ project, busy, onToggle }: { project: SwapProject; busy: boolean; onToggle: (on: boolean, method?: "fast" | "redraw") => void }) {
  const o = project.source.overlay;
  const status = o?.status ?? "off";
  const preview = mediaUrl(project.source.overlay_preview_url);
  const working = status === "queued" || status === "running";
  const rendered = project.passes.some((p) => p.status === "done" || p.status === "queued" || p.status === "running");
  return (
    <div className="mt-2 max-w-md space-y-1 rounded border border-border bg-bg-alt p-2 text-xs">
      <div className="font-semibold text-text-h">Burned-in logo / watermark</div>
      {status === "off" && <div className="text-text-muted">Not removed. The app can look for one and redraw that area.</div>}
      {status === "none" && <div className="text-text-muted">None found{o?.reason ? `: ${o.reason}` : ""}.</div>}
      {working && (
        <div className="text-amber-400">
          {status === "queued" ? "Waiting in the queue" : "Removing it"}: the scene steps open when it is done (several minutes, it uses the GPU).
        </div>
      )}
      {status === "done" && <div className="text-status-done">Removed. Scenes are cut from the cleaned video; the original is kept.</div>}
      {status === "failed" && <div className="text-danger">Removal failed: {o?.error || "unknown error"}</div>}
      {preview && (status === "queued" || status === "running" || status === "done" || status === "failed") && (
        <img src={preview} alt="where the logo was found" className="w-full rounded border border-border" />
      )}
      <div className="flex flex-wrap gap-2 pt-1">
        {(status === "off" || status === "none" || status === "failed") && (
          <button className="py-0.5 text-xs" disabled={busy || rendered} onClick={() => onToggle(true)}
            title={rendered ? "Scenes were already rendered from this source" : "Looks for a burned-in logo and removes it"}>
            {status === "failed" ? "Try again" : "Find and remove logo (fast)"}
          </button>
        )}
        {(status === "off" || status === "none" || status === "failed" || status === "done") && !rendered && (
          <button className="py-0.5 text-xs" disabled={busy} onClick={() => onToggle(true, "redraw")}
            title="Redraws the logo's area with the H3 model: much slower (about 30 minutes for 18 s, a queued GPU job) but it can rebuild fine detail behind the logo">
            Redraw with H3 (slow)
          </button>
        )}
        {working && (
          <button className="py-0.5 text-xs" disabled={busy} onClick={() => onToggle(false)}>
            Cancel
          </button>
        )}
        {status === "done" && (
          <button className="py-0.5 text-xs" disabled={busy || rendered} onClick={() => onToggle(false)}
            title={rendered ? "Scenes were already rendered from the cleaned source" : "Go back to the original video"}>
            Use the original instead
          </button>
        )}
      </div>
    </div>
  );
}
