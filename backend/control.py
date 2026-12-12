"""Control videos: the depth guide H3 follows for a clip's camera movement and blocking.

A control video can come from anywhere (a Blender previs, a scene of an existing video). H3 renders at least 124 frames, so a
short stretch of footage is slowed down to that length rather than padded with footage that does not belong to the shot."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from typing import Any

import cv2

from .swap import scenes

FPS = 24
MIN_FRAMES = scenes.MIN_FRAMES  # H3's shortest clip


def _run(args: list[str]) -> None:
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-400:]}")


def build_control_clip(src: str, start_src: int, end_src: int, fps_src: float, width: int, height: int, dest: str, *,
                       min_frames: int = MIN_FRAMES, frames: int | None = None) -> dict[str, Any]:
    """Writes `dest`: source frames start..end (inclusive) at 24 fps, scaled to width x height. With `frames` the clip is
    slowed down or sped up to exactly that many frames (so it matches the clip it guides); otherwise one shorter than
    `min_frames` is slowed down to that. Returns what was done."""
    if end_src < start_src:
        raise ValueError("the range ends before it starts")
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    ff = scenes.ffmpeg_exe()
    with tempfile.TemporaryDirectory() as tmp:
        mid = str(Path(tmp) / "range.mp4")
        _run([ff, "-v", "error", "-y", "-i", str(src), "-vf",
              f"select='between(n,{int(start_src)},{int(end_src)})',setpts=N/FRAME_RATE/TB,fps={FPS},scale={int(width)}:{int(height)}:flags=lanczos",
              "-an", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", mid])
        n = scenes.count_frames(mid)
        target = int(frames) if frames else max(n, min_frames)
        if n == target:
            Path(dest).write_bytes(Path(mid).read_bytes())
            return {"source_frames": end_src - start_src + 1, "frames_24": n, "frames": n, "stretched": False}
        _run([ff, "-v", "error", "-y", "-i", mid, "-vf", f"setpts=PTS*{target}/{n},fps={FPS}", "-frames:v", str(target), "-an",
              "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(dest)])
    return {"source_frames": end_src - start_src + 1, "frames_24": n, "frames": scenes.count_frames(str(dest)), "stretched": True}


def context_tail(src: str, dest: str, keep: int) -> int:
    """Writes the LAST `keep` frames of `src` to `dest` (all of it when it is shorter) and returns how many it holds.
    A continuation clip must start from where the previous one ends: WanGP's own `keep_frames_video_source` keeps the FIRST frames."""
    total = scenes.count_frames(str(src))
    n = min(int(keep), total)
    scenes.cut_frames(str(src), str(dest), total - n, n)
    return n


def crop_filter(crop: list[float] | None) -> str | None:
    """ffmpeg crop for a region given as fractions of the frame, [x, y, width, height]; None for the whole frame."""
    if not crop:
        return None
    x, y, w, h = (float(v) for v in crop)
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 - x + 1e-9 and 0 < h <= 1 - y + 1e-9):
        raise ValueError(f"crop must be fractions of the frame inside it, got {crop}")
    if (x, y, w, h) == (0, 0, 1, 1):
        return None
    return f"crop=trunc(iw*{w:.4f}/2)*2:trunc(ih*{h:.4f}/2)*2:trunc(iw*{x:.4f}):trunc(ih*{y:.4f})"


def media_duration(path: str) -> float | None:
    result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                            capture_output=True, text=True)
    try:
        return float(result.stdout.strip())
    except ValueError:
        return None


def has_audio(path: str) -> bool:
    result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", path],
                            capture_output=True, text=True)
    return bool(result.stdout.strip())


def waveform_png(src: str, dest: str) -> str:
    """A wide waveform picture of an audio file, drawn on the timeline's soundtrack row."""
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-filter_complex",
                             "aformat=channel_layouts=mono,showwavespic=s=1600x90:colors=#a78bfa", "-frames:v", "1", dest],
                            capture_output=True, text=True)
    if result.returncode != 0 or not Path(dest).exists():
        raise RuntimeError(f"ffmpeg waveform failed: {result.stderr[-500:]}")
    return dest


def mix_soundtrack(src: str, tracks: list[dict], dest: str) -> str:
    """The joined film with soundtrack files mixed under its own sound: each track delayed to its `start` (seconds into
    the film) at its `volume`; the film keeps its length (a track running past the end is cut)."""
    duration = media_duration(src) or 0
    inputs, chains, labels = ["-i", src], [], []
    for i, track in enumerate(tracks, start=1):
        inputs += ["-i", track["path"]]
        delay = int(max(0.0, float(track.get("start") or 0)) * 1000)
        chains.append(f"[{i}:a]volume={float(track.get('volume', 1.0)):.3f},adelay={delay}:all=1[t{i}]")
        labels.append(f"[t{i}]")
    own = ["[0:a]"] if has_audio(src) else []
    mix = f"{''.join(own + labels)}amix=inputs={len(own) + len(labels)}:duration=longest:dropout_transition=0:normalize=0[aout]"
    cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(chains + [mix]),
           "-map", "0:v", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{duration:.3f}", dest]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not Path(dest).exists():
        raise RuntimeError(f"ffmpeg soundtrack mix failed: {result.stderr[-800:]}")
    return dest


def trim_media(src: str, dest: str, start: float, end: float) -> str:
    """Cuts [start, end] seconds of a video or audio file into `dest` (re-encoded, so the cut is frame-exact; the
    container follows dest's extension) and returns it. H3 takes 2-15 s per reference, so other lengths are refused."""
    if start < 0 or end <= start:
        raise ValueError(f"the end ({end}) must come after the start ({start})")
    length = end - start
    if length < 2 or length > 15:
        raise ValueError(f"a reference must be 2-15 s long for H3, this cut is {length:.2f} s")
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-i", src, "-t", f"{length:.3f}"]
    if Path(dest).suffix.lower() in (".mp4", ".mov", ".mkv", ".webm"):
        cmd += ["-c:v", "libx264", "-crf", "16", "-preset", "fast", "-pix_fmt", "yuv420p", "-c:a", "aac"]
    result = subprocess.run(cmd + [dest], capture_output=True, text=True)
    if result.returncode != 0 or not Path(dest).exists():
        raise RuntimeError(f"ffmpeg trim failed: {result.stderr[-500:]}")
    return dest


def frame_at(src: str, dest: str, at: str | float = "end", crop: list[float] | None = None) -> str:
    """Saves one frame of `src` to `dest` and returns it: its first frame ("start"), its last ("end"), or the one at `at`
    seconds; cropped to `crop` (fractions [x, y, w, h]) when given."""
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    vf = crop_filter(crop)
    if at == "end":
        # Decode the last moment and keep overwriting one file: what is left is the last frame.
        seek, last = ["-sseof", "-0.2"], ["-update", "1"]
    elif at == "start":
        seek, last = [], ["-frames:v", "1"]
    else:
        seconds = float(at)
        if seconds < 0:
            raise ValueError(f"a frame time cannot be negative, got {at}")
        seek, last = ["-ss", f"{seconds:.3f}"], ["-frames:v", "1"]
    cmd = [scenes.ffmpeg_exe(), "-y", "-loglevel", "error", *seek, "-i", str(src), *(["-vf", vf] if vf else []), *last, str(dest)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not Path(dest).exists():
        raise RuntimeError(f"could not take the frame at {at} of {src}: {result.stderr[-400:]}")
    return str(dest)


def last_frame(src: str, dest: str, crop: list[float] | None = None) -> str:
    """Saves the last frame of `src` (cropped to `crop`, fractions [x, y, w, h], when given) to `dest` and returns it."""
    return frame_at(src, dest, "end", crop)


def lead_in_seconds(keep_frames: int | None, previous_seconds: float, fps: int = FPS) -> float:
    """How much of a continuation clip is inherited from the previous clip: the context frames it was given, or all of the
    previous clip when it was continued whole."""
    return keep_frames / fps if keep_frames else previous_seconds


def start_offset_seconds(clip: dict[str, Any], previous_seconds: float, fps: int = FPS) -> float:
    """Where the part of a clip's file that belongs to the video starts: after what it inherited from the previous clip (when it
    continues one) and after the opening frames the user trimmed off (`trim_start_frames`)."""
    inherited = lead_in_seconds(clip.get("continuation_keep_frames"), previous_seconds, fps) if clip.get("continue_from_previous") else 0.0
    return inherited + int(clip.get("trim_start_frames") or 0) / fps


def own_segment(src: str, dest: str, start_seconds: float) -> bool:
    """Writes the part of `src` after the first `start_seconds` (re-encoded, so the cut is frame accurate)."""
    r = subprocess.run([scenes.ffmpeg_exe(), "-v", "error", "-y", "-ss", f"{start_seconds:.4f}", "-i", str(src), "-c:v", "libx264", "-crf", "14",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", str(dest)], capture_output=True, text=True)
    return r.returncode == 0 and Path(dest).exists()


def segments_to_join(clips: list[dict[str, Any]]) -> tuple[list[str], bool]:
    """The files that make the whole video, in order, and whether any of them is a trimmed part (so the join must re-encode).
    A continuation of the WHOLE previous clip already contains that clip, so the clip before it is skipped; one given only
    context frames holds just those, so the clip before it stays and only the new part (its own segment) is added."""
    done = {c["order"]: c for c in clips if c.get("status") == "done" and c.get("output_path")}
    paths: list[str] = []
    mixed = False
    for order in sorted(done):
        clip = done[order]
        nxt = done.get(order + 1)
        if (nxt and nxt.get("continue_from_previous") and not nxt.get("continue_from_clip_id")
                and not nxt.get("continuation_keep_frames") and not nxt.get("trim_start_frames")):
            continue
        trimmed = bool(clip.get("trim_start_frames"))
        if (trimmed or (clip.get("continue_from_previous") and clip.get("continuation_keep_frames"))) and clip.get("own_segment_path"):
            paths.append(clip["own_segment_path"])
            mixed = True
        else:
            paths.append(clip["output_path"])
    return paths, mixed


def video_info(path: str | None) -> dict[str, Any] | None:
    """Frame count, size and fps of a video file, or None when it is missing or unreadable."""
    if not path or not Path(path).exists():
        return None
    cap = cv2.VideoCapture(str(path))
    try:
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        width, height = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = float(cap.get(cv2.CAP_PROP_FPS))
    finally:
        cap.release()
    if not frames or not width:
        return None
    return {"frames": frames, "width": width, "height": height, "fps": round(fps, 3)}
