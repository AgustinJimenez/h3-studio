import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ChevronUp, Film, Music, Plus, StickyNote, X } from "lucide-react";
import { api, mediaUrl, referencePreviewUrl } from "../lib/api";
import { useVideo } from "../lib/queries";
import { useStudioFocus } from "../lib/studioFocus";
import { renderedFrames } from "../lib/frames";
import type { Clip } from "../schemas";

const FPS = 24;

const STATUS_DOT: Record<string, string> = {
  draft: "bg-status-draft",
  queued: "bg-status-queued",
  running: "bg-status-running",
  done: "bg-status-done",
  failed: "bg-status-failed",
};

// Seconds a clip adds to the film: its rendered length minus the frames trimmed off its start when joined.
function clipSeconds(c: Clip): number {
  return Math.max(0, renderedFrames(c.video_length) - (c.trim_start_frames ?? 0)) / FPS;
}

function poster(c: Clip): string | null {
  if (c.start_frame_path) return referencePreviewUrl(c.start_frame_path);
  const still = [...c.stills].reverse().find((s) => s.status === "done" && s.output_url);
  if (still) return mediaUrl(still.output_url ?? null);
  return mediaUrl(c.tail_frame_urls[c.tail_frame_urls.length - 1] ?? null);
}

function mmss(t: number): string {
  return `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(Math.floor(t % 60)).padStart(2, "0")}`;
}

// The film as a timeline: each clip as a block as wide as its length, a ruler in seconds, and a notes track (a short label
// per clip, "Opening scene", "Race event"..., kept on the clip as `note` and never sent to the model). Click a block to
// open that clip.
export default function ClipTimeline({
  videoId,
  clips,
  index,
  onSelect,
  onNote,
  onAddClip,
}: {
  onAddClip?: () => void;
  videoId: string;
  clips: Clip[];
  index: number;
  onSelect: (i: number) => void;
  onNote: (clipId: string, note: string) => void;
}) {
  const qc = useQueryClient();
  const { data: video } = useVideo(videoId);
  const soundtrack = video?.soundtrack ?? [];
  const fileInput = useRef<HTMLInputElement>(null);
  const [editing, setEditing] = useState("");
  const [uploading, setUploading] = useState(false);
  const [waveforms, setWaveforms] = useState(true);
  const [open, setOpen] = useState(true);
  useStudioFocus("timeline", () => {
    setOpen(true);
    document.getElementById("studio-timeline")?.scrollIntoView({ behavior: "smooth", block: "start" });
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["video", videoId] });
  const lengths = clips.map(clipSeconds);
  const total = lengths.reduce((a, b) => a + b, 0) || 1;
  const starts = lengths.map((_, i) => lengths.slice(0, i).reduce((a, b) => a + b, 0));
  const step = total > 120 ? 15 : total > 40 ? 5 : 2;
  const ticks = Array.from({ length: Math.floor(total / step) + 1 }, (_, i) => i * step);
  const pct = (t: number) => `${(t / total) * 100}%`;

  return (
    <div id="studio-timeline" className="panel scroll-mt-16">
      <div className="flex items-center gap-3 px-4 py-2.5 text-sm">
        <span className="font-semibold text-text-h">Storyboard / Timeline</span>
        <span className="text-xs text-text-muted">
          {clips.length} clips · {mmss(total)} · {clips.filter((c) => c.status === "done").length} rendered
        </span>
        <label className="ml-auto flex items-center gap-2 text-xs" title="Draw each audio file's waveform on its block">
          <button
            type="button"
            role="switch"
            aria-checked={waveforms}
            onClick={() => setWaveforms(!waveforms)}
            className={`relative h-5 w-9 rounded-full border-0 p-0 ${waveforms ? "bg-accent" : "bg-bg-alt"}`}
          >
            <span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-all ${waveforms ? "left-[1.1rem]" : "left-0.5"}`} />
          </button>
          Show audio waveforms
        </label>
        <button type="button" className="flex items-center border-0 bg-transparent p-1" onClick={() => setOpen(!open)} title={open ? "Collapse" : "Expand"}>
          {open ? <X size={15} /> : <ChevronUp size={15} />}
        </button>
      </div>
      {open && (
      <div className="overflow-x-auto px-4 pb-4">
        <div className="grid min-w-[720px] grid-cols-[7rem_minmax(0,1fr)_2.25rem] items-center gap-x-2 gap-y-1.5">
          <span />
          <div className="relative h-5 border-b border-border text-[10px] text-text-muted">
            {ticks.map((t) => (
              <span key={t} className="absolute top-0 -translate-x-1/2 whitespace-nowrap" style={{ left: pct(t) }}>
                {mmss(t)}
              </span>
            ))}
          </div>

          <span />
          <span className="flex items-center gap-1.5 text-xs text-text-muted">
            <Film size={14} /> Video Clips
          </span>
          <div className="relative h-16">
            {clips.map((c, i) => {
              const url = poster(c);
              return (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => onSelect(i)}
                  title={`Clip ${c.order + 1} · ${mmss(starts[i])}–${mmss(starts[i] + lengths[i])} · ${c.status}${c.note ? `\n${c.note}` : ""}`}
                  className={`absolute top-0 h-full overflow-hidden rounded border-2 bg-bg-alt p-0 ${i === index ? "z-10 border-accent" : "border-border"}`}
                  style={{ left: pct(starts[i]), width: `calc(${pct(lengths[i])} - 3px)` }}
                >
                  {url && <img src={url} alt="" className="h-full w-full object-cover opacity-85" />}
                  <span className="absolute left-1 top-1 rounded bg-black/65 px-1 text-[10px] font-semibold text-white">{c.order + 1}</span>
                  <span className={`absolute right-1 top-1 h-2 w-2 rounded-full ${STATUS_DOT[c.status] ?? "bg-status-draft"}`} />
                </button>
              );
            })}
          </div>

          <button type="button" className="flex h-9 w-9 items-center justify-center p-0" disabled={!onAddClip} onClick={onAddClip} title="Add a clip at the end">
            <Plus size={15} />
          </button>

          <span className="flex items-center gap-1.5 text-xs text-text-muted">
            <Music size={14} /> Audio
          </span>
          <div className="relative h-12 rounded border border-dashed border-border">
            {soundtrack.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setEditing(editing === t.id ? "" : t.id)}
                title={`${t.name} · starts at ${mmss(t.start)} · ${t.duration.toFixed(1)} s · volume ${Math.round(t.volume * 100)}%`}
                className={`absolute top-0 h-full overflow-hidden rounded border bg-accent/15 p-0 ${editing === t.id ? "z-10 border-accent" : "border-accent/40"}`}
                style={{ left: pct(Math.min(t.start, total)), width: pct(Math.max(0.2, Math.min(t.duration, total - Math.min(t.start, total)))) }}
              >
                {waveforms && t.waveform_url && <img src={mediaUrl(t.waveform_url) ?? undefined} alt="" className="h-full w-full object-fill opacity-80" />}
                <span className="absolute left-1 top-0.5 max-w-full truncate rounded bg-black/60 px-1 text-[10px] text-white">{t.name}</span>
              </button>
            ))}
            {soundtrack.length === 0 && <span className="flex h-full items-center px-2 text-[11px] opacity-50">Music or sound under the clips: add an audio file.</span>}
          </div>

          <button type="button" className="flex h-9 w-9 items-center justify-center p-0" disabled={uploading} onClick={() => fileInput.current?.click()} title="Add music or sound (starts at the selected clip)">
            <Plus size={15} />
          </button>

          <span className="flex items-center gap-1.5 text-xs text-text-muted">
            <StickyNote size={14} /> Text / Notes
          </span>
          <div className="relative h-8">
            {clips.map((c, i) => (
              <input
                key={`${c.id}-${c.note}`}
                defaultValue={c.note}
                placeholder="note…"
                title={c.note || "A short label for this clip (not sent to the model)"}
                onBlur={(e) => {
                  if (e.target.value.trim() !== (c.note ?? "")) onNote(c.id, e.target.value);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") (e.target as HTMLInputElement).blur();
                }}
                className="absolute top-0 h-full truncate px-1.5 py-0 text-[11px]"
                style={{ left: pct(starts[i]), width: `calc(${pct(lengths[i])} - 3px)` }}
              />
            ))}
          </div>
          <span />
        </div>
        {editing && (() => {
          const t = soundtrack.find((x) => x.id === editing);
          if (!t) return null;
          return (
            <div className="mt-2 flex flex-wrap items-center gap-3 rounded-lg border border-border p-2 text-xs">
              <span className="font-medium">{t.name}</span>
              {t.url && <audio src={mediaUrl(t.url) ?? undefined} controls className="h-8" />}
              <label className="flex items-center gap-1">
                Starts at
                <input
                  type="number"
                  step={0.1}
                  min={0}
                  style={{ width: "5rem" }}
                  defaultValue={t.start}
                  key={`s-${t.id}-${t.start}`}
                  onBlur={(e) => api.updateSoundtrack(videoId, t.id, { start: Number(e.target.value) }).then(refresh)}
                />
                s
              </label>
              <label className="flex items-center gap-1">
                Volume
                <input
                  type="range"
                  min={0}
                  max={2}
                  step={0.05}
                  defaultValue={t.volume}
                  key={`v-${t.id}-${t.volume}`}
                  style={{ width: "8rem" }}
                  onMouseUp={(e) => api.updateSoundtrack(videoId, t.id, { volume: Number((e.target as HTMLInputElement).value) }).then(refresh)}
                />
                {Math.round(t.volume * 100)}%
              </label>
              <button
                type="button"
                className="flex items-center gap-0.5 border-0 bg-transparent p-0 text-xs text-danger"
                onClick={() => api.deleteSoundtrack(videoId, t.id).then(() => { setEditing(""); refresh(); })}
              >
                <X size={12} /> take off the timeline
              </button>
            </div>
          );
        })()}
        <div className="mt-2 flex flex-wrap items-center gap-3 text-xs">
          <input
            ref={fileInput}
            type="file"
            accept="audio/*,video/*"
            className="hidden"
            onChange={async (e) => {
              const f = e.target.files?.[0];
              if (!f) return;
              setUploading(true);
              try {
                await api.uploadSoundtrack(videoId, f, Math.round(starts[index] * 10) / 10);
                refresh();
                toast.success(`${f.name} added at ${mmss(starts[index])} (the selected clip's start)`);
              } catch (err) {
                toast.error((err as Error).message);
              } finally {
                setUploading(false);
                e.target.value = "";
              }
            }}
          />
          <span className="opacity-60">
            {uploading ? "Adding the audio file… " : ""}Audio added with + starts at the selected clip and is mixed under the clips' own sound when they are joined (Re-join clips).
          </span>
        </div>
      </div>
      )}
    </div>
  );
}
