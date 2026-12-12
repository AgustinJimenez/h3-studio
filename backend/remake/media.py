"""ffmpeg / OpenCV helpers for Remake: a 24 fps working copy, single frames, clip slices on the H3 frame grid, muxing."""

from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..swap import scenes

FPS = 24
MIN_CLIP = 90  # Viggle Remake windows are 90 to 345 frames
WINDOW_MAX = 345
LONG_WINDOW = 158  # the window size that handled a 413-frame, 3-window run


def ffmpeg() -> str:
    return scenes.ffmpeg_exe()


def run(args: list[str]) -> None:
    r = subprocess.run([ffmpeg(), "-v", "error", "-y", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {r.stderr[-400:]}")


def probe(path: str) -> dict[str, Any]:
    cap = cv2.VideoCapture(str(path))
    info = {"width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            "fps": float(cap.get(cv2.CAP_PROP_FPS) or 0), "frames": int(cap.get(cv2.CAP_PROP_FRAME_COUNT))}
    cap.release()
    r = subprocess.run([ffmpeg(), "-i", str(path)], capture_output=True, text=True)  # ffmpeg lists the streams on stderr
    info["has_audio"] = "Audio:" in r.stderr
    return info


def size_for(width: int, height: int, pixels: int) -> tuple[int, int]:
    """Largest width x height (both multiples of 32) with the source's aspect ratio and at most `pixels` pixels."""
    scale = math.sqrt(pixels / float(width * height))
    w, h = max(32, int(width * scale) // 32 * 32), max(32, int(height * scale) // 32 * 32)
    while w * h > pixels and (w > 32 or h > 32):
        if w >= h:
            w -= 32
        else:
            h -= 32
    return w, h


def work_copy(src: str, dest: str, width: int, height: int) -> int:
    """The source as a 24 fps copy at width x height (no audio); every frame number in Remake counts this copy's frames."""
    run(["-i", str(src), "-vf", f"fps={FPS},scale={width}:{height}:flags=lanczos", "-an", "-c:v", "libx264", "-crf", "14",
         "-pix_fmt", "yuv420p", str(dest)])
    return scenes.count_frames(str(dest))


def preview_copy(src: str, dest: str, width: int = 640) -> None:
    """A small H.264 copy with audio for the browser; the same 24 fps conversion, so its frame numbers match the work copy."""
    run(["-i", str(src), "-vf", f"fps={FPS},scale={width}:-2", "-c:v", "libx264", "-crf", "24", "-pix_fmt", "yuv420p", "-c:a", "aac", str(dest)])


def extract_frame(video: str, index: int, dest: str) -> tuple[int, int]:
    cap = cv2.VideoCapture(str(video))
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(index))
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise RuntimeError(f"could not read frame {index} of {video}")
    cv2.imencode(".png", frame)[1].tofile(str(dest))
    return frame.shape[1], frame.shape[0]


def extract_frame_hq(original: str, index: int, dest: str, width: int, height: int) -> None:
    """Frame `index` of the original as seen through the same 24 fps conversion as the work copy, scaled to width x height (for editing)."""
    run(["-i", str(original), "-vf", f"fps={FPS},select=eq(n\\,{int(index)}),scale={width}:{height}:flags=lanczos", "-frames:v", "1", "-vsync", "0", str(dest)])


def padded_length(n: int) -> int:
    """Frames to ask Viggle for when a clip has n real frames: on the 17k+5 grid and never below one window (90)."""
    return max(MIN_CLIP, scenes.grid_length(int(n)))


def window_for(length: int) -> int:
    """sliding_window_size for a clip of `length` frames (already on the grid): one window up to 345, else 158-frame windows."""
    return int(length) if length <= WINDOW_MAX else LONG_WINDOW


def cut_padded(work: str, dest: str, start: int, count: int, length: int) -> int:
    """Frames start..start+count-1 of the work copy, the last one held until the clip has `length` frames; returns the real count."""
    available = scenes.count_frames(str(work))
    count = max(1, min(count, available - start))
    raw = Path(dest).with_suffix(".raw.mp4")
    scenes.cut_frames(str(work), str(raw), start, count)
    if length > count:
        run(["-i", str(raw), "-vf", f"tpad=stop_mode=clone:stop={length - count}", "-an", "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", str(dest)])
        raw.unlink(missing_ok=True)
    else:
        raw.replace(dest)
    return count


def slice_audio(original: str, dest: str, start: int, count: int) -> bool:
    """The source audio for frames start..start+count-1 as aac; False when the source has none."""
    if not probe(original)["has_audio"]:
        return False
    run(["-ss", f"{start / FPS:.3f}", "-t", f"{count / FPS:.3f}", "-i", str(original), "-vn", "-c:a", "aac", str(dest)])
    return True


def mux(video: str, audio: str | None, dest: str, frames: int) -> None:
    if audio:
        # the audio is padded with silence so that aac's frame size never makes it end before the last video frame; the output length is then
        # fixed by -t (apad is endless, and -shortest never ends when the video has no frames)
        run(["-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", "apad", "-c:a", "aac", "-frames:v", str(frames),
             "-t", f"{frames / FPS:.4f}", str(dest)])
    else:
        run(["-i", str(video), "-c", "copy", "-frames:v", str(frames), str(dest)])


def timestamp(frame_in_clip: int) -> str:
    """MM:SS.mmm for a 0-based frame of a 24 fps clip (the form H3 prompts use)."""
    t = frame_in_clip / FPS
    return f"{int(t // 60):02d}:{t % 60:06.3f}"


def resize_png(src: str, dest: str, width: int, height: int) -> None:
    img = cv2.imdecode(np.fromfile(str(src), np.uint8), 1)
    interp = cv2.INTER_LANCZOS4 if width > img.shape[1] else cv2.INTER_AREA
    img = cv2.resize(img, (width, height), interpolation=interp)
    cv2.imencode(".png", img)[1].tofile(str(dest))
