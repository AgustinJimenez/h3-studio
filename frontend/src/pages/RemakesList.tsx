import { useRef, useState } from "react";
import { Link, useNavigate } from "@tanstack/react-router";
import { ArrowLeft, Trash2, Upload } from "lucide-react";
import { useCreateRemake, useDeleteRemake, useRemakes } from "../lib/remakeQueries";
import type { RemakeProject } from "../lib/remakeApi";
import ConfirmDialog from "../components/ConfirmDialog";
import StatusBadge from "../components/StatusBadge";

function overall(p: RemakeProject): string {
  const items = [...p.frames.map((f) => f.status), ...p.clips.map((c) => c.status)];
  if (p.final.status === "done") return "done";
  if (items.includes("running")) return "running";
  if (items.includes("queued")) return "queued";
  if (items.includes("failed")) return "failed";
  return "draft";
}

export default function RemakesList() {
  const { data: projects, error } = useRemakes();
  const create = useCreateRemake();
  const remove = useDeleteRemake();
  const navigate = useNavigate();
  const [title, setTitle] = useState("");
  const [over, setOver] = useState(false);
  const [toDelete, setToDelete] = useState<RemakeProject | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  async function upload(file: File) {
    const project = await create.mutateAsync({ title: title.trim() || file.name.replace(/\.[^.]+$/, ""), file });
    if (project) await navigate({ to: "/remakes/$id", params: { id: project.id } });
  }

  return (
    <div className="mx-auto max-w-5xl px-4 pb-52 pt-6">
      <div className="mb-6 border-b border-border pb-5">
        <Link to="/" className="mb-1 inline-flex items-center gap-1 text-sm text-text-muted no-underline">
          <ArrowLeft size={14} /> Projects
        </Link>
        <h1 className="text-3xl font-bold tracking-tight text-text-h">Remake</h1>
        <p className="mt-1 text-sm text-text-muted">
          Re-cast the people of a video from a few edited frames (Viggle Remake): pick frames, edit them with Qwen and your reference images, then generate clips of up to 4 frames each.
        </p>
      </div>

      {error && <div className="mb-4 rounded-lg border border-danger px-4 py-3 text-danger">{(error as Error).message}</div>}

      <div
        data-testid="drop-zone"
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          const file = e.dataTransfer.files?.[0];
          if (file) void upload(file);
        }}
        className={`mb-6 flex flex-col items-center gap-3 rounded-xl border-2 border-dashed px-6 py-10 text-center ${over ? "border-accent bg-bg-alt" : "border-border"}`}
      >
        <Upload size={28} className="text-text-muted" />
        <p className="text-text-muted">Drop a video here, or choose a file</p>
        <div className="flex flex-wrap items-center justify-center gap-2">
          <input placeholder="Title (optional)" value={title} onChange={(e) => setTitle(e.target.value)} className="w-56" />
          <input
            ref={fileRef}
            type="file"
            accept="video/*"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) void upload(file);
            }}
          />
        </div>
        {create.isPending && <p className="text-sm text-text-muted">Uploading and preparing the 24 fps copy…</p>}
      </div>

      <div className="grid gap-3 sm:grid-cols-2">
        {(projects ?? []).map((p) => (
          <div key={p.id} className="flex gap-3 rounded-lg border border-border bg-bg-alt p-3">
            <div className="min-w-0 flex-1">
              <Link to="/remakes/$id" params={{ id: p.id }} className="block truncate text-lg font-semibold text-text-h no-underline">
                {p.title}
              </Link>
              <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-text-muted">
                <StatusBadge status={overall(p)} />
                <span>{p.source.frames} frames</span>
                <span>{p.frames.length} picked</span>
                <span>{p.clips.length} clips</span>
              </div>
            </div>
            <button className="self-start" title="Delete" onClick={() => setToDelete(p)}>
              <Trash2 size={14} />
            </button>
          </div>
        ))}
        {projects && projects.length === 0 && <p className="text-text-muted">No remake projects yet.</p>}
      </div>

      <ConfirmDialog
        open={toDelete !== null}
        onOpenChange={(o) => !o && setToDelete(null)}
        title={`Delete “${toDelete?.title ?? ""}”?`}
        description="The uploaded video, the edited frames, every generated clip and the final video are deleted."
        onConfirm={() => toDelete && remove.mutate(toDelete.id)}
      />
    </div>
  );
}
