import { useEffect, useRef, useState } from "react";
import { Check, Eraser, Loader2, ScanSearch, Sparkles, Trash2, UserPlus } from "lucide-react";
import { mediaUrl } from "../lib/api";
import type { RemakeFrame, RemakePerson, RemakeProject } from "../lib/remakeApi";
import StatusBadge from "./StatusBadge";
import ImageModal from "./ImageModal";

type Props = {
  project: RemakeProject;
  frame: RemakeFrame;
  busy: boolean;
  onPatch: (body: { prompt?: string; ref_ids?: string[]; people?: RemakePerson[]; chosen?: string }) => void;
  onEdit: (count: number) => void;
  onMasks: () => void;
  onDelete: () => void;
};

const COLORS = ["#ef4444", "#22c55e", "#f59e0b", "#06b6d4"];
const emptyPerson = (n: number): RemakePerson => ({ label: `person ${n}`, box: null, text: "", select: "largest", index: 0, cast_id: null, ref_ids: [], prompt: "" });

// The frame with the boxes drawn so far; with a person selected, dragging on the image draws that person's box (in the image's own pixels).
function BoxCanvas({ frame, people, drawing, showMasks, onBox }: { frame: RemakeFrame; people: RemakePerson[]; drawing: number | null; showMasks: boolean; onBox: (i: number, box: number[]) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  const url = mediaUrl(showMasks && frame.mask_url ? frame.mask_url : frame.image_url);
  const pos = (e: React.MouseEvent) => {
    const r = ref.current!.getBoundingClientRect();
    return { x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)) };
  };
  const rect = (b: { x0: number; y0: number; x1: number; y1: number }) => ({
    left: `${Math.min(b.x0, b.x1) * 100}%`, top: `${Math.min(b.y0, b.y1) * 100}%`, width: `${Math.abs(b.x1 - b.x0) * 100}%`, height: `${Math.abs(b.y1 - b.y0) * 100}%`,
  });
  return (
    <div
      ref={ref}
      data-testid="box-canvas"
      className={`relative select-none overflow-hidden rounded border border-border ${drawing !== null ? "cursor-crosshair" : ""}`}
      style={{ aspectRatio: `${frame.width} / ${frame.height}` }}
      onMouseDown={(e) => {
        if (drawing === null) return;
        e.preventDefault();
        const p = pos(e);
        setDrag({ x0: p.x, y0: p.y, x1: p.x, y1: p.y });
      }}
      onMouseMove={(e) => {
        if (!drag) return;
        const p = pos(e);
        setDrag({ ...drag, x1: p.x, y1: p.y });
      }}
      onMouseUp={() => {
        if (!drag || drawing === null) return setDrag(null);
        if (Math.abs(drag.x1 - drag.x0) > 0.01 && Math.abs(drag.y1 - drag.y0) > 0.01) {
          onBox(drawing, [Math.min(drag.x0, drag.x1) * frame.width, Math.min(drag.y0, drag.y1) * frame.height, Math.max(drag.x0, drag.x1) * frame.width, Math.max(drag.y0, drag.y1) * frame.height].map(Math.round));
        }
        setDrag(null);
      }}
      onMouseLeave={() => setDrag(null)}
    >
      {url && <img src={url} alt={`frame ${frame.frame}`} draggable={false} className="h-full w-full object-contain" />}
      {people.map(
        (p, i) =>
          p.box && (
            <div
              key={i}
              className="pointer-events-none absolute border-2"
              style={{ borderColor: COLORS[i % COLORS.length], ...rect({ x0: p.box[0] / frame.width, y0: p.box[1] / frame.height, x1: p.box[2] / frame.width, y1: p.box[3] / frame.height }) }}
            >
              <span className="absolute left-0 top-0 px-1 text-xs font-semibold text-white" style={{ background: COLORS[i % COLORS.length] }}>
                {p.label || i + 1}
              </span>
            </div>
          ),
      )}
      {drag && <div className="pointer-events-none absolute border-2 border-dashed border-white" style={rect(drag)} />}
    </div>
  );
}

export default function RemakeFrameCard({ project, frame, busy, onPatch, onEdit, onMasks, onDelete }: Props) {
  const [prompt, setPrompt] = useState(frame.prompt);
  const [people, setPeople] = useState<RemakePerson[]>(frame.people);
  const [drawing, setDrawing] = useState<number | null>(null);
  const [count, setCount] = useState(1);
  const [showMasks, setShowMasks] = useState(false);
  const [zoom, setZoom] = useState<string | null>(null);
  const zoomTake = frame.takes.find((t) => t.id === zoom);
  useEffect(() => setPrompt(frame.prompt), [frame.prompt]);
  useEffect(() => setPeople(frame.people), [frame.people]);
  const active = frame.status === "queued" || frame.status === "running";
  const hasBoxes = people.some((p) => p.box);
  const savePeople = (next: RemakePerson[]) => {
    setPeople(next);
    onPatch({ people: next });
  };
  const toggleRef = (list: string[], id: string) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);

  return (
    <div className="rounded-lg border border-border bg-bg-alt p-3" data-testid={`frame-card-${frame.frame}`}>
      <div className="mb-2 flex items-center gap-2">
        <h3 className="text-base font-semibold text-text-h">Frame {frame.frame}</h3>
        <span className="text-xs text-text-muted">{(frame.frame / 24).toFixed(2)} s</span>
        <StatusBadge status={frame.status} />
        <button className="ml-auto" title="Remove this frame" disabled={active} onClick={onDelete}>
          <Trash2 size={14} />
        </button>
      </div>
      <div className="grid gap-3 lg:grid-cols-[minmax(0,34rem)_1fr]">
        <div>
          <BoxCanvas frame={frame} people={people} drawing={drawing} showMasks={showMasks} onBox={(i, box) => { setDrawing(null); savePeople(people.map((p, k) => (k === i ? { ...p, box } : p))); }} />
          {frame.mask_url && (
            <label className="mt-1 flex items-center gap-1.5 text-xs text-text-muted">
              <input type="checkbox" checked={showMasks} onChange={(e) => setShowMasks(e.target.checked)} /> Show the masks
            </label>
          )}
          {frame.takes.length > 0 && (
            <div className="mt-2">
              <div className="mb-1 text-xs font-semibold text-text-muted">Edited takes: click one to enlarge it and choose it</div>
              <div className="grid grid-cols-2 gap-2">
                {frame.takes.map((t) => (
                  <button key={t.id} type="button" title={`seed ${t.seed}: click to enlarge`} onClick={() => setZoom(t.id)} className={`relative overflow-hidden rounded border-2 p-0 ${frame.chosen === t.id ? "border-accent" : "border-border"}`}>
                    <img src={mediaUrl(t.url) ?? ""} alt={`take ${t.id}`} className="w-full" />
                    {frame.chosen === t.id && <Check size={16} className="absolute right-1 top-1 rounded bg-accent p-0.5 text-white" />}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
        <div className="flex flex-col gap-2">
          <div>
            <div className="mb-1 text-xs font-semibold text-text-muted">Reference images for this frame</div>
            {project.refs.length === 0 && <p className="text-xs text-text-muted">Upload reference images in the Cast section first.</p>}
            <div className="flex flex-wrap gap-2">
              {project.refs.map((r, i) => (
                <button key={r.id} type="button" title={`${r.name || "reference"} (image ${i + 2} in the prompt)`} onClick={() => onPatch({ ref_ids: toggleRef(frame.ref_ids, r.id) })}
                  className={`h-14 w-14 overflow-hidden rounded border-2 p-0 ${frame.ref_ids.includes(r.id) ? "border-accent" : "border-border opacity-60"}`}>
                  <img src={mediaUrl(r.url) ?? ""} alt={r.name} className="h-full w-full object-cover" />
                </button>
              ))}
            </div>
          </div>
          <div>
            <div className="mb-1 text-xs font-semibold text-text-muted">Prompt (image 1 is this frame, image 2, 3... are the references in order)</div>
            <textarea rows={3} value={prompt} placeholder="Replace the man in the black tank top in image 1 with the man from image 2..." onChange={(e) => setPrompt(e.target.value)} onBlur={() => prompt !== frame.prompt && onPatch({ prompt })} className="w-full" />
          </div>
          <div>
            <div className="mb-1 flex items-center gap-2 text-xs font-semibold text-text-muted">
              People to replace (one edit each, pasted inside their mask)
              <button type="button" className="ml-auto flex items-center gap-1 px-2 py-0.5 text-xs" onClick={() => savePeople([...people, emptyPerson(people.length + 1)])}>
                <UserPlus size={12} /> Add person
              </button>
            </div>
            {people.map((p, i) => (
              <div key={i} className="mb-2 rounded border border-border p-2" style={{ borderLeft: `4px solid ${COLORS[i % COLORS.length]}` }}>
                <div className="flex flex-wrap items-center gap-2">
                  <input value={p.label} onChange={(e) => setPeople(people.map((x, k) => (k === i ? { ...x, label: e.target.value } : x)))} onBlur={() => onPatch({ people })} className="w-44" placeholder="who (e.g. the shirtless man)" />
                  <select value={p.cast_id ?? ""} onChange={(e) => savePeople(people.map((x, k) => (k === i ? { ...x, cast_id: e.target.value || null } : x)))} className="w-32">
                    <option value="">cast…</option>
                    {project.cast.map((c) => (
                      <option key={c.id} value={c.id}>{c.name}</option>
                    ))}
                  </select>
                  <button type="button" className={`px-2 py-0.5 text-xs ${drawing === i ? "bg-accent text-white" : ""}`} onClick={() => setDrawing(drawing === i ? null : i)}>
                    {p.box ? "Redraw box" : "Draw box"}
                  </button>
                  <button type="button" title="Remove" className="px-1" onClick={() => savePeople(people.filter((_, k) => k !== i))}>
                    <Eraser size={12} />
                  </button>
                </div>
                {!p.box && (
                  <input value={p.text} placeholder="or let SAM find them: e.g. man in a black tank top" onChange={(e) => setPeople(people.map((x, k) => (k === i ? { ...x, text: e.target.value } : x)))} onBlur={() => onPatch({ people })} className="mt-1 w-full" />
                )}
                <textarea
                  rows={2}
                  value={p.prompt}
                  placeholder={`Prompt for this person (empty = automatic): Replace ${p.label || "the person"} in image 1 with the person from image 2, wearing the outfit shown there. He keeps the exact pose, head direction, expression and size...`}
                  onChange={(e) => setPeople(people.map((x, k) => (k === i ? { ...x, prompt: e.target.value } : x)))}
                  onBlur={() => onPatch({ people })}
                  className="mt-1 w-full text-xs"
                />
                <div className="mt-1 flex flex-wrap gap-1">
                  {project.refs.map((r) => (
                    <button key={r.id} type="button" title={r.name || "reference"} onClick={() => savePeople(people.map((x, k) => (k === i ? { ...x, ref_ids: toggleRef(x.ref_ids, r.id) } : x)))}
                      className={`h-9 w-9 overflow-hidden rounded border-2 p-0 ${p.ref_ids.includes(r.id) ? "border-accent" : "border-border opacity-50"}`}>
                      <img src={mediaUrl(r.url) ?? ""} alt={r.name} className="h-full w-full object-cover" />
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </div>
          {frame.error && <div className="rounded border border-danger px-2 py-1 text-xs text-danger">{frame.error}</div>}
          <div className="flex flex-wrap items-center gap-2">
            {hasBoxes && (
              <button type="button" disabled={busy || active} onClick={() => { onMasks(); setShowMasks(true); }} className="flex items-center gap-1">
                <ScanSearch size={14} /> Preview masks
              </button>
            )}
            <label className="flex items-center gap-1 text-xs text-text-muted">
              takes
              <input type="number" min={1} max={6} value={count} onChange={(e) => setCount(Math.max(1, Math.min(6, Number(e.target.value) || 1)))} className="w-14" />
            </label>
            <button type="button" disabled={active || busy} onClick={() => onEdit(count)} className="btn-primary flex items-center gap-1">
              {active ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />} {active ? (frame.status === "queued" ? "Queued…" : "Editing…") : "Edit with Qwen"}
            </button>
          </div>
        </div>
      </div>
      <ImageModal
        src={zoomTake ? mediaUrl(zoomTake.url) ?? null : null}
        title={`Frame ${frame.frame}, take seed ${zoomTake?.seed ?? ""}`}
        onClose={() => setZoom(null)}
        actionLabel={zoomTake && frame.chosen !== zoomTake.id ? "Use this take" : undefined}
        onAction={() => zoomTake && onPatch({ chosen: zoomTake.id })}
      />
    </div>
  );
}
