"""Person masks for one frame.

A person is selected by a box the user drew (SAM 2.1 through ultralytics, in its own process so its GPU memory is released when it ends,
the same way swap/track.py runs) or by a text (SAM 3.1 inside ComfyUI, the masked swap's first-frame detection)."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from ..swap import track

REPO = Path(__file__).resolve().parents[2]


class SegmentError(RuntimeError):
    pass


def masks_from_boxes(image: Path, boxes: list[list[float]], model: str = track.DEFAULT_MODEL, timeout: float = 600) -> list[np.ndarray]:
    """One bool [h, w] mask per box (x1, y1, x2, y2 in the image's pixels)."""
    if not boxes:
        return []
    track.MODEL_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "masks.npz"
        spec = ";".join(",".join(f"{v:.1f}" for v in b) for b in boxes)
        env = {**__import__("os").environ, "PYTHONPATH": str(REPO)}
        r = subprocess.run([sys.executable, "-m", "backend.remake.segment", str(image), spec, str(out), model], cwd=str(track.MODEL_DIR), env=env,
                           capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0 or not out.is_file():
            raise SegmentError(f"the segmenter failed: {(r.stderr or r.stdout)[-500:]}")
        with np.load(out) as data:
            shape = tuple(int(v) for v in data["shape"])
            bits = np.unpackbits(data["bits"], axis=1)[:, : shape[1] * shape[2]]
            return [bits[i].reshape(shape[1:]).astype(bool) for i in range(shape[0])]


def masks_from_text(client: Any, image: Path, people: list[dict[str, Any]], tag: str) -> list[np.ndarray]:
    """SAM 3.1 (ComfyUI) on one still: each person's text selects one person (`select`: largest / leftmost / rightmost / index).
    Returns bool masks at the image's size."""
    from ..swap import masked

    clip = image.with_suffix(".sam.mp4")
    from . import media
    media.run(["-loop", "1", "-i", str(image), "-t", "1", "-r", "24", "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)])
    img = cv2.imdecode(np.fromfile(str(image), np.uint8), 1)
    h, w = img.shape[:2]
    g = masked.build_mask_graph(video_name=client.upload(str(clip)),
                                people=[{"sam_text": (p.get("text") or "person").strip(), "select": p.get("select") or "largest",
                                         "index": p.get("index") or 0} for p in people],
                                quality="preview", prefix=f"h3studio/remake_{tag}")
    try:
        history = client.wait(client.queue(g))
    except Exception as exc:  # noqa: BLE001 - SAM raises when a text finds nobody
        raise SegmentError(f"SAM could not find everyone ({str(exc)[:160]}). Describe each person differently, or draw a box.") from exc
    finally:
        clip.unlink(missing_ok=True)
    out: list[np.ndarray] = []
    for k in range(len(people)):
        node = "mask_save" if k == 0 else f"mask_save_p{k}"
        f = (((history.get("outputs") or {}).get(node) or {}).get("images") or [None])[0]
        if not f:
            raise SegmentError(f"SAM returned no mask for person {k + 1}")
        m = cv2.imdecode(np.frombuffer(client.view(f["filename"], f.get("subfolder", ""), f.get("type", "output")), np.uint8), 0)
        out.append(cv2.resize(m, (w, h), interpolation=cv2.INTER_NEAREST) > 127)
    return out


def overlay(image: Path, masks: list[np.ndarray], dest: Path) -> None:
    """The frame with each mask tinted and outlined (red, green, blue, yellow...), for the user to check before editing."""
    colors = [(0, 0, 255), (0, 255, 0), (255, 128, 0), (0, 255, 255)]
    img = cv2.imdecode(np.fromfile(str(image), np.uint8), 1).astype(np.float32)
    for i, m in enumerate(masks):
        col = colors[i % len(colors)]
        img[m] = img[m] * 0.5 + np.array(col, np.float32) * 0.5
        contours, _ = cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        out = img.astype(np.uint8)
        cv2.drawContours(out, contours, -1, col, 3)
        img = out.astype(np.float32)
    cv2.imencode(".jpg", img.astype(np.uint8))[1].tofile(str(dest))


def composite(base: np.ndarray, edit: np.ndarray, mask: np.ndarray, grow: int = 15, feather: int = 5) -> np.ndarray:
    """Paste `edit` over `base` only inside the mask (grown a little, with a soft edge), so the rest of the frame stays exactly as it was."""
    m = cv2.dilate(mask.astype(np.uint8) * 255, np.ones((grow, grow), np.uint8))
    m = cv2.GaussianBlur(m, (0, 0), feather).astype(np.float32)[..., None] / 255
    return (base * (1 - m) + edit * m).astype(np.uint8)


def _main(argv: list[str]) -> None:
    image, spec, dest, model = argv[0], argv[1], Path(argv[2]), argv[3]
    boxes = [[float(v) for v in part.split(",")] for part in spec.split(";") if part]
    from ultralytics import SAM

    predictor = SAM(model)
    masks = []
    for box in boxes:
        r = predictor(image, bboxes=[box], verbose=False)[0]
        if r.masks is None or len(r.masks.data) == 0:
            raise SystemExit(f"no mask for box {box}")
        masks.append(r.masks.data[0].cpu().numpy().astype(bool))
    arr = np.stack(masks)
    np.savez(dest, shape=np.array(arr.shape), bits=np.packbits(arr.reshape(arr.shape[0], -1), axis=1))


if __name__ == "__main__":
    _main(sys.argv[1:])
