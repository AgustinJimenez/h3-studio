"""Remove a burned-in overlay (watermark, logo) from a swap project's source video.

Three steps, all automatic once `overlay.detect` has found the boxes:
 1. `build_graph`: the Relay masked-swap graph with a FIXED mask (white boxes) instead of SAM tracking and the swap LoRA off (Turbo only),
    the source as <Video 1> and a frame of it as <Picture 1>. Only the masked area is regenerated; the prompt says to continue what is
    around it. (Same recipe as the TV-graphics cleaning in AGENTS.md, "Removing burned-in TV graphics".)
 2. `run_clean`: runs it on ComfyUI through the app's client.
 3. `composite`: ComfyUI renders at its own size (1344x736 for a 1276x718 source) and at 24 fps. Only the boxes are taken from that render
    (scaled to the source size) and blended, with a soft edge, over the ORIGINAL frames, so everything outside the boxes stays exactly the
    original and the video keeps its size, frame count and audio.
"""

from __future__ import annotations

import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from . import masked, scenes

PROMPT = ("Clean footage of the same scene as <Video 1>, with no text, logo or graphics on screen. The scene, the camera motion and everyone in "
          "it stay exactly as in <Video 1>, the character in <Picture 1> included. Where the marked area is filled in, it shows exactly what "
          "continues around it: the same background, edges, textures and lighting. Keep every movement and the motion blur exactly as in <Video 1>.")
FEATHER_PX = 6  # soft edge between the original and the redrawn patch
EXPAND_PX = 8  # the Relay mask expansion around the boxes
MASK_NODES = ("subject", "first_frame", "detect", "select", "track", "mask", "recover")  # SAM chain, dropped for a fixed mask


class CleanError(RuntimeError):
    pass


def build_graph(*, video_name: str, ref_name: str, mask_name: str, quality: str, seed: int, prefix: str) -> dict[str, Any]:
    g = masked.build_graph(video_name=video_name, people=[{"image_name": ref_name, "sam_text": "person", "select": "largest", "index": 0}],
                           prompt=PROMPT, quality=quality, seed=seed, prefix=prefix)
    g["adapter"]["inputs"]["strength_model"] = 0.0  # nobody to swap in: Turbo only
    for name in MASK_NODES:
        g.pop(name, None)
    g["overlay_mask_img"] = {"class_type": "LoadImage", "inputs": {"image": mask_name}}
    g["prep_size"] = {"class_type": "GetImageSize", "inputs": {"image": ["prepare", 0]}}
    g["overlay_scaled"] = {"class_type": "ImageScale", "inputs": {"image": ["overlay_mask_img", 0], "upscale_method": "nearest-exact",
                                                                 "width": ["prep_size", 0], "height": ["prep_size", 1], "crop": "disabled"}}
    g["overlay_frames"] = {"class_type": "RepeatImageBatch", "inputs": {"image": ["overlay_scaled", 0], "amount": ["prepare", 5]}}
    g["overlay_mask"] = {"class_type": "ImageToMask", "inputs": {"image": ["overlay_frames", 0], "channel": "red"}}
    g["expand_mask"]["inputs"]["masks"] = ["overlay_mask", 0]
    g["expand_mask"]["inputs"]["expansion_px"] = EXPAND_PX
    dangling = [k for k, v in g.items() for x in v["inputs"].values() if isinstance(x, list) and x and isinstance(x[0], str) and x[0] not in g]
    if dangling:
        raise CleanError(f"the cleaning graph has dangling links: {dangling}")
    return g


def _frame(video: str, index: int, dest: Path) -> Path:
    cap = cv2.VideoCapture(video)
    cap.set(cv2.CAP_PROP_POS_FRAMES, index)
    ok, img = cap.read()
    cap.release()
    if not ok:
        raise CleanError("could not read a frame of the source")
    cv2.imwrite(str(dest), img)
    return dest


def _mask_png(size: tuple[int, int], boxes: list[list[int]], dest: Path) -> Path:
    mask = np.zeros((size[1], size[0], 3), np.uint8)
    for x1, y1, x2, y2 in boxes:
        mask[y1:y2, x1:x2] = 255
    cv2.imwrite(str(dest), mask)
    return dest


def run_clean(source: str, boxes: list[list[int]], out_dir: Path, client: Any, *, quality: str = "final", seed: int = 1234) -> Path:
    """The ComfyUI render of the source with the boxes redrawn. Returns the raw render (its own size and 24 fps); `composite` merges it."""
    out_dir.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(source)
    size = (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()
    ref = _frame(source, total // 2, out_dir / "overlay_ref.png")
    mask = _mask_png(size, boxes, out_dir / "overlay_mask.png")
    g = build_graph(video_name=client.upload(source), ref_name=client.upload(str(ref)), mask_name=client.upload(str(mask)), quality=quality,
                    seed=seed, prefix=f"h3studio/overlay_{uuid.uuid4().hex[:8]}")
    prompt_id = client.queue(g)
    history = client.wait(prompt_id)
    saved = history["outputs"][masked.SAVE_NODE]
    f = (saved.get("images") or saved.get("gifs") or saved.get("videos"))[0]
    raw = out_dir / "overlay_raw.mp4"
    raw.write_bytes(client.view(f["filename"], f.get("subfolder", ""), f.get("type", "output")))
    return raw


def _alpha(size: tuple[int, int], boxes: list[list[int]]) -> np.ndarray:
    w, h = size
    a = np.zeros((h, w), np.float32)
    pad = FEATHER_PX * 2  # the soft edge falls outside the detected box, so the box itself is fully replaced
    for x1, y1, x2, y2 in boxes:
        a[max(0, y1 - pad):min(h, y2 + pad), max(0, x1 - pad):min(w, x2 + pad)] = 1.0
    a = cv2.GaussianBlur(a, (0, 0), FEATHER_PX)
    return a[..., None]


def composite(original: str, cleaned: str, boxes: list[list[int]], dest: Path) -> Path:
    """Original frames with only the boxes taken from the cleaned render. Same size, frame count, fps and audio as the original."""
    cap_o = cv2.VideoCapture(original)
    cap_c = cv2.VideoCapture(cleaned)
    w, h = int(cap_o.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap_o.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap_o.get(cv2.CAP_PROP_FPS)
    n = int(cap_o.get(cv2.CAP_PROP_FRAME_COUNT))
    n_c = int(cap_c.get(cv2.CAP_PROP_FRAME_COUNT))
    fps_c = cap_c.get(cv2.CAP_PROP_FPS) or 24.0
    alpha = _alpha((w, h), boxes)
    cmd = [scenes.ffmpeg_exe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", f"{fps}", "-i", "-",
           "-i", original, "-map", "0:v", "-map", "1:a?", "-c:v", "libx264", "-crf", "12", "-preset", "medium", "-pix_fmt", "yuv420p",
           "-c:a", "copy", "-shortest", str(dest)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    current, current_idx = None, -1
    try:
        for i in range(n):
            ok, o = cap_o.read()
            if not ok:
                break
            j = min(n_c - 1, int(round(i * fps_c / fps)))  # the render is at 24 fps whatever the source's
            while current_idx < j:
                okc, frame = cap_c.read()
                if not okc:
                    break
                current, current_idx = frame, current_idx + 1
            if current is None:
                raise CleanError("the cleaned render has no frames")
            c = cv2.resize(current, (w, h), interpolation=cv2.INTER_CUBIC)
            out = (o.astype(np.float32) * (1 - alpha) + c.astype(np.float32) * alpha).clip(0, 255).astype(np.uint8)
            proc.stdin.write(out.tobytes())
    finally:
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace")
        proc.wait()
        cap_o.release()
        cap_c.release()
    if proc.returncode != 0:
        raise CleanError(f"ffmpeg failed merging the cleaned patch: {err[-400:]}")
    return dest


def fast_clean(source: str, boxes: list[list[int]], dest: Path) -> Path:
    """The cheap fix: ffmpeg's `delogo` fills each box from its surroundings (a few seconds for the whole clip, no GPU). Invisible over soft,
    out-of-focus backgrounds; thin lines that cross the box (a pole, a rail) smear a little. Same size, frames and audio as the source."""
    cap = cv2.VideoCapture(source)
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()
    filters = []
    for x1, y1, x2, y2 in boxes:
        x, y = max(1, x1 - 4), max(1, y1 - 4)  # a few px around the detected box; delogo needs the box inside the frame
        ex, ey = min(w - 2, x2 + 4), min(h - 2, y2 + 4)
        filters.append(f"delogo=x={x}:y={y}:w={ex - x}:h={ey - y}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([scenes.ffmpeg_exe(), "-v", "error", "-y", "-i", str(source), "-vf", ",".join(filters), "-map", "0:v:0", "-map", "0:a?",
                        "-c:v", "libx264", "-crf", "12", "-preset", "medium", "-pix_fmt", "yuv420p", "-c:a", "copy", str(dest)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise CleanError(f"ffmpeg failed removing the logo: {r.stderr[-300:]}")
    return dest


def clean_source(source: str, boxes: list[list[int]], work_dir: Path, client: Any, *, quality: str = "final", seed: int = 1234) -> Path:
    """The whole job: render, then merge. Returns the cleaned copy of the source (same size, frames and audio)."""
    t0 = time.time()
    raw = run_clean(source, boxes, work_dir, client, quality=quality, seed=seed)
    out = composite(source, str(raw), boxes, work_dir / f"{Path(source).stem}_clean.mp4")
    if scenes.count_frames(str(out)) != scenes.count_frames(source):
        raise CleanError("the cleaned copy has a different number of frames than the source")
    print(f"[overlay] cleaned {source} in {time.time() - t0:.0f}s")
    return out
