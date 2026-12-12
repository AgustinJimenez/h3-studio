import type { Clip } from "../schemas";

// Portrait and landscape sizes; a size set on the clip that is not listed is still shown as its own option.
export const RESOLUTIONS = ["", "320x576", "576x1024", "720x1280", "832x1472", "1088x1920", "512x288", "1024x576", "1280x704", "1920x1088"];
// Per-clip model choices (backend prompt.MODEL_PRESETS); "" = the video template's model.
export const MODEL_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "Template model" },
  { value: "pdd8", label: "PDD 8-step (fast)" },
  { value: "pruned20", label: "Pruned 20-step" },
  { value: "veda20", label: "Pruned Veda sparse 20-step" },
  { value: "pdd8veda", label: "PDD 8-step + Veda (experimental)" },
  { value: "hyperflow", label: "HyperFlow Flash 14B (ComfyUI, 6-step)" },
  { value: "pika", label: "Pika H3 Flex (ComfyUI, 6-step)" },
];

// Size and model for this clip only; empty / "template" keeps what the video's template says.
export default function ClipQualityField({
  clip,
  onChange,
}: {
  clip: Clip;
  onChange: (body: Partial<Clip>) => void;
}) {
  const current = clip.resolution_override ?? "";
  const sizes = RESOLUTIONS.includes(current) ? RESOLUTIONS : [...RESOLUTIONS, current];
  return (
    <div className="flex flex-wrap items-center gap-3 text-sm">
      <label className="flex items-center gap-2" title="Output size for this clip only (empty = the video template's size)">
        Size
        <select value={current} onChange={(e) => onChange({ resolution_override: e.target.value })}>
          {sizes.map((r) => (
            <option key={r} value={r}>
              {r || "Template size"}
            </option>
          ))}
        </select>
      </label>
      <label className="flex items-center gap-2" title="Model for this clip only (empty = the video template's model)">
        Model
        <select value={clip.model_preset ?? ""} onChange={(e) => onChange({ model_preset: e.target.value })}>
          <option value="">Template model</option>
          <option value="pdd8">PDD 8-step (fast)</option>
          <option value="pruned20">Pruned 20-step</option>
          <option value="veda20">Pruned Veda sparse 20-step</option>
          <option value="pdd8veda">PDD 8-step + Veda (experimental)</option>
          <option value="hyperflow">HyperFlow Flash 14B (ComfyUI, 6-step)</option>
          <option value="pika">Pika H3 Flex (ComfyUI, 6-step)</option>
        </select>
      </label>
    </div>
  );
}

// Which earlier clip this one continues, and how many of its last frames H3 takes as context (ClipOpeningField's "Continues").
export function ContinueFields({
  clip,
  clips,
  onChange,
}: {
  clip: Clip;
  clips: Clip[];
  onChange: (body: Partial<Clip>) => void;
}) {
  return (
    <span className="flex flex-wrap items-center gap-2 text-sm">
      Continues
      <select
        style={{ width: "auto" }}
        value={clip.continue_from_clip_id ?? ""}
        title="Continue the clip just before, or an earlier one (for example the same character after a cut-away); an earlier clip always uses context frames"
        onChange={(e) =>
          onChange({
            continue_from_clip_id: e.target.value || null,
            ...(e.target.value && !clip.continuation_keep_frames ? { continuation_keep_frames: 5 } : {}),
          })
        }
      >
        <option value="">the previous clip</option>
        {clips
          .filter((c) => c.order < clip.order - 1)
          .map((c) => (
            <option key={c.id} value={c.id}>
              clip {c.order + 1}
            </option>
          ))}
      </select>
      with
      <select
        className="w-32"
        value={clip.continuation_keep_frames ?? 5}
        title="How many of the previous clip's last frames H3 takes as context (it needs 17n+5)"
        onChange={(e) => onChange({ continuation_keep_frames: Number(e.target.value) })}
      >
        {[5, 22, 39, 56].map((n) => (
          <option key={n} value={n}>
            {n} ({(n / 24).toFixed(1)} s)
          </option>
        ))}
      </select>
      frames of context
    </span>
  );
}

// The rarely used per-clip options: bridging, two-phase, video references and the start trim (continuation moved to ClipOpeningField).
export function ClipAdvancedFields({
  clip,
  canBridge,
  onChange,
}: {
  clip: Clip;
  canBridge: boolean;
  onChange: (body: Partial<Clip>) => void;
}) {
  return (
    <div className="flex flex-col gap-2 text-sm">
      <label
        className="flex items-center gap-2"
        title={
          canBridge
            ? "Steer this regeneration to land back on the next clip's existing first frame, so the rest of the chain does not need to be redone"
            : "The next clip must exist and already be done to bridge into it"
        }
      >
        <input type="checkbox" checked={!!clip.bridge_to_next} disabled={!canBridge} onChange={(e) => onChange({ bridge_to_next: e.target.checked })} />
        Bridge to the next clip
      </label>
      <div className="flex flex-wrap items-center gap-4">
        <label
          className="flex items-center gap-2"
          title="H3's latent upscaler: a draft at half the Size, its latent upscaled 2x, then refined at the full Size. Not available with the PDD model."
        >
          <input
            type="checkbox"
            checked={!!clip.two_phase && !clip.model_preset}
            disabled={!!clip.model_preset}
            onChange={(e) => onChange({ two_phase: e.target.checked })}
          />
          Two-phase (latent upscale)
        </label>
        <label
          className="flex items-center gap-2"
          title="Off: this clip is generated without the characters' video references (for example a dance movement reference), keeping their pictures."
        >
          <input
            type="checkbox"
            checked={clip.video_references_enabled !== false}
            onChange={(e) => onChange({ video_references_enabled: e.target.checked })}
          />
          Use video references
        </label>
        <label
          className="flex items-center gap-2"
          title="Off: this clip is generated without the characters' voices (a voice with no line to say makes the model invent speech), keeping their pictures."
        >
          <input
            type="checkbox"
            checked={clip.audio_references_enabled !== false}
            onChange={(e) => onChange({ audio_references_enabled: e.target.checked })}
          />
          Use voice references
        </label>
        <label
          className="flex items-center gap-2"
          title="Cuts this many frames off the start of the clip when the video is joined and in its own preview; the generated file is kept whole. 24 frames = 1 s."
        >
          Trim start
          <input
            type="number"
            min={0}
            className="w-20"
            defaultValue={clip.trim_start_frames ?? 0}
            key={clip.trim_start_frames ?? 0}
            onBlur={(e) => {
              const n = Math.max(0, Math.round(Number(e.target.value) || 0));
              if (n !== (clip.trim_start_frames ?? 0)) onChange({ trim_start_frames: n });
            }}
          />
          frames
        </label>
      </div>
    </div>
  );
}

// What the Advanced fold shows in its header when something in it is not at its default.
export function advancedSummary(clip: Clip): string {
  return [
    clip.bridge_to_next && "bridges",
    clip.two_phase && !clip.model_preset && "two-phase",
    clip.video_references_enabled === false && "no video refs",
    clip.audio_references_enabled === false && "no voices",
    (clip.trim_start_frames ?? 0) > 0 && `trim ${clip.trim_start_frames}`,
  ]
    .filter(Boolean)
    .join(" · ");
}
