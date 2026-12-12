import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "@tanstack/react-router";
import { ArrowLeft, ChevronLeft, ChevronRight, ImagePlus, Plus, Scissors, Trash2, UserPlus } from "lucide-react";
import { toast } from "sonner";
import { mediaUrl } from "../lib/api";
import { remakeApi, type RemakeCast, type RemakeProject } from "../lib/remakeApi";
import { useRemake, useRemakeAction } from "../lib/remakeQueries";
import RemakeClipCard from "../components/RemakeClipCard";
import RemakeFrameCard from "../components/RemakeFrameCard";
import VideoPlayer from "../components/VideoPlayer";
import ImageModal from "../components/ImageModal";

const FPS = 24;

function SourcePicker({ project, onPick, onClip }: { project: RemakeProject; onPick: (frame: number) => void; onClip: (a: number, b: number) => void }) {
  const video = useRef<HTMLVideoElement>(null);
  const [frame, setFrame] = useState(0);
  const [mark, setMark] = useState<number | null>(null);
  const last = Math.max(0, project.source.frames - 1);
  const seek = (f: number) => {
    const n = Math.max(0, Math.min(last, Math.round(f)));
    setFrame(n);
    if (video.current) video.current.currentTime = (n + 0.5) / FPS; // the middle of the frame, so it never lands on the previous one
  };
  useEffect(() => {
    const v = video.current;
    if (!v) return;
    const onTime = () => setFrame(Math.max(0, Math.min(last, Math.floor(v.currentTime * FPS))));
    v.addEventListener("timeupdate", onTime);
    return () => v.removeEventListener("timeupdate", onTime);
  }, [last]);
  const picked = new Set(project.frames.map((f) => f.frame));
  return (
    <div>
      <video ref={video} src={mediaUrl(project.source.preview_url) ?? undefined} controls muted className="max-h-[28rem] w-full rounded border border-border bg-black" data-testid="source-video" />
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <button type="button" title="Back 12 frames" onClick={() => seek(frame - 12)}><ChevronLeft size={14} /><ChevronLeft size={14} className="-ml-2" /></button>
        <button type="button" title="Back 1 frame" onClick={() => seek(frame - 1)}><ChevronLeft size={14} /></button>
        <input type="range" min={0} max={last} value={frame} onChange={(e) => seek(Number(e.target.value))} className="min-w-48 flex-1" data-testid="frame-slider" />
        <button type="button" title="Forward 1 frame" onClick={() => seek(frame + 1)}><ChevronRight size={14} /></button>
        <button type="button" title="Forward 12 frames" onClick={() => seek(frame + 12)}><ChevronRight size={14} /><ChevronRight size={14} className="-ml-2" /></button>
        <input type="number" min={0} max={last} value={frame} onChange={(e) => seek(Number(e.target.value) || 0)} className="w-20" data-testid="frame-number" />
        <span className="text-xs text-text-muted">of {project.source.frames} · {(frame / FPS).toFixed(2)} s</span>
        <button type="button" disabled={picked.has(frame)} onClick={() => onPick(frame)} className="btn-primary flex items-center gap-1" data-testid="pick-frame">
          <Plus size={14} /> {picked.has(frame) ? "Already picked" : `Pick frame ${frame}`}
        </button>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2 text-sm">
        <button type="button" onClick={() => setMark(frame)} className="flex items-center gap-1"><Scissors size={14} /> Clip starts here</button>
        {mark !== null && <span className="text-text-muted">start {mark}</span>}
        <button type="button" disabled={mark === null || frame <= mark} onClick={() => { if (mark !== null) { onClip(mark, frame + 1); setMark(null); } }} data-testid="clip-ends-here">
          Clip ends here and add it
        </button>
        <button type="button" onClick={() => onClip(0, project.source.frames)} title="One clip over the whole video">Whole video as one clip</button>
      </div>
    </div>
  );
}

function CastSection({ project, id }: { project: RemakeProject; id: string }) {
  const addRef = useRemakeAction(id, (file: File) => remakeApi.addRef(id, file));
  const delRef = useRemakeAction(id, (refId: string) => remakeApi.deleteRef(id, refId));
  const patch = useRemakeAction(id, (body: { cast: Partial<RemakeCast>[] }) => remakeApi.patch(id, body));
  const fileRef = useRef<HTMLInputElement>(null);
  const [cast, setCast] = useState(project.cast);
  useEffect(() => setCast(project.cast), [project.cast]);
  const [zoomRef, setZoomRef] = useState<string | null>(null);
  const zoomed = project.refs.find((r) => r.id === zoomRef);
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <ImageModal src={zoomed ? mediaUrl(zoomed.url) ?? null : null} title={zoomed?.name || "Reference"} onClose={() => setZoomRef(null)} />
      <div>
        <h3 className="mb-1 text-sm font-semibold text-text-h">Reference images</h3>
        <div className="flex flex-wrap gap-2">
          {project.refs.map((r, i) => (
            <div key={r.id} className="relative">
              <img src={mediaUrl(r.url) ?? ""} alt={r.name} title={`${r.name} (image ${i + 2} in a prompt): click to enlarge`} onClick={() => setZoomRef(r.id)} className="h-20 w-20 cursor-zoom-in rounded border border-border object-cover" />
              <button type="button" title="Remove" className="absolute right-0 top-0 p-0.5" onClick={() => delRef.mutate(r.id)}><Trash2 size={11} /></button>
            </div>
          ))}
          <button type="button" className="flex h-20 w-20 flex-col items-center justify-center gap-1 text-xs" onClick={() => fileRef.current?.click()} data-testid="add-ref">
            <ImagePlus size={18} /> Add
          </button>
          <input ref={fileRef} type="file" accept="image/*" multiple hidden onChange={(e) => { Array.from(e.target.files ?? []).forEach((f) => addRef.mutate(f)); e.target.value = ""; }} />
        </div>
      </div>
      <div>
        <div className="mb-1 flex items-center gap-2">
          <h3 className="text-sm font-semibold text-text-h">Cast (names and looks go into the clip prompt)</h3>
          <button type="button" className="ml-auto flex items-center gap-1 px-2 py-0.5 text-xs" onClick={() => patch.mutate({ cast: [...cast, { name: `Character ${cast.length + 1}`, description: "" }] })}><UserPlus size={12} /> Add</button>
        </div>
        {cast.map((c, i) => (
          <div key={c.id} className="mb-2 flex gap-2">
            <input value={c.name} className="w-32" onChange={(e) => setCast(cast.map((x, k) => (k === i ? { ...x, name: e.target.value } : x)))} onBlur={() => patch.mutate({ cast })} />
            <input value={c.description} placeholder="look: short gray combed hair, white shirt, red tie" className="flex-1" onChange={(e) => setCast(cast.map((x, k) => (k === i ? { ...x, description: e.target.value } : x)))} onBlur={() => patch.mutate({ cast })} />
            <button type="button" title="Remove" onClick={() => patch.mutate({ cast: cast.filter((_, k) => k !== i) })}><Trash2 size={13} /></button>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function RemakeDetail() {
  const { id } = useParams({ from: "/remakes/$id" });
  const { data: project, error } = useRemake(id);
  const patch = useRemakeAction(id, (body: Parameters<typeof remakeApi.patch>[1]) => remakeApi.patch(id, body));
  const addFrame = useRemakeAction(id, (frame: number) => remakeApi.addFrame(id, frame), "Frame picked");
  const patchFrame = useRemakeAction(id, ({ fid, body }: { fid: string; body: Parameters<typeof remakeApi.patchFrame>[2] }) => remakeApi.patchFrame(id, fid, body));
  const delFrame = useRemakeAction(id, (fid: string) => remakeApi.deleteFrame(id, fid));
  const editFrame = useRemakeAction(id, ({ fid, count }: { fid: string; count: number }) => remakeApi.editFrame(id, fid, count), "Editing queued");
  const masks = useRemakeAction(id, (fid: string) => remakeApi.previewMasks(id, fid));
  const addClip = useRemakeAction(id, (body: Parameters<typeof remakeApi.addClip>[1]) => remakeApi.addClip(id, body), "Clip added");
  const patchClip = useRemakeAction(id, ({ cid, body }: { cid: string; body: Parameters<typeof remakeApi.patchClip>[2] }) => remakeApi.patchClip(id, cid, body));
  const delClip = useRemakeAction(id, (cid: string) => remakeApi.deleteClip(id, cid));
  const genClip = useRemakeAction(id, (cid: string) => remakeApi.generateClip(id, cid), "Clip queued");
  const cancelClip = useRemakeAction(id, (cid: string) => remakeApi.cancelClip(id, cid));
  const assemble = useRemakeAction(id, () => remakeApi.assemble(id), "Film assembled");
  const [description, setDescription] = useState("");
  useEffect(() => setDescription(project?.settings.source_description ?? ""), [project?.settings.source_description]);

  if (error) return <div className="mx-auto max-w-5xl px-4 py-6 text-danger">{(error as Error).message}</div>;
  if (!project) return <div className="mx-auto max-w-5xl px-4 py-6 text-text-muted">Loading…</div>;
  const [w, h] = project.source.work_size;

  return (
    <div className="mx-auto max-w-6xl px-4 pb-52 pt-6">
      <div className="mb-4 flex flex-wrap items-center gap-3 border-b border-border pb-4">
        <div>
          <Link to="/remakes" className="mb-1 inline-flex items-center gap-1 text-sm text-text-muted no-underline"><ArrowLeft size={14} /> Remake</Link>
          <h1 className="text-2xl font-bold tracking-tight text-text-h">{project.title}</h1>
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-2 text-sm">
          <label className="flex items-center gap-1" title="Preview is about 0.4 megapixels (fast); Final uses WanGP's maximum of 1280x736 (0.94 MP).">
            Quality
            <select value={project.settings.quality} onChange={(e) => patch.mutate({ quality: e.target.value })} data-testid="quality">
              <option value="preview">Preview</option>
              <option value="final">Final</option>
            </select>
          </label>
          <span className="text-xs text-text-muted">clips render at {w}x{h}</span>
          <button type="button" disabled={!project.clips.some((c) => c.output_url) || assemble.isPending} onClick={() => assemble.mutate()} className="btn-primary" data-testid="assemble">
            {assemble.isPending ? "Assembling…" : "Assemble film"}
          </button>
        </div>
      </div>

      <section className="mb-6">
        <h2 className="mb-2 text-lg font-semibold text-text-h">1. Source video</h2>
        <SourcePicker project={project} onPick={(f) => addFrame.mutate(f)} onClip={(a, b) => addClip.mutate({ start: a, end: b, pins: [] })} />
        <input value={description} placeholder="What the source shows (goes into every clip prompt): a handheld street scene, a man dancing in the crowd..." onChange={(e) => setDescription(e.target.value)} onBlur={() => description !== project.settings.source_description && patch.mutate({ source_description: description })} className="mt-2 w-full" />
      </section>

      <section className="mb-6">
        <h2 className="mb-2 text-lg font-semibold text-text-h">2. Cast and reference images</h2>
        <CastSection project={project} id={id} />
      </section>

      <section className="mb-6">
        <h2 className="mb-2 text-lg font-semibold text-text-h">3. Frames to edit ({project.frames.length})</h2>
        {project.frames.length === 0 && <p className="text-sm text-text-muted">Pick any frames from the video above. Each one is edited with Qwen and your references.</p>}
        <div className="flex flex-col gap-3">
          {project.frames.map((f) => (
            <RemakeFrameCard key={f.id} project={project} frame={f} busy={editFrame.isPending || masks.isPending}
              onPatch={(body) => patchFrame.mutate({ fid: f.id, body })}
              onEdit={(count) => editFrame.mutate({ fid: f.id, count })}
              onMasks={() => masks.mutate(f.id, { onError: (e) => toast.error((e as Error).message) })}
              onDelete={() => delFrame.mutate(f.id)} />
          ))}
        </div>
      </section>

      <section className="mb-6">
        <h2 className="mb-2 text-lg font-semibold text-text-h">4. Clips (each takes up to {project.max_pins} pinned frames)</h2>
        {project.clips.length === 0 && <p className="text-sm text-text-muted">Mark where a clip starts and ends in the video above, or use the whole video as one clip.</p>}
        <div className="flex flex-col gap-3">
          {project.clips.map((c) => (
            <RemakeClipCard key={c.id} project={project} clip={c}
              onPatch={(body) => patchClip.mutate({ cid: c.id, body })}
              onGenerate={() => genClip.mutate(c.id)} onCancel={() => cancelClip.mutate(c.id)} onDelete={() => delClip.mutate(c.id)} />
          ))}
        </div>
      </section>

      {project.final.url && (
        <section className="mb-6">
          <h2 className="mb-2 text-lg font-semibold text-text-h">Final film</h2>
          <div className="max-w-3xl"><VideoPlayer src={mediaUrl(project.final.url) ?? ""} /></div>
        </section>
      )}
    </div>
  );
}
