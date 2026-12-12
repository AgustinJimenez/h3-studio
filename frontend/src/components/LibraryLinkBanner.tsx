import { useState } from "react";
import { Link } from "@tanstack/react-router";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "../lib/api";
import type { Character } from "../schemas";

// On a character's page: whether it comes from the shared library, and the two ways to keep it in step: take the
// library's version, or save this one to the library (which also updates every other video that uses it).
export default function LibraryLinkBanner({ videoId, character }: { videoId: string; character: Character }) {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["character", videoId, character.id] });
    qc.invalidateQueries({ queryKey: ["video"] });
  };

  async function run(action: () => Promise<unknown>, done: string) {
    setBusy(true);
    try {
      await action();
      refresh();
      toast.success(done);
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!character.library_id) {
    return (
      <div className="mb-4 flex flex-wrap items-center gap-3 rounded-lg border border-dashed border-border px-3 py-2 text-sm">
        <span className="opacity-75">Only in this video.</span>
        <button type="button" disabled={busy} className="py-1 text-xs" onClick={() => run(() => api.saveToLibrary(videoId, character.id), `${character.name} saved to the library`)}>
          Save to library
        </button>
        <span className="text-xs opacity-60">Copies its reference files into the shared library so any video can use it.</span>
      </div>
    );
  }
  return (
    <div className="mb-4 flex flex-wrap items-center gap-3 rounded-lg border border-accent px-3 py-2 text-sm">
      <span>
        From the <Link to="/assets">library</Link>.
      </span>
      <button type="button" disabled={busy} className="py-1 text-xs" onClick={() => run(() => api.pushToLibrary(videoId, character.id), "Library updated, and every video using it")}>
        Save changes to library
      </button>
      <button type="button" disabled={busy} className="py-1 text-xs" onClick={() => run(() => api.pullFromLibrary(videoId, character.id), "Updated from the library")}>
        Take the library's version
      </button>
      <span className="text-xs opacity-60">Saving updates every video that uses this character.</span>
    </div>
  );
}
