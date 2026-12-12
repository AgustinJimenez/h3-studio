"""Render people larger: crop + enlarge, paste back only what the swap changed."""
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np
from fastapi import HTTPException

from backend.swap import api, runner, scenes

W, H, N = 320, 240, 6
CROP = {"x": 96, "y": 64, "w": 96, "h": 80, "zoom": 3}


def _video(path: Path) -> Path:
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 24, (W, H))
    for _ in range(N):
        w.write(np.full((H, W, 3), 90, np.uint8))
    w.release()
    return path


def test_crop_clip_is_enlarged():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        out = d / "c.mp4"
        runner.crop_clip(_video(d / "s.mp4"), out, CROP)
        cap = cv2.VideoCapture(str(out))
        assert (int(cap.get(3)), int(cap.get(4))) == (288, 240)
        cap.release()


def test_paste_back_changes_only_where_the_render_differs():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        full = _video(d / "s.mp4")
        big = d / "c.mp4"
        runner.crop_clip(full, big, CROP)
        rend = d / "r.mp4"  # the "render": the enlarged crop with a bright square drawn in its middle
        cap = cv2.VideoCapture(str(big))
        wr = cv2.VideoWriter(str(rend), cv2.VideoWriter_fourcc(*"mp4v"), 24, (288, 240))
        while True:
            ok, f = cap.read()
            if not ok:
                break
            f[90:150, 100:190] = 250
            wr.write(f)
        wr.release()
        out = d / "o.mp4"
        runner.paste_back(full, big, rend, CROP, out)
        assert scenes.count_frames(str(out)) == N
        cap = cv2.VideoCapture(str(out))
        _, f = cap.read()
        cap.release()
    assert (int(cap.get(3)) if False else f.shape[:2]) == (H, W)
    assert f[0:30, 0:30].mean() < 100  # outside the box: untouched
    assert f[64 + 40, 96 + 48].mean() > 200  # inside the changed square


def test_crop_spec_validation():
    src = {"width": W, "height": H}
    assert api._crop_spec(None, src) is None
    assert api._crop_spec(CROP, src)["zoom"] == 3
    for bad in ({**CROP, "x": 300}, {**CROP, "zoom": 5}, {**CROP, "w": 10}):
        try:
            api._crop_spec(bad, src)
        except HTTPException:
            continue
        raise AssertionError(bad)


def test_follow_origins_track_the_mask_and_stay_inside():
    masks = np.zeros((10, 100, 200), bool)
    for i in range(2, 10):
        masks[i, 40:50, 20 + i * 15:30 + i * 15] = True  # a person moving right; frames 0-1 have no mask
    o = runner.follow_origins(masks, {"w": 64, "h": 64}, (200, 100))
    assert len(o) == 10 and all(0 <= x <= 136 and 0 <= y <= 36 for x, y in o)
    assert o[9][0] > o[3][0]


def test_follow_paste_uses_the_moving_window():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        full = _video(d / "s.mp4")
        crop = {"w": 96, "h": 80, "zoom": 3}
        origins = [(i * 20, 40) for i in range(N)]
        big = d / "c.mp4"
        runner.crop_clip_follow(full, big, crop, origins)
        cap = cv2.VideoCapture(str(big))
        assert (int(cap.get(3)), int(cap.get(4)), int(cap.get(7))) == (288, 240, N)
        cap.release()
        out = d / "o.mp4"
        runner.paste_back(full, big, big, crop, out, origins)  # a render identical to the crop changes nothing
        assert scenes.count_frames(str(out)) == N


def test_mask_box_scales_pads_and_handles_empty():
    m = np.zeros((100, 200), bool)
    m[40:60, 100:120] = True
    box = runner.mask_box(m, (2.0, 2.0), pad=0.0)
    assert box[0] < 210 and box[2] > 230 and box[1] < 90 and box[3] > 110
    assert runner.mask_box(np.zeros((10, 10), bool), (1.0, 1.0)) is None


def test_auto_crop_picks_zoom_and_window():
    c = runner.auto_crop(70, (1324, 696))
    assert (c["zoom"], c["w"], c["h"], c["follow"]) == (4, 320, 192, True)
    assert runner.auto_crop(35, (1324, 696))["zoom"] == 7
    assert runner.auto_crop(115, (1324, 696))["zoom"] == 3
    small = runner.auto_crop(70, (200, 150))
    assert small["w"] <= 200 and small["h"] <= 150


def test_follow_clip_can_start_late_and_paste_keeps_earlier_frames():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        full = _video(d / "s.mp4")
        crop = {"w": 96, "h": 80, "zoom": 3}
        origins = [(10, 40)] * N
        big = d / "c.mp4"
        runner.crop_clip_follow(full, big, crop, origins, first=2)
        assert scenes.count_frames(str(big)) == N - 2
        out = d / "o.mp4"
        runner.paste_back(full, big, big, crop, out, origins, 2)
        assert scenes.count_frames(str(out)) == N


def test_crop_masks_follow_cuts_and_enlarges_like_the_video():
    masks = np.zeros((6, 240, 320), bool)
    masks[:, 100:110, 150:160] = True
    crop = {"w": 96, "h": 80, "zoom": 3}
    origins = [(120, 70)] * 6
    cm = runner.crop_masks_follow(masks, origins, crop, first=2)
    assert cm.shape == (4, 240, 288)
    ys, xs = np.nonzero(cm[0])
    assert abs(xs.mean() - (155 - 120) * 3) < 6 and abs(ys.mean() - (105 - 70) * 3) < 6


def _people(*texts):
    return [({"sam_text": x}, {"name": x}) for x in texts]


def test_check_distinct_rejects_two_people_on_the_same_mask():
    a = np.zeros((40, 40), bool); a[5:30, 5:20] = True
    b = np.zeros((40, 40), bool); b[28:38, 25:35] = True
    runner.check_distinct([a, b], _people("man", "bike"))  # different people: fine
    try:
        runner.check_distinct([a, a.copy()], _people("man", "person"))
    except runner.PassError as exc:
        assert "same person" in str(exc)
    else:
        raise AssertionError("two identical masks must be rejected")
    runner.check_distinct([a, None], _people("man", "x"))  # a manual-mask person has no text mask


def test_unchanged_people_flags_only_the_person_the_render_left_alone():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        src, ren = d / "s.mp4", d / "r.mp4"
        for path, edit in ((src, False), (ren, True)):
            cmd = [scenes.ffmpeg_exe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "64x64", "-r", "24", "-i", "-",
                   "-c:v", "libx264", "-crf", "5", "-pix_fmt", "yuv420p", str(path)]
            pr = subprocess.Popen(cmd, stdin=subprocess.PIPE)
            for _ in range(6):
                f = np.full((64, 64, 3), 100, np.uint8)
                if edit:
                    f[:, :32] = 220  # only the left person changes
                pr.stdin.write(f.tobytes())
            pr.stdin.close(); pr.wait()
        left = np.zeros((64, 64), bool); left[10:50, 4:28] = True
        right = np.zeros((64, 64), bool); right[10:50, 36:60] = True
        assert runner.unchanged_people(src, ren, [left, right], _people("left", "right")) == ["right (right)"]


def test_plan_subtasks_splits_small_people_from_the_rest_and_runs_them_chained():
    seeds = {"a": {"frame": 0, "box": [10, 10, 40, 70], "height": 60.0}, "b": {"frame": 0, "box": [300, 50, 420, 300], "height": 250.0},
             "c": {"frame": 6, "box": [100, 20, 130, 80], "height": 55.0}}
    saved = (runner.first_frame_masks, runner.auto_seed, runner._render_pass, runner.masked.extract_scene_clip)
    calls = []
    try:
        runner.first_frame_masks = lambda client, clip, people, tag: [None] * len(people)
        runner.auto_seed = lambda project, scene, person, *a, **k: seeds[person["sam_text"]]
        runner.masked.extract_scene_clip = lambda project, scene, dest: 30

        def fake(project, pass_, client, *, paths, people=None, base=None, crop=None, seed_spec=None, prompt=None, allow_auto=True):
            calls.append(([p["sam_text"] for p, _ in people], str(base.name), bool(crop), allow_auto))
            return {"raw_path": str(Path(paths["dir"]) / f"{pass_['id']}.mp4"), "crop": crop, "unchanged": [], "seconds": 1.0}
        runner._render_pass = fake

        class C:
            def free(self): pass
        ppl = [{"id": x, "sam_text": x, "order": i, "cast_id": "k"} for i, x in enumerate("abc")]
        project = {"source": {"width": 1280, "height": 720, "fps": 24.0}, "cast": [{"id": "k", "name": "K", "image_path": "x.png"}],
                   "scenes": [{"index": 0, "people": ppl, "background_text": "bg", "chunks": [{"index": 0}]}]}
        with tempfile.TemporaryDirectory() as d:
            res = runner.run_masked_pass(project, {"id": "pid", "scene_index": 0, "chunk_index": 0}, C(), paths={"dir": d})
        assert calls[0][0] == ["a", "c"] and calls[0][2] and calls[0][1] == "pid_plan_src.mp4"  # two small people close together: ONE shared window
        assert calls[1][0] == ["b"] and not calls[1][2] and calls[1][1] == "pids0.mp4" and not calls[1][3]  # the rest, normal pass, last
        assert [t["person"] for t in res["subtasks"]] == ["a, c", "b"]
    finally:
        runner.first_frame_masks, runner.auto_seed, runner._render_pass, runner.masked.extract_scene_clip = saved


def test_group_crop_shares_a_window_only_when_the_people_fit_together():
    near = [{"box": [100, 100, 140, 180], "height": 80.0}, {"box": [170, 110, 210, 190], "height": 80.0}]
    far = [{"box": [100, 100, 140, 180], "height": 80.0}, {"box": [900, 110, 940, 190], "height": 80.0}]
    c = runner.group_crop(near, (1280, 720))
    assert c and c["follow"] and 2 <= c["zoom"] <= runner.GROUP_MAX_ZOOM and c["w"] >= 110 / runner.GROUP_FIT
    assert runner.group_crop(far, (1280, 720)) is None


def test_box_iou():
    assert runner.box_iou([0, 0, 10, 10], [0, 0, 10, 10]) == 1.0
    assert runner.box_iou([0, 0, 10, 10], [20, 20, 30, 30]) == 0.0


if __name__ == "__main__":
    test_crop_clip_is_enlarged(); test_paste_back_changes_only_where_the_render_differs(); test_crop_spec_validation(); test_follow_origins_track_the_mask_and_stay_inside(); test_follow_paste_uses_the_moving_window(); test_mask_box_scales_pads_and_handles_empty(); test_auto_crop_picks_zoom_and_window(); test_follow_clip_can_start_late_and_paste_keeps_earlier_frames(); test_crop_masks_follow_cuts_and_enlarges_like_the_video(); test_check_distinct_rejects_two_people_on_the_same_mask(); test_unchanged_people_flags_only_the_person_the_render_left_alone(); test_plan_subtasks_splits_small_people_from_the_rest_and_runs_them_chained(); test_group_crop_shares_a_window_only_when_the_people_fit_together(); test_box_iou(); print("ok")