import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";

function when(t: number) {
  return new Date(t * 1000).toLocaleDateString();
}

// Every H3 LoRA file on disk: WanGP's (what clips can use, from Settings → LoRAs) and ComfyUI's (what the swap and still
// graphs use), with which clips use each WanGP one. To add a LoRA, put the .safetensors file in the folder shown.
export default function Loras() {
  const { data, isLoading } = useQuery({ queryKey: ["loraLibrary"], queryFn: api.loraLibrary });
  return (
    <div className="mx-auto max-w-5xl px-4 py-5">
      <h1 className="mt-0 text-2xl">LoRAs</h1>
      {isLoading && <div className="opacity-70">Loading…</div>}
      {data && (
        <div className="flex flex-col gap-6">
          <section>
            <h2 className="mb-1 text-base">For clips (WanGP)</h2>
            <p className="mt-0 text-xs opacity-70">
              Add one to a clip in its Settings → LoRAs. Folder: <code>{data.wangp_dir}</code>
            </p>
            <Table rows={data.wangp.map((f) => ({ ...f, extra: f.used_in.length ? f.used_in.join(", ") : "not used" }))} extraLabel="Used in" />
          </section>
          <section>
            <h2 className="mb-1 text-base">In ComfyUI (swap and stills)</h2>
            <p className="mt-0 text-xs opacity-70">
              Folder: <code>{data.comfy_dir}</code>
            </p>
            <Table rows={data.comfy.map((f) => ({ ...f, extra: "" }))} />
          </section>
        </div>
      )}
    </div>
  );
}

function Table({ rows, extraLabel }: { rows: { name: string; size_mb: number; modified: number; extra: string }[]; extraLabel?: string }) {
  if (rows.length === 0) return <div className="text-sm opacity-60">None.</div>;
  return (
    <table className="w-full border-collapse text-sm">
      <thead>
        <tr className="text-left text-xs text-text-muted">
          <th className="border-b border-border py-1.5 pr-3">File</th>
          <th className="border-b border-border py-1.5 pr-3">Size</th>
          <th className="border-b border-border py-1.5 pr-3">Added</th>
          {extraLabel && <th className="border-b border-border py-1.5">{extraLabel}</th>}
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.name}>
            <td className="border-b border-border py-1.5 pr-3 font-mono text-xs">{r.name}</td>
            <td className="border-b border-border py-1.5 pr-3 text-xs">{r.size_mb >= 1000 ? `${(r.size_mb / 1000).toFixed(1)} GB` : `${r.size_mb} MB`}</td>
            <td className="border-b border-border py-1.5 pr-3 text-xs">{when(r.modified)}</td>
            {extraLabel && <td className="border-b border-border py-1.5 text-xs opacity-80">{r.extra}</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
