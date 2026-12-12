import { useCallback, useEffect, useRef, useState, type Ref } from "react";
import { MediaPlayer, MediaProvider, type MediaPlayerInstance } from "@vidstack/react";
import { DefaultVideoLayout, defaultLayoutIcons } from "@vidstack/react/player/layouts/default";

// Shared player for every real (controls-enabled) video surface in the app --
// Vidstack instead of the native <video> element, for real control over the
// control bar (skinned to the app's own theme via --media-* CSS variables in
// index.css, playback-speed menu built in) rather than whatever the OS/browser
// happens to render. Decorative, controls-less preview thumbnails (card
// hover-posters, the tiny collapsed-row thumbnail) intentionally stay native
// <video> -- a full player is unnecessary weight for something that's just a
// muted background image.
export default function VideoPlayer({
  src,
  className,
  muted,
  poster,
  onTimeUpdate,
  controls = true,
  playerRef,
  loop,
  autoPlay,
  clipStart,
  clipEnd,
  onEnded,
  style,
  showResolution,
  fps,
}: {
  src?: string | null;
  className?: string;
  muted?: boolean;
  poster?: string | null;
  onTimeUpdate?: (currentTime: number) => void;
  // Set false for a player that's on screen only as a non-interactive
  // preview (e.g. an unselected carousel neighbor) -- the control-bar icons
  // are visual noise on a card nothing inside is clickable on.
  controls?: boolean;
  // Handle on the Vidstack player (play(), pause(), currentTime) for callers that drive several players at once.
  playerRef?: Ref<MediaPlayerInstance>;
  loop?: boolean;
  autoPlay?: boolean;
  // Play only a stretch of one longer file (seconds): a scene of the uploaded source video.
  clipStart?: number;
  clipEnd?: number;
  onEnded?: () => void;
  style?: React.ComponentProps<typeof MediaPlayer>["style"];
  // Tag in the top-left corner with the file's real pixel size (read from the loaded video, so it is right for upscales too).
  showResolution?: boolean;
  // Frame rate shown after the size in that tag, when the caller knows it (a <video> element does not report it).
  fps?: number;
}) {
  const player = useRef<MediaPlayerInstance | null>(null);
  const setPlayer = useCallback(
    (instance: MediaPlayerInstance | null) => {
      player.current = instance;
      if (typeof playerRef === "function") playerRef(instance);
      else if (playerRef) (playerRef as { current: MediaPlayerInstance | null }).current = instance;
    },
    [playerRef],
  );

  // Pressing the progress bar (a click or the start of a drag) pauses the video and it stays paused where it is let go, so a frame can be
  // looked at: before, a playing or looping player carried on as soon as the mouse was released.
  useEffect(() => {
    const el = player.current?.el;
    if (!el) return;
    const onDown = (e: Event) => {
      if (e.target instanceof Element && e.target.closest(".vds-time-slider, media-time-slider")) player.current?.pause();
    };
    el.addEventListener("pointerdown", onDown, true);
    return () => el.removeEventListener("pointerdown", onDown, true);
  }, [src, controls]);

  useEffect(() => {
    if (!onTimeUpdate) return;
    return player.current?.subscribe(({ currentTime }) => onTimeUpdate(currentTime));
  }, [onTimeUpdate]);

  const [resolution, setResolution] = useState<string | null>(null);
  useEffect(() => {
    setResolution(null);
    const el = player.current?.el;
    if (!showResolution || !el) return;
    const read = (video: HTMLVideoElement) => {
      if (video.videoWidth) setResolution(`${video.videoWidth}x${video.videoHeight}`);
    };
    const existing = el.querySelector("video");
    if (existing && existing.readyState >= 1) read(existing);
    // loadedmetadata does not bubble, so listen in the capture phase on the player element.
    const onMeta = (e: Event) => {
      if (e.target instanceof HTMLVideoElement) read(e.target);
    };
    el.addEventListener("loadedmetadata", onMeta, true);
    return () => el.removeEventListener("loadedmetadata", onMeta, true);
  }, [showResolution, src]);

  if (!src) return null;

  return (
    <MediaPlayer
      ref={setPlayer}
      src={src}
      muted={muted}
      poster={poster ?? undefined}
      playsInline
      // Only pass what was asked for: Vidstack treats an explicit undefined clip time as a clip of nothing ("LIVE").
      {...(loop !== undefined ? { loop } : {})}
      {...(autoPlay !== undefined ? { autoPlay } : {})}
      {...(clipStart !== undefined ? { clipStartTime: clipStart } : {})}
      {...(clipEnd !== undefined ? { clipEndTime: clipEnd } : {})}
      // onEnd also fires at a clip's end; the native ended event never does for a stretch of a longer file.
      {...(onEnded ? { onEnd: onEnded } : {})}
      className={className}
      style={style}
      // Vidstack's default 2s idle delay is tuned for long-form video --
      // these clips are only a few seconds long, so controls should tuck
      // away almost as soon as playback starts rather than lingering over
      // most of the clip.
      controlsDelay={500}
    >
      <MediaProvider />
      {showResolution && resolution && (
        <span className="pointer-events-none absolute top-2 left-2 z-10 rounded-full bg-black/65 px-2 py-0.5 text-xs font-medium text-white">
          {resolution}
          {fps ? ` · ${fps} fps` : ""}
        </span>
      )}
      {controls && (
        <DefaultVideoLayout
          icons={defaultLayoutIcons}
          slots={{ googleCastButton: null }}
          // Vidstack swaps to a cramped "small" layout (vertical volume
          // popup, controls split across extra rows) below 380px tall --
          // every player in this app is embedded well under that, so left
          // alone it was the small layout everywhere, never the large one.
          // Forcing the large layout keeps one predictable, orderly control
          // bar regardless of how small the embed is.
          smallLayoutWhen={false}
        />
      )}
    </MediaPlayer>
  );
}
