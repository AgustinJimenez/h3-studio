from __future__ import annotations

from backend import comfy, prompt

MARKOS = {"id": "ch1", "name": "Markos", "order": 0, "identity_description": "a heavy-set man", "wardrobe_notes": "",
          "retention": "fully_preserved", "references": [{"id": "r1", "type": "image", "path": "m.png", "note": ""}]}


def _video() -> dict:
    return {"id": "v1", "title": "t", "characters": [MARKOS], "template_settings": {"resolution": "1280x704"}, "base_prompt": {}}


def _clip(**kw) -> dict:
    return {"id": "c1", "order": 0, "shot_prompt": "<Subject 1> lies in the grass.", "seed": 5, "video_length": 124, **kw}


def test_still_size_keeps_the_clip_shape_at_about_two_megapixels():
    assert comfy.h3_still_size("1280x704") == (1920, 1056)
    assert comfy.h3_still_size("704x1280") == (1056, 1920)
    assert comfy.h3_still_size("1024x576") == (2048, 1152)
    assert comfy.h3_still_size("1920x1088") == (1920, 1088)
    assert comfy.h3_still_size("320x576") == (1280, 2304)


def test_still_size_falls_back_to_rounding_to_32():
    w, h = comfy.h3_still_size("1000x700")
    assert w % 32 == 0 and h % 32 == 0 and w * h >= comfy.H3_STILL_MIN_PIXELS * 0.95


def test_the_still_graph_samples_one_frame_and_wires_every_source_as_a_picture():
    g = comfy.build_h3_still_graph({"prompt": "p", "seed": 3, "width": 1920, "height": 1056, "output_prefix": "x"}, ["a.png", "b.png"])
    cond = g["4"]["inputs"]
    assert g["4"]["class_type"] == "MiniMaxH3ReferenceToVideo" and (cond["width"], cond["height"]) == (1920, 1056)
    assert cond["ref_images.ref_image_0"] == ["src0", 0] and cond["ref_images.ref_image_1"] == ["src1", 0]
    assert g["10"]["inputs"]["latent_image"] == ["5", 0] and g["5"]["class_type"] == "FizgigH3StillLatent"
    assert g["11"]["class_type"] == "FizgigH3StillDecode" and g["8"]["inputs"]["steps"] == comfy.H3_STILL_STEPS


def test_a_clip_still_uses_the_clip_prompt_and_image_refs_without_its_timeline_inputs():
    clip = _clip(start_frame_path="start.png", continue_from_previous=True, control_video_path="depth.mp4")
    p = prompt.build_clip_still_params(_video(), clip, {"id": "s1", "seed": 9}, 1920, 1056)
    assert p["provider"] == "h3still" and p["seed"] == 9 and (p["width"], p["height"]) == (1920, 1056)
    assert p["source_paths"] == ["m.png"]
    # With the first frame left out, Markos is <Picture 1> again (a start frame would have shifted him to 2).
    assert "<Subject 1> is Markos" in p["prompt"] and "from <Picture 1>" in p["prompt"]
    assert "opens exactly on" not in p["prompt"] and "lies in the grass" in p["prompt"]


def test_the_image_generator_h3_provider_uses_the_aspect_size_and_no_trigger():
    character = {**MARKOS, "image_gen": {"provider": "h3still", "trigger": "markos_qwen"}}
    image = {"id": "i1", "prompt": "<Picture 1> in a white suit", "seed": 4, "aspect": "wide", "source_paths": ["m.png"]}
    p = prompt.build_character_image_h3still_params(_video(), character, image)
    assert p["prompt"] == "<Picture 1> in a white suit" and (p["width"], p["height"]) == (2048, 1152)
    assert p["source_paths"] == ["m.png"] and p["provider"] == "h3still"


def _fake_comfy(monkey_history, calls):
    """Patches comfy's HTTP helpers and manager; returns a restore function."""
    saved = (comfy._get, comfy._post_json, comfy._upload_image, comfy.manager.ensure_running, comfy.manager.job_started,
             comfy.manager.job_finished, comfy.time.sleep)

    def fake_get(path, timeout=10):
        calls.append(("GET", path))
        return monkey_history(path)

    def fake_post(path, body, timeout=30):
        calls.append(("POST", path, body))
        return {"prompt_id": "p1"} if path == "/prompt" else None

    comfy._get, comfy._post_json, comfy._upload_image = fake_get, fake_post, lambda p: "x.png"
    comfy.manager.ensure_running = comfy.manager.job_started = comfy.manager.job_finished = lambda: None
    comfy.time.sleep = lambda s: None

    def restore():
        (comfy._get, comfy._post_json, comfy._upload_image, comfy.manager.ensure_running, comfy.manager.job_started,
         comfy.manager.job_finished, comfy.time.sleep) = saved
    return restore


def test_the_runner_keeps_waiting_when_comfyui_stops_answering_for_a_while():
    import tempfile
    from pathlib import Path
    answers = iter([TimeoutError("timed out"), TimeoutError("timed out"),
                    {"p1": {"status": {"status_str": "success"}, "outputs": {"12": {"images": [{"filename": "a.png"}]}}}}])

    def history(path):
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a

    calls = []
    restore = _fake_comfy(history, calls)
    try:
        import urllib.request as ur
        saved_open = ur.urlopen

        class R:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b"png"
        comfy.urllib.request.urlopen = lambda *a, **k: R()
        try:
            out = comfy.make_runner({"provider": "h3still", "prompt": "p", "seed": 1, "width": 64, "height": 64, "output_prefix": "x"},
                                    release_wangp=lambda: None)(Path(tempfile.mkdtemp()) / "still")
        finally:
            comfy.urllib.request.urlopen = saved_open
        assert out.suffix == ".png" and out.read_bytes() == b"png"
        assert not any(c[0] == "POST" and c[1] == "/interrupt" for c in calls)
    finally:
        restore()


def test_a_runner_that_gives_up_removes_its_prompt_from_comfyui():
    import tempfile
    from pathlib import Path

    def history(path):
        if path == "/queue":
            return {"queue_running": [[0, "p1"]], "queue_pending": []}
        return {}

    calls = []
    restore = _fake_comfy(history, calls)
    try:
        runner = comfy.make_runner({"provider": "h3still", "prompt": "p", "seed": 1, "width": 64, "height": 64, "output_prefix": "x"},
                                   release_wangp=lambda: None, timeout_s=0)
        try:
            runner(Path(tempfile.mkdtemp()) / "still")
            raise AssertionError("expected a timeout")
        except comfy.ComfyError:
            pass
        posts = [c[1:] for c in calls if c[0] == "POST"]
        assert ("/queue", {"delete": ["p1"]}) in posts and ("/interrupt", {}) in posts
    finally:
        restore()


def test_a_runner_leaves_comfyui_loaded_when_another_comfyui_job_is_next():
    import tempfile
    from pathlib import Path
    for next_is_comfy, expect_free in ((True, False), (False, True)):
        calls = []
        restore = _fake_comfy(lambda path: {"p1": {"status": {"status_str": "error", "messages": []}}}, calls)
        try:
            runner = comfy.make_runner({"provider": "h3still", "prompt": "p", "seed": 1, "width": 64, "height": 64, "output_prefix": "x"},
                                       release_wangp=lambda: None, keep_loaded=lambda: next_is_comfy)
            try:
                runner(Path(tempfile.mkdtemp()) / "still")
            except comfy.ComfyError:
                pass
            assert any(c[0] == "POST" and c[1] == "/free" for c in calls) == expect_free
        finally:
            restore()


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
