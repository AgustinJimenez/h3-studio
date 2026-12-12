"""Find burned-in overlays (watermark, logo, clock, banner) in a video without any input from the user.

A burned-in overlay is the same pixels in every frame while the picture behind it changes. So: sample frames across the clip, look at
how much each pixel varies in time, and keep the pixels that barely vary while the clip as a whole does, and that have local detail
(edges), so that a plain static wall or sky is not taken for one. The surviving pixels are grouped into boxes.

Limits, on purpose: a clip that is nearly still everywhere (a locked-off shot) has no moving picture to separate the overlay from, and
a static camera pointed at a flat wall gives nothing to find; both return no boxes. The caller shows the result (boxes drawn on a frame)
before anything is redrawn, so a wrong box is seen, not silently used.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np

MAX_SAMPLES = 80  # frames read across the clip
MIN_SAMPLES = 12
WORK_WIDTH = 640  # detection runs on a downscaled copy, boxes are mapped back
STATIC_STD = 6.0  # a pixel whose value moves less than this (0-255, over time) counts as static
MOVING_STD = 14.0  # ...but only if the picture as a whole moves more than this
MIN_AREA_FRAC = 0.0004  # ignore specks smaller than this share of the frame
MAX_AREA_FRAC = 0.35  # an "overlay" covering a third of the frame is a still shot, not a logo
PAD_FRAC = 0.012  # grow each box by this share of the frame width


def _sample(video: str) -> tuple[np.ndarray, tuple[int, int]]:
    cap = cv2.VideoCapture(video)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    width, height = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if total <= 0 or width <= 0:
        raise ValueError(f"could not read {video}")
    step = max(1, total // MAX_SAMPLES)
    scale = min(1.0, WORK_WIDTH / width)
    frames = []
    for i in range(0, total, step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, frame = cap.read()
        if not ok:
            continue
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if scale < 1.0:
            gray = cv2.resize(gray, (int(width * scale), int(height * scale)), interpolation=cv2.INTER_AREA)
        frames.append(gray)
    cap.release()
    if len(frames) < MIN_SAMPLES:
        raise ValueError("too few frames to look for an overlay")
    return np.stack(frames).astype(np.float32), (width, height)


def detect(video: str) -> dict[str, Any]:
    """Boxes [x1, y1, x2, y2] in source pixels, plus how sure the detection is ("none" | "found") and the motion measured."""
    stack, (width, height) = _sample(video)
    h, w = stack.shape[1:]
    std = stack.std(axis=0)
    motion = float(np.median(std))
    if motion < MOVING_STD:
        return {"status": "none", "reason": "the picture barely moves, so a static overlay cannot be told apart from the scene", "boxes": [],
                "motion": round(motion, 1)}
    static = std < STATIC_STD
    # a static overlay has structure: edges that stay at the same place in the median frame (a flat static sky does not)
    median = np.median(stack, axis=0).astype(np.uint8)
    edges = cv2.Canny(median, 60, 160)
    edges = cv2.dilate(edges, np.ones((5, 5), np.uint8))
    cand = (static & (edges > 0)).astype(np.uint8)
    cand = cv2.morphologyEx(cand, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))  # letters and a logo mark join into one block
    cand = cv2.dilate(cand, np.ones((7, 7), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(cand, connectivity=8)
    boxes = []
    pad = max(2, int(PAD_FRAC * w))
    for i in range(1, count):
        x, y, bw, bh, area = stats[i]
        share = (bw * bh) / float(w * h)
        if share < MIN_AREA_FRAC or share > MAX_AREA_FRAC:
            continue
        # inside a real overlay's box a good part is static (letters have gaps where the picture shows through); the rest of the frame
        # is almost never static, so even a quarter is a strong signal
        if static[y:y + bh, x:x + bw].mean() < 0.2:
            continue
        x1, y1 = max(0, x - pad), max(0, y - pad)
        x2, y2 = min(w, x + bw + pad), min(h, y + bh + pad)
        boxes.append([x1, y1, x2, y2])
    boxes = _merge(boxes)
    sx, sy = width / w, height / h
    out = [[int(b[0] * sx), int(b[1] * sy), int(b[2] * sx), int(b[3] * sy)] for b in boxes]
    return {"status": "found" if out else "none", "reason": "" if out else "no static detail found", "boxes": out, "motion": round(motion, 1)}


def _merge(boxes: list[list[int]]) -> list[list[int]]:
    """Boxes that touch or overlap become one (a logo and the line of text beside it)."""
    boxes = [b[:] for b in boxes]
    changed = True
    while changed:
        changed = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
                    boxes[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del boxes[j]
                    changed = True
                    break
            if changed:
                break
    return boxes


def draw(video: str, boxes: list[list[int]], dest: Path, frame: int = 0) -> Path:
    """One frame of the video with the boxes drawn on it, for the user to confirm."""
    cap = cv2.VideoCapture(video)
    cap.set(cv2.CAP_PROP_POS_FRAMES, frame)
    ok, img = cap.read()
    cap.release()
    if not ok:
        raise ValueError("could not read a frame")
    for x1, y1, x2, y2 in boxes:
        cv2.rectangle(img, (x1, y1), (x2, y2), (0, 0, 255), 3)
    cv2.imwrite(str(dest), img)
    return dest


def mask_image(size: tuple[int, int], boxes: list[list[int]], dest: Path) -> Path:
    """The white-on-black mask the redraw uses."""
    mask = np.zeros((size[1], size[0], 3), np.uint8)
    for x1, y1, x2, y2 in boxes:
        mask[y1:y2, x1:x2] = 255
    cv2.imwrite(str(dest), mask)
    return dest
