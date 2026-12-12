import { useMemo, useState } from "react";
import { Link } from "@tanstack/react-router";
import { useQueries } from "@tanstack/react-query";
import { api, mediaUrl } from "../lib/api";
import { useVideos } from "../lib/queries";
import type { Video } from "../schemas";

type Kind = "take" | "still" | "image" | "film";
type Item = { key: string; kind: Kind; url: string; video: Video; label: string; detail: string; time: number; current?: boolean };

const KINDS: { value: Kind | "all"; label: string }[] = [
  { value: "all", label: "Everything" },
  { value: "take", label: "Clip takes" },
  { value: "still", label: "Clip stills" },
  { value: "image", label: "Character & place images" },
  { value: "film", label: "Joined films" },
];

function collect(video: Video): Item[] {
  const out: Item[] = [];
  const base = video.created_at ?? 0;
  for (const clip of video.clips) {
    for (const take of clip.history) {
      if (!take.output_url) continue;
      out.push({
        key: `take-${clip.id}-${take.id}`, kind: "take", url: take.output_url, video, current: take.current,
        label: `Clip ${clip.order + 1}${clip.note ? ` · ${clip.note}` : ""}`,
        detail: [take.resolution, take.seed != null ? `seed ${take.seed}` : "", take.seconds ? `${Math.round(take.seconds)} s` : ""].filter(Boolean).join(" · "),
        time: take.finished_at,
      });
    }
    for (const still of clip.stills) {
      if (still.status !== "done" || !still.output_url) continue;
      out.push({
        key: `still-${still.id}`, kind: "still", url: still.output_url, video, label: `Clip ${clip.order + 1} still`,
        detail: `seed ${still.seed}${still.width ? ` · ${still.width}x${still.height}` : ""}`, time: still.created_at ?? base,
      });
    }
  }
  for (const character of video.characters)
    for (const image of character.generated_images) {
      if (image.status !== "done" || !image.output_url) continue;
      out.push({ key: `img-${image.id}`, kind: "image", url: image.output_url, video, label: character.name || "(unnamed)", detail: image.prompt, time: base });
    }
  if (video.concat_output_url) out.push({ key: `film-${video.id}`, kind: "film", url: video.concat_output_url, video, label: "Joined film", detail: video.title, time: base });
  return out;
}

const isVideo = (url: string) => /\.(mp4|mov|webm|mkv)(\?|$)/i.test(url);

// Gallery: everything rendered across all videos (clip takes, clip stills, character and place images, joined films),
// newest first, filterable by kind and video. Videos play on hover; each item links to its video.
export default function Gallery() {
  const { data: summaries = [] } = useVideos();
  const results = useQueries({ queries: summaries.map((s) => ({ queryKey: ["video", s.id], queryFn: () => api.getVideo(s.id) })) });
  const videos = results.map((r) => r.data).filter((v): v is Video => !!v);
  const [kind, setKind] = useState<Kind | "all">("all");
  const [videoId, setVideoId] = useState("");
  const [limit, setLimit] = useState(60);

  const items = useMemo(
    () =>
      videos
        .flatMap(collect)
        .filter((i) => (kind === "all" || i.kind === kind) && (!videoId || i.video.id === videoId))
        .sort((a, b) => b.time - a.time),
    [videos, kind, videoId]
  );

  return (
    <div className="mx-auto max-w-[min(96vw,112rem)] px-4 py-5">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <h1 className="m-0 text-2xl">Gallery</h1>
        <div className="flex flex-wrap gap-1">
          {KINDS.map((k) => (
            <button key={k.value} type="button" className={`px-2.5 py-1 text-xs ${kind === k.value ? "border-accent bg-accent/20" : "opacity-75"}`} onClick={() => setKind(k.value)}>
              {k.label}
            </button>
          ))}
        </div>
        <select style={{ width: "auto" }} value={videoId} onChange={(e) => setVideoId(e.target.value)}>
          <option value="">All videos</option>
          {videos.map((v) => (
            <option key={v.id} value={v.id}>
              {v.title}
            </option>
          ))}
        </select>
        <span className="text-xs text-text-muted">
          {results.some((r) => r.isLoading) ? "Loading…" : `${items.length} items`}
        </span>
      </div>
      <div className="grid grid-cols-[repeat(auto-fill,minmax(260px,1fr))] gap-3">
        {items.slice(0, limit).map((item) => (
          <div key={item.key} className="flex flex-col gap-1 rounded-lg border border-border bg-bg-alt p-2">
            <a href={mediaUrl(item.url) ?? undefined} target="_blank" rel="noreferrer" className="block">
              {isVideo(item.url) ? (
                <video
                  src={mediaUrl(item.url) ?? undefined}
                  muted
                  preload="metadata"
                  className="aspect-video w-full rounded bg-black object-contain"
                  onMouseEnter={(e) => e.currentTarget.play().catch(() => undefined)}
                  onMouseLeave={(e) => e.currentTarget.pause()}
                />
              ) : (
                <img src={mediaUrl(item.url) ?? undefined} alt="" loading="lazy" className="aspect-video w-full rounded bg-black object-contain" />
              )}
            </a>
            <div className="flex items-center justify-between gap-2 text-xs">
              <span className="truncate font-medium">
                {item.label}
                {item.current && <span className="ml-1 rounded bg-accent/20 px-1 text-[10px]">in use</span>}
              </span>
              <span className="shrink-0 opacity-60">{{ take: "take", still: "still", image: "image", film: "film" }[item.kind]}</span>
            </div>
            <div className="line-clamp-1 text-[11px] opacity-70" title={item.detail}>
              {item.detail}
            </div>
            <Link to="/videos/$id" params={{ id: item.video.id }} className="truncate text-[11px]">
              {item.video.title}
            </Link>
          </div>
        ))}
      </div>
      {items.length > limit && (
        <button type="button" className="mt-4" onClick={() => setLimit(limit + 60)}>
          Show more ({items.length - limit} left)
        </button>
      )}
    </div>
  );
}
