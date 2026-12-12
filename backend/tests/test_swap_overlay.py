"""Burned-in overlay removal: automatic detection, the cleaning graph, and merging only the boxes back over the original frames.
Run: python -m backend.tests.test_swap_overlay"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np

from backend.swap import overlay, overlay_clean, scenes

W, H, N = 160, 90, 40
BOX = (12, 8, 70, 30)  # x1, y1, x2, y2 of the fake logo


def _frame(i: int, logo: bool, rng: np.random.Generator) -> np.ndarray:
    # a picture that changes a lot from frame to frame: moving gradient plus noise
    xs = (np.arange(W)[None, :] * 3 + i * 17) % 256
    ys = (np.arange(H)[:, None] * 5 + i * 11) % 256
    img = np.stack([xs + 0 * ys, ys + 0 * xs, (xs + ys) // 2], axis=-1).astype(np.uint8)
    img = np.clip(img.astype(np.int16) + rng.integers(-20, 20, img.shape), 0, 255).astype(np.uint8)
    if logo:
        x1, y1, x2, y2 = BOX
        cv2.rectangle(img, (x1, y1), (x2, y2), (230, 200, 20), -1)
        cv2.putText(img, "LOGO", (x1 + 4, y2 - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
    return img


def _video(path: Path, logo: bool) -> str:
    rng = np.random.default_rng(1)
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 24, (W, H))
    for i in range(N):
        w.write(_frame(i, logo, rng))
    w.release()
    return str(path)


def test_a_static_logo_over_a_moving_picture_is_found():
    with tempfile.TemporaryDirectory() as d:
        r = overlay.detect(_video(Path(d) / "a.mp4", True))
    assert r["status"] == "found" and len(r["boxes"]) == 1, r
    x1, y1, x2, y2 = r["boxes"][0]
    assert x1 <= BOX[0] + 3 and y1 <= BOX[1] + 3 and x2 >= BOX[2] - 3 and y2 >= BOX[3] - 3  # it covers the logo
    assert x2 - x1 < W * 0.6 and y2 - y1 < H * 0.6  # and is not the whole frame


def test_a_video_without_an_overlay_finds_nothing():
    with tempfile.TemporaryDirectory() as d:
        assert overlay.detect(_video(Path(d) / "b.mp4", False))["boxes"] == []


def test_a_still_picture_is_not_mistaken_for_an_overlay():
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "still.mp4"
        w = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"mp4v"), 24, (W, H))
        img = _frame(0, True, np.random.default_rng(1))
        for _ in range(N):
            w.write(img)
        w.release()
        r = overlay.detect(str(p))
    assert r["boxes"] == [] and "barely moves" in r["reason"]


def test_composite_replaces_only_the_boxes_and_keeps_size_and_frames():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        src = _video(d / "src.mp4", True)
        # a "cleaned render" at another size: flat grey where the logo was
        cw, ch = 192, 108
        w = cv2.VideoWriter(str(d / "clean.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 24, (cw, ch))
        for _ in range(N):
            w.write(np.full((ch, cw, 3), 128, np.uint8))
        w.release()
        out = overlay_clean.composite(src, str(d / "clean.mp4"), [list(BOX)], d / "out.mp4")
        assert scenes.count_frames(str(out)) == N
        cap = cv2.VideoCapture(str(out))
        assert (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))) == (W, H)
        cap.set(cv2.CAP_PROP_POS_FRAMES, 10)
        _, got = cap.read()
        cap.release()
        cap = cv2.VideoCapture(src)
        cap.set(cv2.CAP_PROP_POS_FRAMES, 10)
        _, orig = cap.read()
        cap.release()
    x1, y1, x2, y2 = BOX
    inside = got[y1 + 4:y2 - 4, x1 + 4:x2 - 4].astype(float)
    assert abs(inside.mean() - 128) < 12  # the logo area now shows the cleaned render
    far = (slice(60, 85), slice(100, 150))  # well away from the box
    assert np.abs(got[far].astype(float) - orig[far].astype(float)).mean() < 14  # untouched (only the re-encode differs)


def test_fast_clean_fills_the_box_and_keeps_size_and_frames():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        src = _video(d / "src.mp4", True)
        out = overlay_clean.fast_clean(src, [list(BOX)], d / "out.mp4")
        assert scenes.count_frames(str(out)) == N
        cap = cv2.VideoCapture(str(out))
        assert (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))) == (W, H)
        cap.set(cv2.CAP_PROP_POS_FRAMES, 10)
        _, got = cap.read()
        cap.release()
    x1, y1, x2, y2 = BOX
    inside = got[y1 + 3:y2 - 3, x1 + 3:x2 - 3].astype(float)
    # the logo was bright yellow-ish (230, 200, 20 in RGB) with white letters: that colour is gone from the box
    assert not ((inside[..., 1] > 190) & (inside[..., 0] < 60)).any()


def test_cleaning_graph_has_a_fixed_mask_the_turbo_only_and_no_dangling_links():
    g = overlay_clean.build_graph(video_name="v.mp4", ref_name="r.png", mask_name="m.png", quality="final", seed=5, prefix="x/y")
    assert g["adapter"]["inputs"]["strength_model"] == 0.0
    assert g["expand_mask"]["inputs"]["masks"] == ["overlay_mask", 0]
    assert "detect" not in g and "subject" not in g  # no SAM chain: the mask is the boxes
    assert g["overlay_mask_img"]["inputs"]["image"] == "m.png"


def test_black_bars_are_found_and_a_full_frame_has_none():
    from backend.swap import letterbox

    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        rng = np.random.default_rng(2)
        wv = cv2.VideoWriter(str(d / "bars.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 24, (160, 288))
        for i in range(30):
            canvas = np.zeros((288, 160, 3), np.uint8)
            canvas[100:190, :] = _frame(i, False, rng)[:90, :160]  # a 160x90 picture in the middle of a 160x288 file
            wv.write(canvas)
        wv.release()
        box = letterbox.detect(str(d / "bars.mp4"))
        assert box is not None and box[0] == 160 and 84 <= box[1] <= 92 and 96 <= box[3] <= 104, box
        out = letterbox.crop(str(d / "bars.mp4"), d / "cropped.mp4", box)
        cap = cv2.VideoCapture(str(out))
        assert (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))) == (box[0], box[1])
        cap.release()
        assert letterbox.detect(_video(d / "full.mp4", False)) is None


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"ok    {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {name}: {type(exc).__name__}: {exc}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    raise SystemExit(1 if failed else 0)
