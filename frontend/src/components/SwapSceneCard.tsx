import { SceneCropField } from "./SceneCropField";
import { useState } from "react";
import VideoPlayer from "./VideoPlayer";
import { Play } from "lucide-react";
import { mediaUrl } from "../lib/api";
import type { SwapCastEntry, SwapScene } from "../schemas";
import type { SwapScenePatch } from "../lib/swapApi";

// Naming a feature the scene lacks makes the model invent it ("keep the stripes" grew light rays).
const RISKY = ["stripe", "ray", "beam", "door", "window", "cabinet"];

type PersonDraft = {
  id?: string;
  cast_id: string | null;
  target_description: string;
  order: number;
  sam_text?: string;
  select?: string;
  index?: number;
  expand_px?: number | null;
  track?: { frame: number; box: number[]; model?: string; expand_px?: number; until?: number } | null;
};

const SELECTIONS: [string, string][] = [
  ["largest", "the biggest one"],
  ["leftmost", "the leftmost one"],
  ["rightmost", "the rightmost one"],
  ["index", "number…"],
];

export default function SwapSceneCard({
  scene,
  cast,
  isLast,
  busy,
  sourceUrl,
  fps,
  aspect,
  onSave,
  onMerge,
  hideMedia = false,
  sceneBusy = false,
  hasResults = false,
  method = "lora",
  onPreviewMasks,
  onApplySplit,
  previewing = false,
  status,
  simple = false,
  top,
  children,
}: {
  top?: React.ReactNode; // this scene's results (the original beside its latest generation): right under the title, above the fields
  simple?: boolean; // Simple view: only the framing text, who is replaced and with which character; the rest is on the Edit view
  status?: React.ReactNode; // this scene's render status (queued position / running stage and step / done), next to the title
  method?: string; // "masked": SAM picks each person and the whole scene renders once (see backend/swap/masked.py)
  onPreviewMasks?: () => void;
  onApplySplit?: () => void; // cut the scene where the mask preview lost a person (the preview's suggested_cuts)
  previewing?: boolean;
  sourceUrl?: string | null;
  fps: number;
  aspect: number;
  scene: SwapScene;
  cast: SwapCastEntry[];
  isLast: boolean;
  busy: boolean;
  onSave: (patch: SwapScenePatch) => void;
  onMerge: () => void;
  hideMedia?: boolean; // the result below shows the original beside it, so the still is not repeated
  sceneBusy?: boolean; // this scene has a queued or running pass: it cannot be edited
  hasResults?: boolean; // saving re-plans the scene; earlier results stay in its history
  children?: React.ReactNode; // this scene's runs and results
}) {
  const [background, setBackground] = useState(scene.background_text);
  const [people, setPeople] = useState<PersonDraft[]>(
    scene.people.map((p) => ({ ...p })),
  );
  const warnings = RISKY.filter((w) => background.toLowerCase().includes(w));
  const thumb = mediaUrl(scene.thumb_url);
  const [playing, setPlaying] = useState(false);
  const [replay, setReplay] = useState(0); // remounting the clip player is the simple way to loop a scene's stretch
  const src = mediaUrl(scene.clip_url); // this scene's own clip of the original

  return (
    <div className="space-y-3 rounded-lg border border-border bg-bg-alt p-3">
      <div className="flex gap-3">
        {!hideMedia && (
          <div className="w-72 shrink-0 max-sm:w-40">
            {playing && src ? (
              <VideoPlayer
                key={replay}
                src={src}
                className="w-full rounded bg-black"
                style={{ aspectRatio: aspect }}
                autoPlay
                onEnded={() => setReplay((n) => n + 1)}
              />
            ) : (
              <button
                className="relative block w-full p-0"
                title="Play this scene"
                onClick={() => setPlaying(true)}
                disabled={!src}
              >
                {thumb ? (
                  <img
                    src={thumb}
                    alt=""
                    className="w-full rounded bg-black object-contain"
                    style={{ aspectRatio: aspect }}
                  />
                ) : (
                  <div
                    className="w-full rounded bg-bg"
                    style={{ aspectRatio: aspect }}
                  />
                )}
                <span className="absolute inset-0 flex items-center justify-center">
                  <Play
                    size={36}
                    className="rounded-full bg-black/60 p-1.5 text-white"
                  />
                </span>
              </button>
            )}
            {playing && (
              <button
                className="mt-1 w-full py-0.5 text-xs"
                onClick={() => setPlaying(false)}
              >
                Show still
              </button>
            )}
          </div>
        )}
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-text-h">
              Scene {scene.index + 1}
            </span>
            <span className="text-xs text-text-muted">
              {scene.frames_24} frames ·{" "}
              {method === "masked"
                ? "one render with everyone"
                : `${scene.chunks.length} chunk${scene.chunks.length === 1 ? "" : "s"}`}
            </span>
            {scene.removed && (
              <span className="rounded bg-bg px-1.5 py-0.5 text-xs text-status-failed">
                left out of the film
              </span>
            )}
            {!simple && (
            <span className="ml-auto flex gap-2">
              {isLast && (
                <button
                  className="py-0.5 text-xs"
                  disabled={busy}
                  title="The last scenes can be left out of the assembled film (the soundtrack is cut to match)"
                  onClick={() => onSave({ index: scene.index, removed: !scene.removed })}
                >
                  {scene.removed ? "Put back in the film" : "Leave out of the film"}
                </button>
              )}
              {!isLast && (
                <button
                  className="py-0.5 text-xs"
                  disabled={busy || sceneBusy}
                  onClick={onMerge}
                >
                  Merge with next
                </button>
              )}
            </span>
            )}
          </div>

          {/* The render state (queue position, stage, step bar, time) gets its own row under the title. */}
          {status && <div className="flex">{status}</div>}
          {top}
          {!simple && method === "masked" && (
            <SceneCropField
              crop={scene.crop}
              disabled={busy || sceneBusy}
              onChange={(crop) => onSave({ index: scene.index, crop })}
            />
          )}

          <div>
            <label className="text-xs text-text-muted">
              {method === "masked"
                ? "Framing and background in words (close-ups: the photo's own background can leak in otherwise)"
                : "What is in the background (only things that really are there)"}
            </label>
            <textarea
              className="h-14 w-full text-sm"
              placeholder={
                method === "masked"
                  ? "e.g. an extreme close-up of his face against a dark blue-gray wall, out of focus"
                  : "Empty = keep the background exactly as in the video"
              }
              value={background}
              onChange={(e) => setBackground(e.target.value)}
            />
            {!simple && warnings.length > 0 && (
              <div className="text-xs text-amber-400">
                Risky word{warnings.length > 1 ? "s" : ""}:{" "}
                {warnings.join(", ")} — naming something the scene lacks can
                make the model draw it.
              </div>
            )}
          </div>

          <div className="space-y-1.5">
            {people.map((p, i) => (
              <div
                key={p.id ?? i}
                className="flex flex-wrap items-center gap-2"
              >
                {method === "masked" ? (
                  <>
                    <input
                      className="min-w-[14rem] flex-1 text-sm"
                      title="SAM finds the people matching this on the scene's first frame. Describe what you see (hair, clothes): the plain word 'person' can miss someone half out of frame."
                      placeholder='What SAM looks for, e.g. "man with long brown hair in a brown jacket"'
                      value={p.sam_text || p.target_description}
                      onChange={(e) =>
                        setPeople(
                          people.map((x, j) =>
                            j === i ? { ...x, sam_text: e.target.value, target_description: e.target.value } : x,
                          ),
                        )
                      }
                    />
                    {!simple && (
                    <select
                      title="Which of the people SAM finds this is"
                      value={p.select || "largest"}
                      onChange={(e) => setPeople(people.map((x, j) => (j === i ? { ...x, select: e.target.value } : x)))}
                    >
                      {SELECTIONS.map(([v, label]) => (
                        <option key={v} value={v}>
                          {label}
                        </option>
                      ))}
                    </select>
                    )}
                    {!simple && p.select === "index" && (
                      <input
                        type="number"
                        min={0}
                        className="w-16 text-sm"
                        title="0 = the first person SAM found"
                        value={p.index ?? 0}
                        onChange={(e) =>
                          setPeople(people.map((x, j) => (j === i ? { ...x, index: Number(e.target.value) || 0 } : x)))
                        }
                      />
                    )}
                    {!simple && !p.track && (
                      <input
                        type="number"
                        min={0}
                        max={256}
                        step={10}
                        className="w-20 text-sm"
                        title="Redraw margin (px): how far beyond the original person's outline the model may redraw. A new character wider than the original (a hat brim, more hair) is cut at this edge: raise it (e.g. 140). Empty = 64. More margin redraws more of the background."
                        placeholder="margin 64"
                        value={p.expand_px ?? ""}
                        onChange={(e) =>
                          setPeople(
                            people.map((x, j) =>
                              j === i ? { ...x, expand_px: e.target.value === "" ? null : Number(e.target.value) } : x,
                            ),
                          )
                        }
                      />
                    )}
                    {p.track && (
                      <span
                        className="inline-flex items-center gap-1 rounded border border-border px-1.5 py-0.5 text-xs"
                        title={`Manual mask: SAM 2.1 tracks the box [${p.track.box.map((v) => Math.round(v)).join(", ")}] drawn on source frame ${p.track.frame}, both ways, instead of SAM 3.1's first-frame search. Set through the API.`}
                      >
                        manual mask · frame {p.track.frame}{p.track.until != null ? `–${p.track.until}` : ""}
                        {!simple && (
                        <button
                          type="button"
                          className="px-1 py-0 text-xs"
                          title="Go back to finding this person with SAM's text search"
                          onClick={() => setPeople(people.map((x, j) => (j === i ? { ...x, track: null } : x)))}
                        >
                          ×
                        </button>
                        )}
                      </span>
                    )}
                  </>
                ) : (
                  <input
                    className="min-w-[14rem] flex-1 text-sm"
                    placeholder='Who to replace, e.g. "the man on the left in the grey hoodie"'
                    value={p.target_description}
                    onChange={(e) =>
                      setPeople(
                        people.map((x, j) =>
                          j === i
                            ? { ...x, target_description: e.target.value }
                            : x,
                        ),
                      )
                    }
                  />
                )}
                <select
                  value={p.cast_id ?? ""}
                  onChange={(e) =>
                    setPeople(
                      people.map((x, j) =>
                        j === i ? { ...x, cast_id: e.target.value || null } : x,
                      ),
                    )
                  }
                >
                  <option value="">— character —</option>
                  {cast.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name || "(unnamed)"}
                    </option>
                  ))}
                </select>
                {!simple && (
                <button
                  className="py-0.5 text-xs"
                  onClick={() =>
                    setPeople(
                      people
                        .filter((_, j) => j !== i)
                        .map((x, j) => ({ ...x, order: j })),
                    )
                  }
                >
                  Remove
                </button>
                )}
              </div>
            ))}
            {people.length === 0 && (
              <div className="text-xs text-text-muted">
                Nobody assigned: this scene keeps the original footage.
              </div>
            )}
            <div className="flex flex-wrap items-center gap-2">
              {!simple && (
              <button
                className="py-0.5 text-xs"
                disabled={sceneBusy}
                onClick={() =>
                  setPeople([
                    ...people,
                    {
                      cast_id: null,
                      target_description: "",
                      order: people.length,
                      sam_text: "",
                      select: "largest",
                      index: 0,
                      track: null,
                    },
                  ])
                }
              >
                Add person
              </button>
              )}
              <button
                className="py-0.5 text-xs"
                disabled={busy || sceneBusy}
                onClick={() =>
                  onSave({
                    index: scene.index,
                    background_text: background,
                    people: people.map((p, i) => ({ ...p, order: i })),
                  })
                }
              >
                Save scene
              </button>
              {method === "masked" && onPreviewMasks && (
                <button
                  className="py-0.5 text-xs"
                  disabled={busy || sceneBusy || previewing || scene.people.length === 0}
                  title="Runs only SAM on the saved scene (~20 s, no generation) to show who will be replaced"
                  onClick={onPreviewMasks}
                >
                  {previewing ? "Checking masks…" : "Preview masks"}
                </button>
              )}
              {sceneBusy ? (
                <span className="text-xs text-text-muted">
                  Queued or running: wait or cancel it to edit this scene.
                </span>
              ) : (
                hasResults &&
                !simple && (
                  <span className="text-xs text-text-muted">
                    Saving changes re-plans this scene; its earlier results stay
                    in the history.
                  </span>
                )
              )}
            </div>
          </div>
          {method === "masked" && scene.mask_preview && (
            <div className="space-y-1">
              <div className="flex flex-wrap gap-2 text-xs">
                {scene.mask_preview.people.map((m) => (
                  <span key={m.id} className="flex items-center gap-1">
                    <span
                      className="inline-block h-3 w-3 rounded-sm"
                      style={{ background: `rgb(${[...m.color].reverse().join(",")})` }}
                    />
                    {m.name}: {m.sam_text}
                  </span>
                ))}
              </div>
              <div className="flex gap-1 overflow-x-auto">
                {scene.mask_preview.thumbs.map((t) => (
                  <figure key={t.frame} className="m-0 shrink-0">
                    <img src={mediaUrl(t.url) ?? undefined} alt="" className="h-28 rounded" />
                    <figcaption className="text-center text-[10px] text-text-muted">frame {t.frame}</figcaption>
                  </figure>
                ))}
              </div>
              {onApplySplit && scene.mask_preview.suggested_cuts.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 rounded border border-amber-500/50 px-2 py-1 text-xs text-amber-400">
                  Suggested split at source frames {scene.mask_preview.suggested_cuts.join(", ")}: each part then has the person on every frame, or nobody.
                  <button className="py-0.5 text-xs" disabled={busy || sceneBusy} onClick={onApplySplit}>
                    Apply split
                  </button>
                </div>
              )}
              {scene.mask_preview.warnings.length ? (
                <ul className="list-disc pl-4 text-xs text-amber-400">
                  {scene.mask_preview.warnings.map((w) => (
                    <li key={w}>{w}</li>
                  ))}
                </ul>
              ) : (
                <div className="text-xs text-status-done">Everyone was found on every frame.</div>
              )}
            </div>
          )}
        </div>
      </div>
      {children}
    </div>
  );
}
