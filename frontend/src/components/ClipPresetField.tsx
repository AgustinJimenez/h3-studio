import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "../lib/api";
import type { Clip } from "../schemas";

const MODEL_LABELS: Record<string, string> = {
  "": "template model",
  pdd8: "PDD 8-step",
  pruned20: "Pruned 20-step",
  veda20: "Veda 20-step",
  pdd8veda: "PDD + Veda",
  hyperflow: "HyperFlow 14B (ComfyUI)",
  pika: "Pika H3 Flex (ComfyUI)",
};

// A named size + model ("Final 1280x704 · PDD 8-step") for this clip or every clip of the video; the current size and
// model can be saved as a new one. A preset only sets the clip's own Size and Model, nothing else.
export default function ClipPresetField({
  videoId,
  clip,
  clips,
  onChange,
}: {
  videoId: string;
  clip: Clip;
  clips: Clip[];
  onChange: (body: Partial<Clip>) => void;
}) {
  const qc = useQueryClient();
  const { data: presets = [] } = useQuery({ queryKey: ["presets"], queryFn: api.listPresets });
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState("");
  const current = presets.find((p) => p.resolution === (clip.resolution_override ?? "") && p.model_preset === (clip.model_preset ?? ""));
  const [chosen, setChosen] = useState("");
  const selected = presets.find((p) => p.id === (chosen || current?.id));

  async function applyToAll() {
    if (!selected) return;
    try {
      for (const c of clips) await api.updateClip(videoId, c.id, { resolution_override: selected.resolution, model_preset: selected.model_preset });
      qc.invalidateQueries({ queryKey: ["video", videoId] });
      toast.success(`"${selected.name}" on all ${clips.length} clips`);
    } catch (err) {
      toast.error((err as Error).message);
    }
  }

  async function save() {
    try {
      await api.createPreset({ name, resolution: clip.resolution_override ?? "", model_preset: clip.model_preset ?? "" });
      qc.invalidateQueries({ queryKey: ["presets"] });
      setSaving(false);
      setName("");
      toast.success(`Preset "${name}" saved`);
    } catch (err) {
      toast.error((err as Error).message);
    }
  }

  async function remove() {
    if (!selected || selected.builtin) return;
    await api.deletePreset(selected.id);
    setChosen("");
    qc.invalidateQueries({ queryKey: ["presets"] });
  }

  return (
    <div className="flex flex-col gap-1.5 text-sm">
      <label className="flex items-center gap-2">
        Preset
        <select
          className="min-w-0 flex-1"
          value={selected?.id ?? ""}
          onChange={(e) => {
            setChosen(e.target.value);
            const p = presets.find((x) => x.id === e.target.value);
            if (p) onChange({ resolution_override: p.resolution, model_preset: p.model_preset });
          }}
        >
          {!current && (
            <option value="">{!clip.resolution_override && !clip.model_preset ? "Video template (no preset)" : "Custom size / model"}</option>
          )}
          {presets.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
              {p.builtin ? "" : " (saved)"}
            </option>
          ))}
        </select>
      </label>
      <div className="flex flex-wrap items-center gap-1.5 text-xs">
        <button type="button" className="py-0.5 text-xs" disabled={!selected} onClick={applyToAll} title="Set this size and model on every clip of the video">
          Apply to all clips
        </button>
        {!saving ? (
          <button type="button" className="py-0.5 text-xs" onClick={() => setSaving(true)} title={`Save ${clip.resolution_override || "template size"} · ${MODEL_LABELS[clip.model_preset ?? ""] ?? clip.model_preset} as a preset`}>
            Save current as preset
          </button>
        ) : (
          <span className="flex items-center gap-1">
            <input className="text-xs" style={{ width: "10rem" }} placeholder="name" value={name} onChange={(e) => setName(e.target.value)} />
            <button type="button" className="py-0.5 text-xs" disabled={!name.trim()} onClick={save}>
              Save
            </button>
            <button type="button" className="py-0.5 text-xs" onClick={() => setSaving(false)}>
              Cancel
            </button>
          </span>
        )}
        {selected && !selected.builtin && (
          <button type="button" className="border-0 bg-transparent p-0 text-xs text-danger" onClick={remove}>
            Delete preset
          </button>
        )}
      </div>
    </div>
  );
}
