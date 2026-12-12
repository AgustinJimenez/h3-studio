import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, mediaUrl, referencePreviewUrl } from "../lib/api";
import { useCharacterImageProviders, useVideo, useVideos } from "../lib/queries";
import StatusBadge from "../components/StatusBadge";
import type { Character, Video } from "../schemas";

// Must match backend prompt.CHARACTER_IMAGE_ASPECTS (Qwen) and prompt.H3_STILL_ASPECTS (h3still).
const ASPECTS = [
  { value: "wide", label: "Wide 16:9", qwen: "1344x768", h3: "2048x1152" },
  { value: "square", label: "Square", qwen: "1024x1024", h3: "1536x1536" },
  { value: "portrait", label: "Portrait", qwen: "896x1152", h3: "1344x1728" },
  { value: "landscape", label: "Landscape", qwen: "1152x896", h3: "1728x1344" },
];
const ACTIVE = new Set(["queued", "running"]);
const OUTFIT_NOTE = "wardrobe and outfit";
const LAST_VIDEO_KEY = "imageStudio.video";

// One image the studio can show: a character/place's generated image, or a clip's H3 still.
type PoolImage = {
  key: string;
  path: string | null;
  url: string | null;
  status: string;
  seed: number;
  prompt: string;
  error: string | null;
  ownerLabel: string;
  character?: Character; // set for generated images (they can be deleted / promoted in place)
  imageId?: string;
};

function fileName(path: string) {
  return path.split(/[\\/]/).pop() || path;
}

function readLastVideo(): string | undefined {
  try {
    return localStorage.getItem(LAST_VIDEO_KEY) ?? undefined;
  } catch {
    return undefined;
  }
}

// Image Studio: every still of a project in one place. Generate with H3 itself (one-frame H3 still, the clips' own
// model) or Qwen-Image 2.1, from text or from picked reference images, then send any result to where it is used: a
// character's identity or outfit reference, a place, or a clip's first frame. Images are stored on the "Save to"
// character or place (the backend's generated-images endpoints), so they also show on that character's page.
export default function ImageStudio() {
  const search = useSearch({ from: "/image-studio" });
  const navigate = useNavigate();
  const { data: videos = [] } = useVideos();
  const videoId = search.video ?? readLastVideo() ?? videos[0]?.id ?? "";
  const { data: video } = useVideo(videoId);

  useEffect(() => {
    if (!videoId) return;
    try {
      localStorage.setItem(LAST_VIDEO_KEY, videoId);
    } catch {
      // per-viewer convenience only
    }
  }, [videoId]);

  return (
    <div className="mx-auto max-w-[1500px] px-4 py-5">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <h1 className="m-0 text-2xl">Image Studio</h1>
        <select
          style={{ width: "auto" }}
          value={videoId}
          onChange={(e) => navigate({ to: "/image-studio", search: { video: e.target.value } })}
        >
          {videos.map((v) => (
            <option key={v.id} value={v.id}>
              {v.title}
            </option>
          ))}
        </select>
        {video && (
          <Link to="/videos/$id" params={{ id: video.id }} className="text-sm">
            Open the video →
          </Link>
        )}
      </div>
      {video ? <Studio video={video} /> : <div className="opacity-70">{videos.length ? "Loading…" : "No videos yet."}</div>}
    </div>
  );
}

function Studio({ video }: { video: Video }) {
  const qc = useQueryClient();
  const { data: providers = [] } = useCharacterImageProviders();
  const characters = useMemo(
    () => [...video.characters].sort((a, b) => (a.kind === b.kind ? a.order - b.order : a.kind === "person" ? -1 : 1)),
    [video.characters]
  );
  const clips = useMemo(() => [...video.clips].sort((a, b) => a.order - b.order), [video.clips]);

  const [provider, setProvider] = useState<string>("h3still");
  const [ownerId, setOwnerId] = useState<string>("");
  const [sources, setSources] = useState<string[]>([]);
  const [promptText, setPromptText] = useState("");
  const [aspect, setAspect] = useState("wide");
  const [count, setCount] = useState(2);
  const [seed, setSeed] = useState(-1);
  const [busy, setBusy] = useState(false);

  // A new project: start from its first place (stills are mostly sets and frames), else its first character.
  useEffect(() => {
    setSources([]);
    setOwnerId(characters.find((c) => c.kind === "environment")?.id ?? characters[0]?.id ?? "");
  }, [video.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const owner = characters.find((c) => c.id === ownerId);
  const isH3 = provider === "h3still";
  const providerInfo = providers.find((p) => p.id === provider);

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["video", video.id] });
    qc.invalidateQueries({ queryKey: ["character", video.id] });
  };

  // Where each image path is used, for the badges on the cards.
  const usage = useMemo(() => {
    const map = new Map<string, string[]>();
    const add = (path: string | null | undefined, label: string) => {
      if (!path) return;
      map.set(path, [...(map.get(path) ?? []), label]);
    };
    for (const c of characters)
      for (const r of c.references)
        if (r.type === "image") add(r.path, c.kind === "environment" ? `place: ${c.name}` : `${c.name} · ${r.note ? "outfit" : "identity"}`);
    for (const clip of clips) add(clip.start_frame_path, `first frame · clip ${clip.order + 1}`);
    return map;
  }, [characters, clips]);

  const pool: PoolImage[] = useMemo(() => {
    const out: PoolImage[] = [];
    for (const c of characters)
      for (const i of [...c.generated_images].reverse())
        out.push({
          key: `img-${i.id}`,
          path: i.output_path ?? null,
          url: i.output_url ?? null,
          status: i.status,
          seed: i.seed,
          prompt: i.prompt,
          error: i.error ?? null,
          ownerLabel: c.name || "(unnamed)",
          character: c,
          imageId: i.id,
        });
    for (const clip of clips)
      for (const s of [...clip.stills].reverse())
        out.push({
          key: `still-${s.id}`,
          path: s.output_path ?? null,
          url: s.output_url ?? null,
          status: s.status,
          seed: s.seed,
          prompt: "",
          error: s.error ?? null,
          ownerLabel: `clip ${clip.order + 1} still`,
        });
    return out;
  }, [characters, clips]);

  const [filter, setFilter] = useState("all");
  const shown = pool.filter((p) => filter === "all" || (filter === "stills" ? !p.character : p.character?.id === filter));

  function toggleSource(path: string) {
    setSources((prev) => (prev.includes(path) ? prev.filter((p) => p !== path) : [...prev, path].slice(0, 10)));
  }

  async function generate() {
    if (!owner) return;
    setBusy(true);
    try {
      // The backend reads the provider from the owner's image settings: switch it there first.
      if (owner.image_gen.provider !== provider) {
        await api.updateCharacter(video.id, owner.id, { image_gen: { ...owner.image_gen, provider } });
      }
      await api.generateCharacterImages(video.id, owner.id, { prompt: promptText, source_paths: sources, seed: Number(seed), count, aspect });
      toast.success(`${count} image${count > 1 ? "s" : ""} queued (saved to ${owner.name})`);
      refresh();
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function sendTo(img: PoolImage, target: string) {
    if (!img.path) return;
    const [kind, id] = target.split(":");
    try {
      if (kind === "first") {
        await api.updateClip(video.id, id, { start_frame_path: img.path });
        toast.success(`First frame of clip ${(clips.find((c) => c.id === id)?.order ?? 0) + 1}`);
      } else if (kind === "newplace") {
        const n = characters.filter((c) => c.kind === "environment").length + 1;
        const place = await api.createCharacter(video.id, { kind: "environment", name: `Place ${n}` });
        await api.addReference(video.id, place.id, { type: "image", path: img.path, note: "" });
        toast.success(`New place "Place ${n}" (rename it on its page)`);
      } else {
        const note = kind === "outfit" ? OUTFIT_NOTE : "";
        const target = characters.find((c) => c.id === id);
        if (img.character?.id === id && img.imageId) {
          // Its own image: the backend switches the role instead of adding a duplicate.
          await api.useCharacterImageAsReference(video.id, id, img.imageId, note);
        } else if (target?.references.some((r) => r.path === img.path)) {
          toast.info(`Already a reference of ${target.name}`);
          return;
        } else {
          await api.addReference(video.id, id, { type: "image", path: img.path, note });
        }
        toast.success(`${kind === "outfit" ? "Outfit" : kind === "place" ? "Place" : "Identity"} reference of ${target?.name}`);
      }
      refresh();
    } catch (err) {
      toast.error((err as Error).message);
    }
  }

  async function remove(img: PoolImage) {
    if (!img.character || !img.imageId) return;
    try {
      await api.deleteCharacterImage(video.id, img.character.id, img.imageId);
      refresh();
    } catch (err) {
      toast.error((err as Error).message);
    }
  }

  const people = characters.filter((c) => c.kind !== "environment");
  const places = characters.filter((c) => c.kind === "environment");
  const tag = (i: number) => (isH3 ? `<Picture ${i + 1}>` : `<image${i + 1}>`);

  return (
    <div className="grid gap-4 lg:grid-cols-[260px_minmax(0,1fr)_260px]">
      {/* Assets: click a reference to use it as a source */}
      <aside className="flex flex-col gap-3">
        <h2 className="m-0 text-base">Assets</h2>
        {characters.length === 0 && <div className="text-sm opacity-70">This video has no characters or places yet.</div>}
        {characters.map((c) => (
          <div key={c.id} className="rounded-lg border border-border bg-bg-alt p-2.5">
            <div className="mb-1.5 flex items-center justify-between gap-2 text-sm">
              <Link to="/videos/$id/characters/$characterId" params={{ id: video.id, characterId: c.id }} className="truncate font-medium">
                {c.name || "(unnamed)"}
              </Link>
              <span className="text-xs text-text-muted">{c.kind === "environment" ? "place" : "person"}</span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {c.references.filter((r) => r.type === "image").length === 0 && <span className="text-xs opacity-60">no image references</span>}
              {c.references
                .filter((r) => r.type === "image")
                .map((r) => {
                  const idx = sources.indexOf(r.path);
                  return (
                    <button
                      key={r.id}
                      type="button"
                      title={`${fileName(r.path)}${r.note ? ` (${r.note})` : ""}\nClick to use as a source`}
                      onClick={() => toggleSource(r.path)}
                      className={`relative rounded border p-0.5 ${idx >= 0 ? "border-accent ring-2 ring-accent" : "border-border"}`}
                    >
                      <img src={referencePreviewUrl(r.path) ?? undefined} alt="" className="h-14 w-14 rounded object-cover" />
                      {idx >= 0 && <span className="absolute left-0.5 top-0.5 rounded bg-accent px-1 text-[10px] text-white">{idx + 1}</span>}
                    </button>
                  );
                })}
            </div>
          </div>
        ))}
      </aside>

      {/* Prompt + results */}
      <main className="flex min-w-0 flex-col gap-4">
        <div className="rounded-lg border border-border bg-bg-alt p-3.5">
          <div className="mb-2 text-sm">
            {sources.length === 0 ? (
              <span className="opacity-70">From text only. Click references (left) or results (below) to add sources.</span>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                <span className="opacity-75">Sources:</span>
                {sources.map((p, i) => (
                  <span key={p} className="flex items-center gap-1 rounded border border-border bg-bg px-1 py-0.5 text-xs" title={p}>
                    <img src={referencePreviewUrl(p) ?? undefined} alt="" className="h-8 w-8 rounded object-cover" />
                    <code>{tag(i)}</code>
                    <button type="button" className="border-0 bg-transparent p-0 text-danger" onClick={() => toggleSource(p)} title="Remove">
                      ×
                    </button>
                  </span>
                ))}
              </div>
            )}
          </div>
          <textarea
            rows={5}
            className="w-full"
            placeholder={
              isH3
                ? sources.length
                  ? "<Picture 1> stands in <Picture 2>, full body, wearing a white suit, photorealistic, cinematic light"
                  : "An empty old kitchen at night, a single bare bulb, peeling green paint, photorealistic, 35mm film"
                : sources.length
                ? "Same man from <image1>, now wearing a white suit and a red tie. Keep his face and build unchanged."
                : "full body, a stocky man with a round face and a goatee, plain grey studio background, photorealistic"
            }
            value={promptText}
            onChange={(e) => setPromptText(e.target.value)}
          />
          <div className="mt-2 flex flex-wrap items-center gap-3">
            <button disabled={busy || !owner || !promptText.trim()} onClick={generate}>
              Generate {count > 1 ? `${count} images` : "image"}
            </button>
            <span className="text-xs text-text-muted">
              {isH3 ? "H3 still: about 30 s each without references, about a minute with them." : "Qwen-Image 2.1."} Saved to {owner?.name ?? "—"}.
            </span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="opacity-75">Show</span>
          <select style={{ width: "auto" }} value={filter} onChange={(e) => setFilter(e.target.value)}>
            <option value="all">All images ({pool.length})</option>
            {characters.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} ({c.generated_images.length})
              </option>
            ))}
            <option value="stills">Clip stills ({pool.filter((p) => !p.character).length})</option>
          </select>
        </div>

        <div className="grid grid-cols-[repeat(auto-fill,minmax(230px,1fr))] gap-3">
          {shown.map((img) => {
            const used = img.path ? usage.get(img.path) ?? [] : [];
            const active = ACTIVE.has(img.status);
            return (
              <div key={img.key} className="flex flex-col gap-1.5 rounded-lg border border-border bg-bg-alt p-2">
                <div className="flex items-center justify-between gap-2 text-xs">
                  <StatusBadge status={img.status === "none" ? "draft" : img.status} label={img.status} />
                  <span className="truncate opacity-75">
                    {img.ownerLabel} · seed {img.seed}
                  </span>
                </div>
                {img.url ? (
                  <a href={mediaUrl(img.url) ?? undefined} target="_blank" rel="noreferrer">
                    <img src={mediaUrl(img.url) ?? undefined} alt="" className="w-full rounded" />
                  </a>
                ) : (
                  <div className="flex aspect-video w-full items-center justify-center rounded bg-bg text-xs opacity-60">
                    {active ? "rendering…" : img.error ? "failed" : "no image"}
                  </div>
                )}
                {img.prompt && (
                  <div className="line-clamp-2 text-xs opacity-80" title={img.prompt}>
                    {img.prompt}
                  </div>
                )}
                {img.error && <div className="line-clamp-3 text-xs text-danger" title={img.error}>{img.error}</div>}
                {used.length > 0 && (
                  <div className="flex flex-wrap gap-1">
                    {used.map((u) => (
                      <span key={u} className="rounded bg-accent/20 px-1.5 py-0.5 text-[10px]">
                        {u}
                      </span>
                    ))}
                  </div>
                )}
                {img.status === "done" && img.path && (
                  <div className="mt-auto flex flex-wrap items-center gap-2 pt-1">
                    <button type="button" className="py-0.5 text-xs" onClick={() => toggleSource(img.path as string)}>
                      {sources.includes(img.path) ? "Remove source" : "Use as source"}
                    </button>
                    <select
                      className="text-xs"
                      style={{ width: "auto" }}
                      value=""
                      onChange={(e) => {
                        if (e.target.value) sendTo(img, e.target.value);
                      }}
                    >
                      <option value="">Send to…</option>
                      {people.length > 0 && (
                        <optgroup label="Character reference">
                          {people.flatMap((c) => [
                            <option key={`i${c.id}`} value={`identity:${c.id}`}>
                              {c.name} · identity
                            </option>,
                            <option key={`o${c.id}`} value={`outfit:${c.id}`}>
                              {c.name} · outfit
                            </option>,
                          ])}
                        </optgroup>
                      )}
                      <optgroup label="Place">
                        {places.map((c) => (
                          <option key={c.id} value={`place:${c.id}`}>
                            {c.name}
                          </option>
                        ))}
                        <option value="newplace:">New place from this image</option>
                      </optgroup>
                      {clips.length > 0 && (
                        <optgroup label="First frame of">
                          {clips.map((c) => (
                            <option key={c.id} value={`first:${c.id}`}>
                              clip {c.order + 1}
                            </option>
                          ))}
                        </optgroup>
                      )}
                    </select>
                    {img.character && !active && (
                      <button type="button" className="ml-auto border-0 bg-transparent p-0 text-xs text-danger" onClick={() => remove(img)}>
                        Delete
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
        {shown.length === 0 && <div className="text-sm opacity-70">No images yet.</div>}
      </main>

      {/* Settings */}
      <aside className="flex flex-col gap-3 text-sm">
        <h2 className="m-0 text-base">Settings</h2>
        <label className="flex flex-col gap-1">
          Model
          <select value={provider} onChange={(e) => setProvider(e.target.value)}>
            {providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
                {p.available ? "" : " (offline)"}
              </option>
            ))}
          </select>
        </label>
        {providerInfo?.note && <div className="text-xs opacity-75">{providerInfo.note}</div>}
        <label className="flex flex-col gap-1" title="The character or place the new images are stored on">
          Save to
          <select value={ownerId} onChange={(e) => setOwnerId(e.target.value)}>
            {characters.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name || "(unnamed)"} ({c.kind === "environment" ? "place" : "person"})
              </option>
            ))}
          </select>
        </label>
        {!isH3 && owner && (
          <div className="text-xs opacity-75">
            Qwen uses {owner.name}'s LoRA{owner.image_gen.lora ? ` (${owner.image_gen.lora})` : " (none set)"}
            {owner.image_gen.trigger ? ` and trigger "${owner.image_gen.trigger}"` : ""}.
          </div>
        )}
        <label className="flex flex-col gap-1">
          Aspect
          <select value={aspect} onChange={(e) => setAspect(e.target.value)}>
            {ASPECTS.map((a) => (
              <option key={a.value} value={a.value}>
                {a.label} ({isH3 ? a.h3 : a.qwen})
              </option>
            ))}
          </select>
        </label>
        <div className="grid grid-cols-2 gap-2">
          <label className="flex flex-col gap-1">
            Images
            <select value={count} onChange={(e) => setCount(Number(e.target.value))}>
              {[1, 2, 3, 4].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1">
            Seed
            <input type="number" value={seed} onChange={(e) => setSeed(Number(e.target.value))} title="-1 = random" />
          </label>
        </div>
        <div className="text-xs opacity-75">
          A still for a clip's first frame comes out best from the clip itself: Shot setup → First frame → Render still uses the
          clip's own prompt and cast.
        </div>
      </aside>
    </div>
  );
}
