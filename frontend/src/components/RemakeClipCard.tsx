import { useEffect, useState } from "react";
import { Loader2, Play, Square, Trash2 } from "lucide-react";
import { mediaUrl } from "../lib/api";
import type { RemakeClip, RemakeProject } from "../lib/remakeApi";
import StatusBadge from "./StatusBadge";
import VideoPlayer from "./VideoPlayer";

type Props = {
  project: RemakeProject;
  clip: RemakeClip;
  onPatch: (body: { start?: number; end?: number; pins?: string[]; action?: string; seed?: number | null }) => void;
  onGenerate: () => void;
  onCancel: () => void;
  onDelete: () => void;
};

export default function RemakeClipCard({ project, clip, onPatch, onGenerate, onCancel, onDelete }: Props) {
  const [start, setStart] = useState(String(clip.start));
  const [end, setEnd] = useState(String(clip.end));
  const [action, setAction] = useState(clip.action);
  useEffect(() => { setStart(String(clip.start)); setEnd(String(clip.end)); }, [clip.start, clip.end]);
  useEffect(() => setAction(clip.action), [clip.action]);
  const active = clip.status === "queued" || clip.status === "running";
  // A frame can be pinned when it sits inside this clip and already has an edited take.
  const candidates = project.frames.filter((f) => f.frame >= clip.start && f.frame < clip.end);
  const toggle = (id: string) => {
    const on = clip.pins.includes(id);
    if (!on && clip.pins.length >= project.max_pins) return;
    onPatch({ pins: on ? clip.pins.filter((x) => x !== id) : [...clip.pins, id] });
  };
  const commitRange = () => {
    const s = Math.max(0, parseInt(start, 10) || 0);
    const e = parseInt(end, 10) || clip.end;
    if (s !== clip.start || e !== clip.end) onPatch({ start: s, end: e });
  };
  return (
    <div className="rounded-lg border border-border bg-bg-alt p-3" data-testid={`clip-card-${clip.start}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h3 className="text-base font-semibold text-text-h">Clip</h3>
        <label className="flex items-center gap-1 text-sm">from <input type="number" value={start} disabled={active} onChange={(e) => setStart(e.target.value)} onBlur={commitRange} className="w-20" /></label>
        <label className="flex items-center gap-1 text-sm">to <input type="number" value={end} disabled={active} onChange={(e) => setEnd(e.target.value)} onBlur={commitRange} className="w-20" /></label>
        <span className="text-xs text-text-muted">{clip.end - clip.start} frames ({((clip.end - clip.start) / 24).toFixed(1)} s), rendered as {clip.length}</span>
        <StatusBadge status={clip.status} />
        <button className="ml-auto" title="Delete this clip" disabled={active} onClick={onDelete}><Trash2 size={14} /></button>
      </div>
      <div className="mb-2">
        <div className="mb-1 text-xs font-semibold text-text-muted">Pinned frames ({clip.pins.length}/{project.max_pins}): the edited takes this clip must pass through</div>
        {candidates.length === 0 && <p className="text-xs text-text-muted">No picked frame falls inside this range. Pick frames above, or change the range.</p>}
        <div className="flex flex-wrap gap-2">
          {candidates.map((f) => {
            const take = f.takes.find((t) => t.id === f.chosen) ?? f.takes[0];
            const on = clip.pins.includes(f.id);
            return (
              <button key={f.id} type="button" disabled={active || !take || (!on && clip.pins.length >= project.max_pins)} onClick={() => toggle(f.id)}
                title={take ? `frame ${f.frame}` : `frame ${f.frame} has no edited take yet`}
                className={`w-24 overflow-hidden rounded border-2 p-0 ${on ? "border-accent" : "border-border opacity-70"}`}>
                {take ? <img src={mediaUrl(take.url) ?? ""} alt={`frame ${f.frame}`} className="w-full" /> : <div className="flex h-14 items-center justify-center text-xs text-text-muted">not edited</div>}
                <div className="text-xs">{f.frame}</div>
              </button>
            );
          })}
        </div>
      </div>
      <div className="mb-2">
        <input value={action} placeholder="What happens (optional): e.g. the man confronts the dancer and points at him" onChange={(e) => setAction(e.target.value)} onBlur={() => action !== clip.action && onPatch({ action })} className="w-full" />
      </div>
      {clip.problems.length > 0 && <div className="mb-2 rounded border border-danger px-2 py-1 text-xs text-danger">{clip.problems.join("; ")}</div>}
      {clip.error && <div className="mb-2 rounded border border-danger px-2 py-1 text-xs text-danger">{clip.error}</div>}
      <div className="flex items-center gap-2">
        {active ? (
          <button type="button" onClick={onCancel} className="flex items-center gap-1"><Square size={14} /> Cancel</button>
        ) : (
          <button type="button" disabled={clip.pins.length === 0 || clip.problems.length > 0} onClick={onGenerate} className="btn-primary flex items-center gap-1">
            <Play size={14} /> {clip.output_url ? "Generate again" : `Generate frames ${clip.start} to ${clip.end}`}
          </button>
        )}
        {active && <Loader2 size={14} className="animate-spin" />}
      </div>
      {clip.output_url && <div className="mt-2 max-w-xl"><VideoPlayer src={mediaUrl(clip.output_url) ?? ""} /></div>}
    </div>
  );
}
