from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.remake import api, generate, media, store
from backend.swap import scenes


class FakeJobStore:
    def __init__(self):
        self.callables: list[dict] = []
        self.wangp: list[dict] = []

    def snapshot(self):
        return []

    def cancel(self, job_id):
        return True

    def submit_callable(self, runner, dest_path, on_done, on_queued=None, on_running=None, on_cancel=None):
        job_id = f"c{len(self.callables)}"
        self.callables.append({"job_id": job_id, "runner": runner, "on_done": on_done, "dest": dest_path})
        if on_queued:
            on_queued(job_id)
        return job_id

    def submit(self, settings, dest_path, on_done, on_queued=None, on_running=None):
        job_id = f"w{len(self.wangp)}"
        self.wangp.append({"job_id": job_id, "settings": settings, "on_done": on_done, "dest": dest_path})
        if on_queued:
            on_queued(job_id)
        return job_id

    def run_next_callable(self):
        item = self.callables.pop(0)
        try:
            out = item["runner"](Path(item["dest"]))
            item["on_done"](status="done", output_path=str(out))
        except Exception as exc:  # noqa: BLE001
            item["on_done"](status="failed", error=str(exc))


def _video(path: Path, frames: int = 60, audio: bool = True) -> str:
    cmd = [scenes.ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=128x96:r=24"]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=3"]
    cmd += ["-frames:v", str(frames), "-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", "aac", "-shortest"]
    cmd += [str(path)]
    subprocess.run(cmd, check=True)
    return str(path)


def _png(path: Path, color=(0, 0, 255), size=(96, 128)) -> str:
    img = np.zeros((size[0], size[1], 3), np.uint8)
    img[:] = color
    cv2.imencode(".png", img)[1].tofile(str(path))
    return str(path)


def _fake_qwen(params, release):
    def run(dest):
        h, w = cv2.imdecode(np.fromfile(params["source_paths"][0], np.uint8), 1).shape[:2]
        img = np.zeros((h, w, 3), np.uint8)
        img[:] = (0, 255, 0)
        out = Path(dest).with_suffix(".png")
        cv2.imencode(".png", img)[1].tofile(str(out))
        return out
    return run


def _fake_boxes(image, boxes):
    h, w = cv2.imdecode(np.fromfile(str(image), np.uint8), 1).shape[:2]
    out = []
    for x1, y1, x2, y2 in boxes:
        m = np.zeros((h, w), bool)
        m[int(y1):int(y2), int(x1):int(x2)] = True
        out.append(m)
    return out


def _env():
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    store.ROOT = root / "remakes"
    store.QUALITY_PIXELS["preview"] = 20_000
    store.QUALITY_PIXELS["final"] = 40_000
    api.EDIT_PIXELS = 20_000
    app = FastAPI()
    app.include_router(api.router)
    js = FakeJobStore()
    api.set_job_store(js)
    api._qwen_factory = _fake_qwen
    return tmp, TestClient(app), js, root


def _create(client, root, frames=60):
    video = _video(root / "in.mp4", frames)
    with open(video, "rb") as fh:
        r = client.post("/remakes", data={"title": "Test"}, files={"file": ("in.mp4", fh, "video/mp4")})
    assert r.status_code == 200, r.text
    return r.json()


def test_size_is_a_multiple_of_32_inside_the_budget():
    w, h = media.size_for(940, 718, 942_080)
    assert w % 32 == 0 and h % 32 == 0 and w * h <= 942_080 and w * h > 800_000


def test_clip_lengths_follow_the_h3_grid_and_windows():
    assert media.padded_length(40) == 90 and media.padded_length(91) == 107 and media.padded_length(175) == 175
    assert media.window_for(175) == 175 and media.window_for(413) == 158


def test_create_project_makes_a_24fps_copy_and_view():
    tmp, client, js, root = _env()
    try:
        p = _create(client, root)
        assert p["source"]["frames"] == 60 and p["source"]["has_audio"] is True
        assert p["source"]["preview_url"].startswith("/remake-media/") and p["max_pins"] == 4
        w, h = p["source"]["work_size"]
        assert w % 32 == 0 and (Path(store.ROOT) / p["folder"] / "source" / f"work_{w}x{h}.mp4").is_file()
    finally:
        tmp.cleanup()


def test_pick_frames_rejects_duplicates_and_out_of_range():
    tmp, client, js, root = _env()
    try:
        p = _create(client, root)
        assert client.post(f"/remakes/{p['id']}/frames", json={"frame": 10}).status_code == 200
        assert client.post(f"/remakes/{p['id']}/frames", json={"frame": 10}).status_code == 400
        assert client.post(f"/remakes/{p['id']}/frames", json={"frame": 60}).status_code == 400
        frames = client.get(f"/remakes/{p['id']}").json()["frames"]
        assert len(frames) == 1 and Path(frames[0]["image_path"]).is_file()
    finally:
        tmp.cleanup()


def _with_frame(client, root, frame=10):
    p = _create(client, root)
    pid = p["id"]
    client.post(f"/remakes/{pid}/frames", json={"frame": frame})
    with open(_png(root / "ref.png"), "rb") as fh:
        refs = client.post(f"/remakes/{pid}/refs", files={"file": ("ref.png", fh, "image/png")}, data={"name": "santi"}).json()["refs"]
    fid = client.get(f"/remakes/{pid}").json()["frames"][0]["id"]
    return pid, fid, refs[0]["id"]


def test_edit_needs_a_prompt_and_a_reference():
    tmp, client, js, root = _env()
    try:
        pid, fid, ref = _with_frame(client, root)
        assert client.post(f"/remakes/{pid}/frames/{fid}/edit", json={}).status_code == 400
        client.patch(f"/remakes/{pid}/frames/{fid}", json={"prompt": "Replace the man in image 1 with the person from image 2"})
        assert client.post(f"/remakes/{pid}/frames/{fid}/edit", json={}).status_code == 400
        client.patch(f"/remakes/{pid}/frames/{fid}", json={"ref_ids": [ref]})
        assert client.post(f"/remakes/{pid}/frames/{fid}/edit", json={"count": 2}).status_code == 200
    finally:
        tmp.cleanup()


def test_edit_makes_takes_and_picks_the_first():
    tmp, client, js, root = _env()
    try:
        pid, fid, ref = _with_frame(client, root)
        client.patch(f"/remakes/{pid}/frames/{fid}", json={"prompt": "Replace him", "ref_ids": [ref]})
        client.post(f"/remakes/{pid}/frames/{fid}/edit", json={"count": 2, "seed": 5})
        js.run_next_callable()
        f = client.get(f"/remakes/{pid}").json()["frames"][0]
        assert f["status"] == "done" and len(f["takes"]) == 2 and f["chosen"] == f["takes"][0]["id"]
        assert [t["seed"] for t in f["takes"]] == [5, 106]
        second = f["takes"][1]["id"]
        assert client.patch(f"/remakes/{pid}/frames/{fid}", json={"chosen": second}).json()["frames"][0]["chosen"] == second
        assert client.patch(f"/remakes/{pid}/frames/{fid}", json={"chosen": "nope"}).status_code == 400
    finally:
        tmp.cleanup()


def test_edit_with_a_person_mask_only_changes_inside_the_mask(monkeypatch=None):
    from backend.remake import edit as edit_mod
    tmp, client, js, root = _env()
    original = edit_mod.segment.masks_from_boxes
    edit_mod.segment.masks_from_boxes = _fake_boxes
    try:
        pid, fid, ref = _with_frame(client, root)
        frame = client.get(f"/remakes/{pid}").json()["frames"][0]
        w, h = frame["width"], frame["height"]
        box = [w * 0.25, h * 0.25, w * 0.5, h * 0.75]
        client.patch(f"/remakes/{pid}/frames/{fid}", json={"people": [{"label": "the man on the left", "box": box, "ref_ids": [ref]}]})
        assert client.post(f"/remakes/{pid}/frames/{fid}/edit", json={}).status_code == 200
        js.run_next_callable()
        f = client.get(f"/remakes/{pid}").json()["frames"][0]
        assert f["status"] == "done", f
        take = cv2.imdecode(np.fromfile(f["takes"][0]["path"], np.uint8), 1)
        src = cv2.imdecode(np.fromfile(f["image_path"], np.uint8), 1)
        cx, cy = int(w * 0.375), int(h * 0.5)
        assert tuple(take[cy, cx]) == (0, 255, 0)  # inside the mask: the edit
        assert np.array_equal(take[2, 2], src[2, 2])  # far outside the mask: untouched
        assert f["mask_url"]
    finally:
        edit_mod.segment.masks_from_boxes = original
        tmp.cleanup()


def _ready_project(client, js, root):
    pid, fid, ref = _with_frame(client, root, frame=10)
    client.post(f"/remakes/{pid}/frames", json={"frame": 40})
    frames = client.get(f"/remakes/{pid}").json()["frames"]
    for f in frames:
        client.patch(f"/remakes/{pid}/frames/{f['id']}", json={"prompt": "Replace him", "ref_ids": [ref]})
        client.post(f"/remakes/{pid}/frames/{f['id']}/edit", json={})
        js.run_next_callable()
    return pid, [f["id"] for f in client.get(f"/remakes/{pid}").json()["frames"]]


def test_clip_pins_are_validated():
    tmp, client, js, root = _env()
    try:
        pid, fids = _ready_project(client, js, root)
        assert client.post(f"/remakes/{pid}/clips", json={"start": 0, "end": 30, "pins": fids}).status_code == 400  # frame 40 is outside
        ok = client.post(f"/remakes/{pid}/clips", json={"start": 0, "end": 30, "pins": [fids[0]]})
        assert ok.status_code == 200
        assert client.post(f"/remakes/{pid}/clips", json={"start": 20, "end": 50, "pins": [fids[1]]}).status_code == 400  # overlaps
        assert client.post(f"/remakes/{pid}/clips", json={"start": 30, "end": 60, "pins": [fids[1]]}).status_code == 200
        assert client.post(f"/remakes/{pid}/clips", json={"start": 0, "end": 70}).status_code == 400  # past the end
        project = store.find(pid)
        project["frames"] += [dict(project["frames"][0], id=f"x{i}", frame=11 + i) for i in range(4)]
        assert any("at most 4" in x for x in store.validate_pins(project, 0, 30, [f["id"] for f in project["frames"] if f["frame"] < 30]))
    finally:
        tmp.cleanup()


def test_pin_positions_and_prompt():
    project = {"settings": {"source_description": "a street scene"}, "cast": [{"id": "c1", "name": "Santi", "description": "gray combed hair"},
                                                                               {"id": "c2", "name": "Horacio", "description": "black suit"}]}
    clip = {"start": 100, "end": 200, "action": ""}
    frames = [{"frame": 160, "people": [{"cast_id": "c2", "label": "the shirtless man"}, {"cast_id": "c1", "label": "the man in black"}]},
              {"frame": 130, "people": [{"cast_id": "c1", "label": "the man in black"}]}]
    pins = generate.pin_positions(clip, frames)
    assert [p for p, _ in pins] == [31, 61]  # 1-based, in time order
    prompt = generate.build_prompt(project, clip, pins)
    assert "<Picture 1>" in prompt and "<Picture 2>" in prompt and "<Subject 2>" in prompt
    assert "a street scene" in prompt and "00:01.250" in prompt  # position 31 -> frame 30 of the clip = 1.25 s
    assert prompt.index("<Subject 1> is Santi") < prompt.index("<Subject 2> is Horacio")  # order of first appearance
    for section in ("subject_definitions:", "summary:", "retention_analysis:", "detailed_description:", "overall_soundscape:", "non_diegetic_music:"):
        assert section in prompt


def test_generate_a_clip_end_to_end_with_fake_wangp():
    tmp, client, js, root = _env()
    try:
        pid, fids = _ready_project(client, js, root)
        client.post(f"/remakes/{pid}/clips", json={"start": 0, "end": 30, "pins": [fids[0]]})
        cid = client.get(f"/remakes/{pid}").json()["clips"][0]["id"]
        assert client.post(f"/remakes/{pid}/clips/{cid}/generate").status_code == 200
        js.run_next_callable()  # cut the slice and resize the pin
        assert len(js.wangp) == 1
        s = js.wangp[0]["settings"]
        assert s["model_type"] == "viggle_remake" and s["video_prompt_type"] == "FIVU" and s["frames_positions"] == "11"
        assert s["video_length"] == 90 and s["sliding_window_size"] == 90 and len(s["image_refs"]) == 1
        w, h = [int(v) for v in s["resolution"].split("x")]
        assert cv2.imdecode(np.fromfile(s["image_refs"][0], np.uint8), 1).shape[:2] == (h, w)
        assert scenes.count_frames(s["video_guide"]) == 90  # padded to the grid
        # WanGP "finishes": a 90-frame video at the clip's size
        subprocess.run([scenes.ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=red:s={w}x{h}:r=24", "-frames:v", "90", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", str(js.wangp[0]["dest"])], check=True)
        js.wangp[0]["on_done"](status="done", output_path=str(js.wangp[0]["dest"]))
        c = client.get(f"/remakes/{pid}").json()["clips"][0]
        assert c["status"] == "done" and c["output_url"] and scenes.count_frames(c["output_path"]) == 30
        assert media.probe(c["output_path"])["has_audio"]  # the source audio is put back under it
    finally:
        tmp.cleanup()


def test_assemble_puts_the_clip_between_original_footage():
    tmp, client, js, root = _env()
    try:
        pid, fids = _ready_project(client, js, root)
        client.post(f"/remakes/{pid}/clips", json={"start": 10, "end": 30, "pins": [fids[0]]})
        cid = client.get(f"/remakes/{pid}").json()["clips"][0]["id"]
        client.post(f"/remakes/{pid}/clips/{cid}/generate")
        js.run_next_callable()
        s = js.wangp[0]["settings"]
        w, h = [int(v) for v in s["resolution"].split("x")]
        subprocess.run([scenes.ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=red:s={w}x{h}:r=24", "-frames:v", "90", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", str(js.wangp[0]["dest"])], check=True)
        js.wangp[0]["on_done"](status="done", output_path=str(js.wangp[0]["dest"]))
        assert client.post(f"/remakes/{pid}/assemble").status_code == 200
        final = client.get(f"/remakes/{pid}").json()["final"]
        assert final["status"] == "done" and scenes.count_frames(final["path"]) == 60
        cap = cv2.VideoCapture(final["path"])
        cap.set(cv2.CAP_PROP_POS_FRAMES, 20)
        ok, frame = cap.read()
        cap.release()
        assert ok and frame[..., 2].mean() > 150 and frame[..., 0].mean() < 100  # frame 20 is inside the (red) clip
    finally:
        tmp.cleanup()


def test_a_pinned_frame_cannot_be_deleted():
    tmp, client, js, root = _env()
    try:
        pid, fids = _ready_project(client, js, root)
        client.post(f"/remakes/{pid}/clips", json={"start": 0, "end": 30, "pins": [fids[0]]})
        assert client.delete(f"/remakes/{pid}/frames/{fids[0]}").status_code == 409
        assert client.delete(f"/remakes/{pid}/frames/{fids[1]}").status_code == 200
    finally:
        tmp.cleanup()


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
