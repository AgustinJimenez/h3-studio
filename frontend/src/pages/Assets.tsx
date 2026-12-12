import { useMemo, useState } from "react";
import { Link } from "@tanstack/react-router";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, referencePreviewUrl } from "../lib/api";
import { useVideos } from "../lib/queries";
import type { Character, LibraryEntry, Video } from "../schemas";

// One asset = every copy of a character/place with the same name and kind across all videos (characters are stored per
// video; the same Markos exists in many of them).
type Copy = { video: Video; character: Character };
type Asset = { key: string; name: string; kind: Character["kind"]; copies: Copy[] };

function imageRefs(c: Character) {
  return c.references.filter((r) => r.type === "image");
}

// Assets: the characters and places of every video in one place, so a cast is set up once and reused. "Add to video"
// copies one into another video (descriptions, image settings and references; the reference files are shared, not
// duplicated, so deleting the video that owns a generated image file would break the copies).
export default function Assets() {
  const qc = useQueryClient();
  const { data: summaries = [] } = useVideos();
  const results = useQueries({
    queries: summaries.map((s) => ({ queryKey: ["video", s.id], queryFn: () => api.getVideo(s.id) })),
  });
  const videos = results.map((r) => r.data).filter((v): v is Video => !!v);
  const loading = results.some((r) => r.isLoading);
  const [filter, setFilter] = useState<"all" | "person" | "environment">("all");
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState("");
  const { data: entries = [] } = useQuery({ queryKey: ["library"], queryFn: api.listLibrary });
  const refreshAll = () => {
    qc.invalidateQueries({ queryKey: ["library"] });
    qc.invalidateQueries({ queryKey: ["video"] });
    qc.invalidateQueries({ queryKey: ["videos"] });
  };
  async function libraryAction(action: () => Promise<unknown>, done: string) {
    try {
      await action();
      refreshAll();
      toast.success(done);
    } catch (err) {
      toast.error((err as Error).message);
    }
  }

  const assets = useMemo(() => {
    const map = new Map<string, Asset>();
    for (const video of videos)
      for (const character of video.characters) {
        const name = (character.name || "(unnamed)").trim();
        // "Santamaría" and "Santamaria" are the same person: compare names without accents or case.
        const key = `${character.kind}:${name.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase()}`;
        const a = map.get(key) ?? { key, name, kind: character.kind, copies: [] };
        a.copies.push({ video, character });
        map.set(key, a);
      }
    // Most-used first, the newest copy of each first.
    return [...map.values()]
      .map((a) => ({ ...a, copies: [...a.copies].sort((x, y) => (y.video.created_at ?? 0) - (x.video.created_at ?? 0)) }))
      .sort((a, b) => b.copies.length - a.copies.length || a.name.localeCompare(b.name));
  }, [videos]);

  const shown = assets.filter(
    (a) => (filter === "all" || a.kind === filter) && (!search.trim() || a.name.toLowerCase().includes(search.trim().toLowerCase()))
  );

  async function addTo(source: Copy, targetId: string) {
    const target = videos.find((v) => v.id === targetId);
    if (!target) return;
    const c = source.character;
    setBusy(`${c.id}:${targetId}`);
    try {
      const created = await api.createCharacter(targetId, {
        kind: c.kind,
        name: c.name,
        identity_description: c.identity_description,
        wardrobe_notes: c.wardrobe_notes,
        retention: c.retention,
      });
      await api.updateCharacter(targetId, created.id, { image_gen: c.image_gen });
      for (const r of c.references) await api.addReference(targetId, created.id, { type: r.type, path: r.path, note: r.note });
      qc.invalidateQueries({ queryKey: ["video", targetId] });
      qc.invalidateQueries({ queryKey: ["videos"] });
      toast.success(`${c.name} added to "${target.title}"`);
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setBusy("");
    }
  }

  return (
    <div className="mx-auto max-w-[1300px] px-4 py-5">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <h1 className="m-0 text-2xl">Assets</h1>
        <div className="flex gap-1">
          {(["all", "person", "environment"] as const).map((f) => (
            <button key={f} type="button" className={`px-2.5 py-1 text-xs ${filter === f ? "border-accent bg-accent/20" : "opacity-75"}`} onClick={() => setFilter(f)}>
              {f === "all" ? "All" : f === "person" ? "Characters" : "Places"}
            </button>
          ))}
        </div>
        <input style={{ width: "14rem" }} placeholder="Search by name" value={search} onChange={(e) => setSearch(e.target.value)} />
        <span className="text-xs text-text-muted">
          {loading ? "Loading videos…" : `${assets.length} assets in ${videos.length} videos`}
        </span>
      </div>
      <h2 className="mb-1 text-lg">Library</h2>
      <p className="mb-3 max-w-3xl text-sm opacity-75">
        Saved once, used by any video: their reference files live in the library, and a change saved from one video updates every
        video that uses them. Save one from the cards below or from a character's page.
      </p>
      <div className="mb-8 grid grid-cols-[repeat(auto-fill,minmax(300px,1fr))] gap-3">
        {entries.length === 0 && <div className="text-sm opacity-60">Nothing saved to the library yet.</div>}
        {entries.map((e) => (
          <LibraryCard
            key={e.id}
            entry={e}
            videos={videos}
            onAdd={(videoId) => libraryAction(() => api.addLibraryEntryToVideo(e.id, videoId), `${e.name} added (linked to the library)`)}
            onDelete={() => libraryAction(() => api.deleteLibraryEntry(e.id), `${e.name} removed from the library`)}
          />
        ))}
      </div>
      <h2 className="mb-1 text-lg">In your videos</h2>
      <p className="mb-4 max-w-3xl text-sm opacity-75">
        Characters and places are stored per video. Pick the copy you want (its references, descriptions and image settings) and add
        it to another video. Reference files are shared, not duplicated.
      </p>
      <div className="grid grid-cols-[repeat(auto-fill,minmax(300px,1fr))] gap-3">
        {shown.map((a) => (
          <AssetCard
            key={a.key}
            asset={a}
            videos={videos}
            busy={busy}
            onAdd={addTo}
            onSave={(copy) => libraryAction(() => api.saveToLibrary(copy.video.id, copy.character.id), `${copy.character.name} saved to the library`)}
          />
        ))}
      </div>
      {!loading && shown.length === 0 && <div className="text-sm opacity-70">Nothing matches.</div>}
    </div>
  );
}

function LibraryCard({
  entry,
  videos,
  onAdd,
  onDelete,
}: {
  entry: LibraryEntry;
  videos: Video[];
  onAdd: (videoId: string) => void;
  onDelete: () => void;
}) {
  const used = new Set(entry.used_in.map((u) => u.video_id));
  const images = entry.references.filter((r) => r.type === "image");
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-accent bg-bg-alt p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="truncate font-medium text-text-h">{entry.name}</span>
        <span className="text-xs text-text-muted">{entry.kind === "environment" ? "place" : "character"} · library</span>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {images.slice(0, 6).map((r) => (
          <img key={r.id} src={referencePreviewUrl(r.path) ?? undefined} alt="" title={r.note || r.path} className="h-16 w-16 rounded object-cover" />
        ))}
        {entry.references.length - images.length > 0 && (
          <span className="self-center text-xs opacity-70">+{entry.references.length - images.length} video/audio</span>
        )}
      </div>
      {entry.identity_description && <div className="line-clamp-2 text-xs opacity-80">{entry.identity_description}</div>}
      <div className="flex items-center gap-2 text-xs">
        <select className="min-w-0 flex-1 text-xs" value="" onChange={(e) => e.target.value && onAdd(e.target.value)}>
          <option value="">Add to video…</option>
          {videos
            .filter((v) => !used.has(v.id))
            .map((v) => (
              <option key={v.id} value={v.id}>
                {v.title}
              </option>
            ))}
        </select>
        <button
          type="button"
          className="border-0 bg-transparent p-0 text-xs text-danger disabled:opacity-40"
          disabled={entry.used_in.length > 0}
          title={entry.used_in.length ? "Still used by a video" : "Remove from the library (and its files)"}
          onClick={onDelete}
        >
          Delete
        </button>
      </div>
      <div className="line-clamp-2 text-[11px] opacity-60">
        {entry.used_in.length ? `Used in ${entry.used_in.map((u) => u.video_title).join(", ")}` : "Not used by any video yet"}
      </div>
    </div>
  );
}

function AssetCard({
  asset,
  videos,
  busy,
  onAdd,
  onSave,
}: {
  asset: Asset;
  videos: Video[];
  busy: string;
  onAdd: (source: Copy, targetId: string) => void;
  onSave: (source: Copy) => void;
}) {
  const [index, setIndex] = useState(0);
  const copy = asset.copies[Math.min(index, asset.copies.length - 1)];
  const c = copy.character;
  const refs = imageRefs(c);
  const inVideos = new Set(asset.copies.map((x) => x.video.id));
  return (
    <div className="flex flex-col gap-2 rounded-lg border border-border bg-bg-alt p-3">
      <div className="flex items-center justify-between gap-2">
        <span className="truncate font-medium text-text-h">{asset.name}</span>
        <span className="text-xs text-text-muted">{asset.kind === "environment" ? "place" : "character"}</span>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {refs.length === 0 && <span className="text-xs opacity-60">no image references</span>}
        {refs.slice(0, 6).map((r) => (
          <img key={r.id} src={referencePreviewUrl(r.path) ?? undefined} alt="" title={`${r.path}${r.note ? `\n(${r.note})` : ""}`} className="h-16 w-16 rounded object-cover" />
        ))}
        {refs.length > 6 && <span className="self-center text-xs opacity-70">+{refs.length - 6}</span>}
      </div>
      {c.identity_description && (
        <div className="line-clamp-3 text-xs opacity-80" title={c.identity_description}>
          {c.identity_description}
        </div>
      )}
      <label className="flex items-center gap-2 text-xs">
        <span className="shrink-0 opacity-75">Copy from</span>
        <select className="text-xs" value={index} onChange={(e) => setIndex(Number(e.target.value))}>
          {asset.copies.map((x, i) => (
            <option key={x.character.id} value={i}>
              {x.video.title} · {imageRefs(x.character).length} image ref{imageRefs(x.character).length === 1 ? "" : "s"}
            </option>
          ))}
        </select>
      </label>
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <Link to="/videos/$id/characters/$characterId" params={{ id: copy.video.id, characterId: c.id }}>
          Open
        </Link>
        {c.library_id ? (
          <span className="rounded bg-accent/20 px-1 text-[10px]">in library</span>
        ) : (
          <button type="button" className="py-0.5 text-xs" onClick={() => onSave(copy)} title="Copy this one into the shared library (its files are copied there)">
            Save to library
          </button>
        )}
        <select
          className="min-w-0 flex-1 text-xs"
          value=""
          disabled={!!busy}
          onChange={(e) => {
            if (e.target.value) onAdd(copy, e.target.value);
          }}
        >
          <option value="">{busy.startsWith(`${c.id}:`) ? "Adding…" : "Add to video…"}</option>
          {videos
            .filter((v) => !inVideos.has(v.id))
            .map((v) => (
              <option key={v.id} value={v.id}>
                {v.title}
              </option>
            ))}
        </select>
      </div>
      <div className="line-clamp-2 text-[11px] opacity-60" title={asset.copies.map((x) => x.video.title).join("\n")}>
        In {asset.copies.length} video{asset.copies.length > 1 ? "s" : ""}: {asset.copies.map((x) => x.video.title).join(", ")}
      </div>
    </div>
  );
}
