"""Manual-seed person tracking for the masked swap ("track" on a scene person).

SAM 3.1's text prompt only works on a scene's FIRST frame, so it cannot pick up someone who walks in later, an arm at the frame edge or a
person who is blurred when the scene starts. Here a box drawn on ANY frame of the scene seeds SAM 2.1 (ultralytics), which tracks forward and
backward from that frame, so a person can be covered from the first frame they show any part of themselves to the last.

The tracker runs in its own process (`python -m backend.swap.track`), so its GPU memory is released when it ends and ComfyUI's models are not
disturbed. Tested 2026-10-31 on the "reel" project: arms entering at the frame edge, a person entering from the edge after a whip pan, an arm
and a face entering after a whip pan; all three were tracked from the first frame they show anything.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np

REPO = Path(__file__).resolve().parents[2]
MODEL_DIR = Path(__file__).resolve().parents[1] / "data" / "models"  # ultralytics downloads the weights here on first use
DEFAULT_MODEL = "sam2.1_l.pt"
MODELS = ("sam2.1_t.pt", "sam2.1_s.pt", "sam2.1_b.pt", "sam2.1_l.pt")
FPS = 24


class TrackError(RuntimeError):
    pass


def clip_frame(src_frame: int, scene_start_src: int, fps_src: float, frames: int) -> int:
    """A source-video frame number as a frame of the scene's 24 fps clip (clamped to the clip)."""
    return max(0, min(frames - 1, round((int(src_frame) - int(scene_start_src)) * FPS / float(fps_src))))


def scale_box(box: list[float], from_size: tuple[int, int], to_size: tuple[int, int]) -> list[float]:
    """A box in the source video's pixels as a box in the clip's pixels (equal sizes leave it alone)."""
    sx, sy = to_size[0] / from_size[0], to_size[1] / from_size[1]
    return [box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy]


def merge_directions(forward: list[np.ndarray | None], backward: list[np.ndarray | None], count: int, seed: int, shape: tuple[int, int]) -> np.ndarray:
    """Masks for every frame of the clip. forward[0] is the seed frame and forward[i] is frame seed+i; backward[0] is the seed frame
    again and backward[i] is frame seed-i. Frames the tracker gave nothing for stay empty."""
    out = np.zeros((count, *shape), dtype=bool)
    for i, m in enumerate(forward):
        if 0 <= seed + i < count and m is not None:
            out[seed + i] = m
    for i, m in enumerate(backward):
        if i and 0 <= seed - i < count and m is not None:
            out[seed - i] = m
    return out


def cut_after(masks: np.ndarray, last_frame: int) -> np.ndarray:
    """The tracker follows a box through the whole scene; when the thing only exists for the first frames (a flying jacket that leaves
    the picture) it drifts onto something else afterwards. Everything after `last_frame` (a clip frame) is blank."""
    out = masks.copy()
    out[max(0, int(last_frame)) + 1:] = False
    return out


def pad_masks(masks: np.ndarray) -> np.ndarray:
    """Hold the last mask up to the H3 frame grid (5 + 17k), as the Relay prepare node holds the last video frame."""
    n = len(masks)
    length = 5 + 17 * max(0, (n - 5 + 16) // 17)
    if length > n:
        masks = np.concatenate([masks, np.repeat(masks[-1:], length - n, axis=0)])
    return masks


def write_mask_video(masks: np.ndarray, dest: Path, ffmpeg: str) -> int:
    """A lossless black/white 24 fps mp4 of the masks, padded to the H3 grid; returns its frame count."""
    masks = pad_masks(masks)
    h, w = masks.shape[1:]
    enc = subprocess.Popen([ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-",
                            "-an", "-c:v", "libx264", "-crf", "0", "-preset", "ultrafast", "-pix_fmt", "yuv444p", str(dest)],
                           stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    for m in masks:
        enc.stdin.write((m.astype(np.uint8) * 255).tobytes())
    enc.stdin.close()
    err = enc.stderr.read().decode(errors="replace")
    if enc.wait() != 0:
        raise TrackError(f"ffmpeg could not write the mask video: {err[-300:]}")
    return len(masks)


def track_masks(clip: Path, seed: int, box: list[float], *, ref_size: tuple[int, int] | None = None, model: str = DEFAULT_MODEL,
                timeout: float = 1200) -> np.ndarray:
    """Runs the tracker in its own process on the scene's 24 fps clip: seed = frame of the CLIP (see clip_frame), box = x1,y1,x2,y2 in the
    source video's pixels. Returns bool masks [frames, height, width]."""
    import cv2

    if model not in MODELS:
        raise TrackError(f"unknown tracker model {model!r}")
    cap = cv2.VideoCapture(str(clip))
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()
    if ref_size and tuple(ref_size) != (w, h):
        box = scale_box(box, tuple(ref_size), (w, h))
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    out = Path(clip).with_suffix(".track.npz")
    env = {**__import__("os").environ, "PYTHONPATH": str(REPO)}
    r = subprocess.run([sys.executable, "-m", "backend.swap.track", str(clip), str(int(seed)), ",".join(f"{v:.1f}" for v in box), str(out), model],
                       cwd=str(MODEL_DIR), env=env, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0 or not out.is_file():
        raise TrackError(f"the tracker failed: {(r.stderr or r.stdout)[-600:]}")
    with np.load(out) as data:  # closed before the delete: Windows will not remove a file that is still open
        shape = tuple(int(v) for v in data["shape"])
        masks = np.unpackbits(data["bits"], axis=1)[:, : int(np.prod(shape[1:]))].reshape(shape).astype(bool)
    out.unlink(missing_ok=True)
    return masks


# ----- the process that does the tracking -----

def _segment(clip: Path, a: int, b: int, reverse: bool, dest: Path) -> None:
    from . import scenes

    vf = f"select='between(n\\,{a}\\,{b})',setpts=N/{FPS}/TB" + (",reverse" if reverse else "")
    r = subprocess.run([scenes.ffmpeg_exe(), "-v", "error", "-y", "-i", str(clip), "-vf", vf, "-an", "-r", str(FPS), "-c:v", "libx264", "-crf", "10",
                        "-pix_fmt", "yuv420p", str(dest)], capture_output=True, text=True)
    if r.returncode != 0:
        raise TrackError(f"ffmpeg failed cutting the tracking segment: {r.stderr[-300:]}")


def _run_predictor(video: Path, box: list[float], model: str) -> list[np.ndarray | None]:
    from ultralytics.models.sam import SAM2VideoPredictor

    predictor = SAM2VideoPredictor(overrides=dict(conf=0.25, task="segment", mode="predict", imgsz=1024, model=model, save=False, verbose=False))
    out: list[np.ndarray | None] = []
    for r in predictor(source=str(video), bboxes=[list(box)], labels=[1], stream=True):
        out.append(None if r.masks is None or len(r.masks.data) == 0 else r.masks.data[0].cpu().numpy().astype(bool))
    return out


def _main(argv: list[str]) -> None:
    import cv2

    clip, seed, box, dest, model = Path(argv[0]), int(argv[1]), [float(v) for v in argv[2].split(",")], Path(argv[3]), argv[4]
    cap = cv2.VideoCapture(str(clip))
    count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    h, w = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)), int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    cap.release()
    seed = max(0, min(count - 1, seed))
    tmp = dest.with_suffix(".seg")
    tmp.mkdir(exist_ok=True)
    results: dict[str, list[Any]] = {}
    for name, (a, b, rev) in {"forward": (seed, count - 1, False), "backward": (0, seed, True)}.items():
        seg = tmp / f"{name}.mp4"
        _segment(clip, a, b, rev, seg)
        results[name] = _run_predictor(seg, box, model)
        seg.unlink(missing_ok=True)
    tmp.rmdir()
    shape = next((m.shape for ms in results.values() for m in ms if m is not None), (h, w))
    masks = merge_directions(results["forward"], results["backward"], count, seed, shape)
    if masks.shape[1:] != (h, w):
        masks = np.stack([cv2.resize(m.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST).astype(bool) for m in masks])
    np.savez_compressed(dest, bits=np.packbits(masks.reshape(len(masks), -1), axis=1), shape=np.array(masks.shape))


if __name__ == "__main__":
    _main(sys.argv[1:])
