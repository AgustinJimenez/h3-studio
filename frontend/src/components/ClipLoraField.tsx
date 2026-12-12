import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { api } from "../lib/api";
import type { Clip } from "../schemas";

// This clip's own LoRAs, loaded on top of the model's (a style, a character...). The list comes from WanGP's LoRA folder
// for the clip's model; nothing is loaded until the clip is generated.
export default function ClipLoraField({ clip, onChange }: { clip: Clip; onChange: (body: Partial<Clip>) => void }) {
  const { data } = useQuery({
    queryKey: ["clipLoras", clip.id, clip.model_preset ?? ""],
    queryFn: () => api.clipLoras(clip.id),
    staleTime: 60_000,
  });
  const loras = clip.loras ?? [];
  const available = (data?.loras ?? []).filter((name) => !loras.some((l) => l.name === name));
  const set = (next: typeof loras) => onChange({ loras: next });

  return (
    <details className="text-sm" open={loras.length > 0}>
      <summary className="cursor-pointer">
        LoRAs — {loras.length ? loras.map((l) => `${l.name.replace(/\.safetensors$/, "")} ×${l.multiplier}`).join(", ") : "none"}
      </summary>
      <div className="mt-2 flex flex-col gap-1.5">
        {loras.map((l, i) => (
          <div key={l.name} className="flex items-center gap-1.5 text-xs">
            <span className="min-w-0 flex-1 truncate" title={l.name}>
              {l.name}
            </span>
            <input
              type="number"
              step={0.05}
              min={0}
              max={2}
              className="text-xs"
              style={{ width: "4.5rem" }}
              defaultValue={l.multiplier}
              key={`${l.name}-${l.multiplier}`}
              title="Strength"
              onBlur={(e) => {
                const m = Number(e.target.value);
                if (m !== l.multiplier) set(loras.map((x, j) => (j === i ? { ...x, multiplier: m } : x)));
              }}
            />
            <button type="button" className="border-0 bg-transparent p-0 text-danger" title="Remove" onClick={() => set(loras.filter((_, j) => j !== i))}>
              <X size={13} />
            </button>
          </div>
        ))}
        <select
          className="text-xs"
          value=""
          disabled={!data || available.length === 0}
          onChange={(e) => {
            if (e.target.value) set([...loras, { name: e.target.value, multiplier: 1 }]);
          }}
        >
          <option value="">
            {!data ? "Loading LoRAs…" : available.length ? `Add a LoRA (${data.model_type})` : `No other LoRAs for ${data.model_type}`}
          </option>
          {available.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
        <span className="text-[11px] opacity-60">Files from WanGP's H3 LoRA folder (see the LoRAs page). The PDD model already includes its own LoRA.</span>
      </div>
    </details>
  );
}
