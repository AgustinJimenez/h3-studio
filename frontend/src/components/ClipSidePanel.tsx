import { useState } from "react";
import { Link } from "@tanstack/react-router";
import { Dices } from "lucide-react";
import { FPS, GRID_FRAMES, renderedFrames } from "../lib/frames";
import { RESOLUTIONS, MODEL_OPTIONS, ClipAdvancedFields, advancedSummary } from "./ClipQualityField";
import ClipOpeningField from "./ClipOpeningField";
import ClipPresetField from "./ClipPresetField";
import ClipLoraField from "./ClipLoraField";
import ControlVideoField from "./ControlVideoField";
import StartFramePicker from "./StartFramePicker";
import { useStudioFocus } from "../lib/studioFocus";
import type { Character, Clip } from "../schemas";

type Tab = "generation" | "image" | "lora";

function aspectOf(size: string): "16:9" | "9:16" | "" {
  const m = /^(\d+)x(\d+)$/.exec(size);
  if (!m) return "";
  return Number(m[1]) >= Number(m[2]) ? "16:9" : "9:16";
}

function Section({ id, title, summary, defaultOpen, children }: { id?: string; title: string; summary?: string; defaultOpen?: boolean; children: React.ReactNode }) {
  return (
    <details id={id} open={defaultOpen} className="border-t border-border pt-2.5 text-sm">
      <summary className="cursor-pointer select-none font-medium text-text-h">
        {title}
        {summary && <span className="ml-2 text-xs font-normal text-text-muted">{summary}</span>}
      </summary>
      <div className="mt-2.5 flex flex-col gap-2.5">{children}</div>
    </details>
  );
}

// The editor's right column, as in the design: Generation (model, parameters, how the clip opens, control video, advanced
// options, presets), Image Tools (stills and the first frame) and LoRA. Only real H3 controls: no CFG, motion strength or
// FPS choice (H3 renders 24 fps).
export default function ClipSidePanel({
  videoId,
  clip,
  clips,
  characters,
  isFirst,
  canBridge,
  templateResolution,
  templateModel,
  onUpdate,
}: {
  videoId: string;
  clip: Clip;
  clips: Clip[];
  characters: Character[];
  isFirst: boolean;
  canBridge: boolean;
  templateResolution: string;
  templateModel: string;
  onUpdate: (body: Partial<Clip>) => void;
}) {
  const [tab, setTab] = useState<Tab>("generation");
  useStudioFocus("presets", () => {
    setTab("generation");
    setTimeout(() => document.getElementById("studio-presets")?.scrollIntoView({ behavior: "smooth", block: "center" }), 60);
  });
  const size = clip.resolution_override || "";
  const effectiveSize = size || templateResolution;
  const [aspect, setAspect] = useState<"16:9" | "9:16" | "">(aspectOf(effectiveSize) || "16:9");
  const sizes = RESOLUTIONS.filter((r) => r === "" || !aspect || aspectOf(r) === aspect);
  const frames = clip.video_length;
  const gridIndex = Math.max(0, GRID_FRAMES.findIndex((n) => n >= renderedFrames(frames)));
  const model = MODEL_OPTIONS.find((m) => m.value === (clip.model_preset ?? "")) ?? MODEL_OPTIONS[0];
  const advanced = advancedSummary(clip);
  const info = clip.control_video_info;
  const controlName = clip.control_video_path ? clip.control_video_path.split(/[\\/]/).pop() : "";
  const opening = clip.continue_from_previous ? "continues a clip" : clip.start_frame_path ? "opens on a first frame" : "independent";

  return (
    <div className="panel flex flex-col gap-3 p-3">
      <div className="grid grid-cols-3 gap-1 rounded-lg bg-bg p-1 text-sm">
        {(
          [
            ["generation", "Generation"],
            ["image", "Image Tools"],
            ["lora", `LoRA${clip.loras?.length ? ` (${clip.loras.length})` : ""}`],
          ] as [Tab, string][]
        ).map(([value, label]) => (
          <button
            key={value}
            type="button"
            onClick={() => setTab(value)}
            className={`border-0 py-1.5 text-xs ${tab === value ? "bg-accent text-accent-text" : "bg-transparent text-text-muted"}`}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "generation" && (
        <>
          <div className="flex flex-col gap-1.5">
            <span className="text-sm font-medium text-text-h">Model</span>
            <div className="flex items-center gap-2.5 rounded-lg border border-border bg-bg p-2">
              <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-accent to-fuchsia-500 text-xs font-bold text-white">H3</span>
              <div className="flex min-w-0 flex-1 flex-col">
                <select className="border-0 bg-transparent p-0 text-sm font-medium text-text-h" value={clip.model_preset ?? ""} onChange={(e) => onUpdate({ model_preset: e.target.value })}>
                  {MODEL_OPTIONS.map((m) => (
                    <option key={m.value} value={m.value}>
                      MiniMax H3 · {m.value ? m.label : `template (${(templateModel || "default").replace("minimax_h3_ref2va_", "").replace(/_/g, " ")})`}
                    </option>
                  ))}
                </select>
                <span className="text-[11px] text-text-muted">Reference (Ref2VA) · Text + Image + Video + Audio</span>
              </div>
            </div>
            {model.value === "" && <span className="text-[11px] opacity-60">Uses the video's template model.</span>}
          </div>

          <div className="flex flex-col gap-2.5 border-t border-border pt-2.5 text-sm">
            <span className="font-medium text-text-h">Parameters</span>
            <label className="flex flex-col gap-1">
              <span className="flex justify-between text-xs">
                <span>Duration</span>
                <span className="text-text-muted">
                  {(renderedFrames(frames) / FPS).toFixed(1)} s · {renderedFrames(frames)}f
                </span>
              </span>
              <input
                type="range"
                min={0}
                max={GRID_FRAMES.length - 1}
                step={1}
                value={gridIndex}
                onChange={(e) => onUpdate({ video_length: GRID_FRAMES[Number(e.target.value)] })}
                className="accent-accent"
                title="Lengths H3 renders exactly, 5.2-15 s"
              />
            </label>
            <div className="grid grid-cols-[5.5rem_minmax(0,1fr)] items-center gap-x-2 gap-y-2 text-xs">
              <span>Aspect ratio</span>
              <select value={aspect} onChange={(e) => setAspect(e.target.value as "16:9" | "9:16" | "")}>
                <option value="16:9">16:9 (landscape)</option>
                <option value="9:16">9:16 (portrait)</option>
                <option value="">all sizes</option>
              </select>
              <span>Resolution</span>
              <select value={size} onChange={(e) => onUpdate({ resolution_override: e.target.value })}>
                {(sizes.includes(size) ? sizes : [...sizes, size]).map((r) => (
                  <option key={r} value={r}>
                    {r ? r : `template (${templateResolution})`}
                  </option>
                ))}
              </select>
              <span>FPS</span>
              <span className="text-text-muted" title="H3 always renders 24 frames per second">
                24 (H3)
              </span>
              <span>Seed</span>
              <span className="flex items-center gap-1">
                <input
                  type="number"
                  className="min-w-0 flex-1"
                  value={clip.seed}
                  onChange={(e) => onUpdate({ seed: Number(e.target.value) })}
                  title="-1 = a new random seed at every generation"
                />
                <button
                  type="button"
                  className="flex items-center px-2 py-1"
                  title="A new random seed (kept, so the take can be redone)"
                  onClick={() => onUpdate({ seed: Math.floor(Math.random() * 2 ** 31) })}
                >
                  <Dices size={15} />
                </button>
              </span>
            </div>
          </div>

          <Section title="Continue / Extend settings" summary={opening} defaultOpen>
            <ClipOpeningField videoId={videoId} clip={clip} clips={clips} characters={characters} isFirst={isFirst} onChange={onUpdate} showPicker={false} />
          </Section>
          <Section
            title="Control video"
            summary={clip.control_video_path ? `${controlName}${info ? ` · ${info.frames} frames` : ""}${clip.control_video_enabled === false ? " (off)" : ""}` : "none"}
          >
            <ControlVideoField
              clip={clip}
              onChange={(path) => onUpdate({ control_video_path: path })}
              onEnabledChange={(enabled) => onUpdate({ control_video_enabled: enabled })}
            />
          </Section>
          <Section title="Advanced Parameters" summary={advanced || "defaults"}>
            <ClipAdvancedFields clip={clip} canBridge={canBridge} onChange={onUpdate} />
          </Section>
          <Section id="studio-presets" title="Presets" defaultOpen>
            <ClipPresetField videoId={videoId} clip={clip} clips={clips} onChange={onUpdate} />
          </Section>
        </>
      )}

      {tab === "image" && (
        <div className="flex flex-col gap-2 text-sm">
          <span className="text-xs opacity-75">
            One-frame H3 renders of this clip (about a minute each). Pick one as the clip's first frame, or use them to check the
            prompt and references before rendering the clip.
          </span>
          <StartFramePicker videoId={videoId} clip={clip} characters={characters} onChange={(path) => onUpdate({ start_frame_path: path, ...(path ? { continue_from_previous: false } : {}) })} />
        </div>
      )}

      {tab === "lora" && (
        <div className="flex flex-col gap-2">
          <ClipLoraField clip={clip} onChange={onUpdate} />
          <Link to="/loras" className="text-xs">
            All H3 LoRA files →
          </Link>
        </div>
      )}
    </div>
  );
}
