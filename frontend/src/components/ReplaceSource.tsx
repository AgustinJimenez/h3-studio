import { useState } from "react";
import ConfirmDialog from "./ConfirmDialog";
import type { SwapProject } from "../schemas";

// Puts another video underneath the project (same length): typically the finished first swap, so a second person can be swapped on
// top of it. Scenes, cast, texts and manual masks stay (frame numbers are converted to the new frame rate); passes are planned again.
export default function ReplaceSource({ project, busy, onReplace }: { project: SwapProject; busy: boolean; onReplace: (b: { use_final?: boolean; path?: string }) => void }) {
  const [path, setPath] = useState("");
  const [ask, setAsk] = useState<null | { use_final?: boolean; path?: string; what: string }>(null);
  const hasFinal = project.final.status === "done";
  const prev = project.source.previous;
  return (
    <div className="mt-2 max-w-md space-y-1 rounded border border-border bg-bg-alt p-2 text-xs">
      <div className="font-semibold text-text-h">Use another video as the source</div>
      <div className="text-text-muted">
        For a second swap on top of the first: the scenes, cast, texts and manual masks stay; their frame numbers are converted to the new video's
        frame rate, and the passes are planned again (earlier runs stay in each pass's history). The new video must have the same length.
      </div>
      {prev && <div className="text-text-muted">The video before this one: {prev.path} ({prev.frames} frames at {prev.fps} fps).</div>}
      <div className="flex flex-wrap items-center gap-2 pt-1">
        <button className="py-0.5 text-xs" disabled={busy || !hasFinal} onClick={() => setAsk({ use_final: true, what: "this project's assembled final video" })}
          title={hasFinal ? "The film assembled from this project's results" : "Assemble the final video first"}>
          Use the assembled final video
        </button>
      </div>
      <div className="flex gap-1">
        <input className="flex-1 text-xs" placeholder="or the path of a video file on this PC" value={path} onChange={(e) => setPath(e.target.value)} />
        <button className="py-0.5 text-xs" disabled={busy || !path.trim()} onClick={() => setAsk({ path: path.trim(), what: path.trim() })}>
          Use this file
        </button>
      </div>
      <ConfirmDialog
        open={ask !== null}
        onOpenChange={(o) => !o && setAsk(null)}
        title="Replace the source video?"
        description={`The project will work on ${ask?.what ?? ""}. Scenes, cast and texts stay; the passes are planned again.`}
        confirmLabel="Replace"
        onConfirm={() => {
          if (ask) onReplace({ use_final: ask.use_final, path: ask.path });
          setAsk(null);
        }}
      />
    </div>
  );
}
