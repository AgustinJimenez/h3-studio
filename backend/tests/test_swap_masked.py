"""Masked swap method (akatz V1.5 + H3 Relay SAM masks, every person of a scene in one render): graph, prompt, plan,
mask warnings, setup check. Run: python -m backend.tests.test_swap_masked"""

from __future__ import annotations

import tempfile
from pathlib import Path

import cv2
import numpy as np

from backend.swap import masked, progress, scenes, store

SRC = {"path": "x.mp4", "width": 704, "height": 1248, "fps": 30.0, "frames": 300, "duration": 10.0, "has_audio": True}
LAFI = {"image_name": "lafi.png", "sam_text": "man in a black jacket", "select": "largest", "index": 0}
MARKOS = {"image_name": "markos.png", "sam_text": "man with long brown hair in a brown jacket", "select": "leftmost", "index": 0}


def _with_root(fn):
    def wrapper():
        with tempfile.TemporaryDirectory() as d:
            old = store.ROOT
            store.ROOT = Path(d)
            try:
                fn()
            finally:
                store.ROOT = old
    wrapper.__name__ = fn.__name__
    return wrapper


def test_single_person_graph_uses_v15_turbo_sam_and_the_photo():
    g = masked.build_graph(video_name="v.mp4", people=[LAFI], prompt="P", quality="final", seed=7, prefix="h3studio/x")
    assert g["adapter"]["inputs"]["lora_name"] == masked.SWAP_LORA and g["adapter"]["inputs"]["strength_model"] == 1.0
    assert g["turbo"]["inputs"]["lora_name"] == masked.TURBO_LORA and g["adapter"]["inputs"]["model"] == ["turbo", 0]
    assert g["sam"]["inputs"]["ckpt_name"] == masked.SAM_MODEL
    assert g["subject"]["inputs"]["text"] == "man in a black jacket" and g["select"]["inputs"]["selection"] == "largest"
    assert g["reference"]["inputs"]["image"] == "lafi.png" and g["reference_conditioning"]["inputs"]["ref_images.ref_image_0"] == ["reference", 0]
    assert g["reference_conditioning"]["inputs"]["prompt"] == "P" and g["plan"]["inputs"]["seed"] == 7
    assert g["sampler"]["inputs"]["sampler_name"] == "er_sde" and g["schedule"]["inputs"]["steps"] == 8 and g["guider"]["inputs"]["cfg"] == 1.0
    assert g["prepare"]["inputs"]["resolution"] == "768" and g[masked.SAVE_NODE]["inputs"]["filename_prefix"] == "h3studio/x"
    assert "mask_union_1" not in g and g["window"]["inputs"]["mask"] == ["expand_mask", 0]
    assert masked.build_graph(video_name="v", people=[LAFI], prompt="P", quality="preview", seed=1, prefix="p")["prepare"]["inputs"]["resolution"] == "480"


def test_two_people_get_their_own_sam_chain_one_merged_mask_and_picture_order():
    g = masked.build_graph(video_name="v.mp4", people=[LAFI, MARKOS], prompt="P", quality="final", seed=7, prefix="p")
    for name in masked.SAM_CHAIN:
        assert name + "_p1" in g, name
    assert g["subject_p1"]["inputs"]["text"] == MARKOS["sam_text"] and g["select_p1"]["inputs"]["selection"] == "leftmost"
    assert g["detect_p1"]["inputs"]["conditioning"] == ["subject_p1", 0] and g["detect_p1"]["inputs"]["image"] == ["first_frame_p1", 0]
    assert g["detect_p1"]["inputs"]["model"] == ["sam", 0]  # one SAM model shared by every chain
    union = g["mask_union_1"]
    assert union["class_type"] == "MaskComposite" and union["inputs"]["operation"] == "add"
    assert union["inputs"]["destination"] == ["expand_mask", 0] and union["inputs"]["source"] == ["expand_mask_p1", 0]
    assert g["window"]["inputs"]["mask"] == ["mask_union_1", 0]
    rc = g["reference_conditioning"]["inputs"]
    assert rc["ref_images.ref_image_0"] == ["reference", 0] and rc["ref_images.ref_image_1"] == ["reference_p1", 0]
    assert g["reference_p1"]["inputs"]["image"] == "markos.png"


def test_a_sam_person_can_carry_its_own_redraw_margin():
    wide = dict(LAFI, expand_px=140)
    g = masked.build_graph(video_name="v.mp4", people=[wide, MARKOS], prompt="P", quality="preview", seed=1, prefix="p")
    assert g["expand_mask"]["inputs"]["expansion_px"] == 140          # the person who asked for it
    assert g["expand_mask_p1"]["inputs"]["expansion_px"] == 64         # everyone else keeps the template's margin
    huge = masked.build_graph(video_name="v.mp4", people=[dict(LAFI, expand_px=9999)], prompt="P", quality="preview", seed=1, prefix="p")
    assert huge["expand_mask"]["inputs"]["expansion_px"] == 256        # capped


def test_unknown_selection_is_refused():
    try:
        masked.build_graph(video_name="v", people=[{**LAFI, "select": "middle"}], prompt="P", quality="final", seed=1, prefix="p")
    except masked.MaskedError:
        return
    raise AssertionError("expected MaskedError")


def test_mask_graph_runs_only_sam_and_saves_each_persons_mask():
    g = masked.build_mask_graph(video_name="v.mp4", people=[LAFI, MARKOS], quality="final", prefix="h3studio/mp")
    kinds = {n["class_type"] for n in g.values()}
    assert "SamplerCustomAdvanced" not in kinds and "UNETLoader" not in kinds and "LoraLoaderModelOnly" not in kinds
    assert g["mask_save"]["inputs"]["filename_prefix"] == "h3studio/mp_p0" and g["mask_save_p1"]["inputs"]["filename_prefix"] == "h3studio/mp_p1"
    assert g["mask_img_p1"]["inputs"]["mask"] == ["mask_p1", 0] and g["frames_save"]["inputs"]["images"] == ["prepare", 0]
    for node in g.values():  # every link points at a node that exists
        for value in node["inputs"].values():
            if isinstance(value, list) and value and isinstance(value[0], str):
                assert value[0] in g, value


def test_prompt_names_each_picture_with_its_head_to_toe_description():
    lafi = {"name": "Lafi", "appearance": "a young woman with wavy dark hair", "body": "tall and skinny", "outfit": "a pink Hello Kitty t-shirt."}
    markos = {"name": "Markos", "appearance": "a heavy-set man with a goatee", "body": "", "outfit": "a Boca Juniors jersey"}
    one = masked.build_prompt([({"sam_text": "man in a black jacket"}, lafi)])
    assert one.startswith("Replace the selected person in <Video 1>, man in a black jacket, with the character in <Picture 1>: ")
    assert "tall and skinny" in one and "Preserve the scene and the other people." in one
    two = masked.build_prompt([({"sam_text": "man in a black jacket"}, lafi), ({"target_description": "man on the left"}, markos)])
    assert two.startswith("Replace the 2 selected people in <Video 1>.")
    assert "The man in a black jacket becomes the character in <Picture 1>: a young woman" in two
    assert "The man on the left becomes the character in <Picture 2>: a heavy-set man with a goatee, a Boca Juniors jersey." in two
    assert masked.sam_text({}) == "person" and masked.sam_text({"target_description": "the man"}) == "the man"


def test_prompt_keeps_the_source_framing_and_the_scenes_own_background():
    markos = {"name": "Markos", "appearance": "a heavy-set man with a goatee", "body": "", "outfit": "a Boca Juniors jersey"}
    plain = masked.build_prompt([({"sam_text": "man"}, markos)])
    assert plain.endswith("The framing, camera distance and background stay exactly as in <Video 1>.")
    dark = masked.build_prompt([({"sam_text": "man"}, markos)], "an extreme close-up against a dark blue-gray wall.")
    assert dark.endswith("stay exactly as in <Video 1>: an extreme close-up against a dark blue-gray wall.")


def test_description_drops_voice_notes_speech_rules_and_identity_lead_in():
    cast = {"appearance": "Lafi's exact facial identity: a tall young woman with wavy dark hair and voice - voice must match the audio reference",
            "body": "", "outfit": "A pink Hello Kitty t-shirt and jeans. She never speaks."}
    assert masked.describe(cast) == "a tall young woman with wavy dark hair, a pink Hello Kitty t-shirt and jeans"


def _people():
    return [{"id": "pa", "cast_id": "c1", "target_description": "the man in the middle", "order": 0, "sam_text": "man in a black jacket", "select": "largest"},
            {"id": "pb", "cast_id": "c2", "target_description": "", "order": 1, "sam_text": "man in a brown jacket", "select": "leftmost"}]


def _cast():
    return [{"id": "c1", "name": "Lafi", "image_path": "lafi.png", "appearance": "a young woman", "outfit": "a pink t-shirt", "body": ""},
            {"id": "c2", "name": "Markos", "image_path": "markos.png", "appearance": "a heavy-set man", "outfit": "a jersey", "body": ""}]


@_with_root
def test_new_projects_are_masked_with_one_chunk_and_one_pass_per_scene():
    p = store.new_project("t", SRC)
    assert p["settings"]["method"] == "masked" and store.max_chunk(p) >= 10**6
    built = scenes.build_scenes([100, 200], 300, 30.0, store.max_chunk(p))
    assert all(len(s["chunks"]) == 1 for s in built)
    store.update(p["id"], lambda pr: pr.update(cast=_cast()))
    store.update(p["id"], lambda pr: store.set_scenes(pr, built))

    def assign(pr):
        pr["scenes"][0]["people"] = _people()
        pr["scenes"][2]["people"] = _people()[:1]
    store.update(p["id"], assign)
    plan = store.build_plan(store.find(p["id"]))
    passes = plan["passes"]
    assert [(x["scene_index"], x["chunk_index"], x["order"]) for x in passes] == [(0, 0, 0), (2, 0, 0)]
    assert all(x["method"] == "masked" and x["status"] == "draft" for x in passes)
    assert passes[0]["person_ids"] == ["pa", "pb"] and passes[1]["person_ids"] == ["pa"]
    assert "<Picture 2>" in passes[0]["prompt"] and "<Picture 2>" not in passes[1]["prompt"]


@_with_root
def test_a_character_without_photo_blocks_the_scene():
    p = store.new_project("t", SRC)
    cast = _cast()
    cast[1]["image_path"] = ""
    store.update(p["id"], lambda pr: pr.update(cast=cast))
    store.update(p["id"], lambda pr: store.set_scenes(pr, scenes.build_scenes([], 300, 30.0, store.max_chunk(pr))))
    store.update(p["id"], lambda pr: pr["scenes"][0].update(people=_people()))
    plan = store.build_plan(store.find(p["id"]))
    assert plan["passes"][0]["status"] == "blocked" and "Markos has no photo" in plan["passes"][0]["error"]


@_with_root
def test_switching_method_rechunks():
    p = store.new_project("t", SRC)
    store.update(p["id"], lambda pr: store.set_scenes(pr, scenes.build_scenes([], 300, 30.0, store.max_chunk(pr))))
    store.update(p["id"], lambda pr: (pr["settings"].update(method="lora", quality="preview"), store.rechunk(pr)))
    assert len(store.find(p["id"])["scenes"][0]["chunks"]) > 1  # 240 frames at 24 fps, preview chunks of 124
    store.update(p["id"], lambda pr: (pr["settings"].update(method="masked"), store.rechunk(pr)))
    assert len(store.find(p["id"])["scenes"][0]["chunks"]) == 1


@_with_root
def test_old_projects_without_a_method_stay_on_the_lora_method():
    p = store.new_project("t", SRC)
    del p["settings"]["method"]
    store.save(p)
    assert store.find(p["id"])["settings"]["method"] == "lora"


def _write_masks(d: Path, tag: str, boxes: list[tuple[int, int, int, int] | None]) -> list[Path]:
    files = []
    for i, box in enumerate(boxes):
        img = np.zeros((40, 80), np.uint8)
        if box:
            x0, y0, x1, y1 = box
            img[y0:y1, x0:x1] = 255
        f = d / f"{tag}_{i}.png"
        cv2.imwrite(str(f), img)
        files.append(f)
    return files


def test_mask_report_flags_late_entrance_lost_frames_and_duplicates():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        middle = _write_masks(d, "m", [(30, 0, 50, 40)] * 6)
        late = _write_masks(d, "l", [None, None, (0, 0, 20, 40), (0, 0, 20, 40), None, (0, 0, 20, 40)])
        twin = _write_masks(d, "t", [(31, 0, 50, 40)] * 6)
        report = masked.mask_report([middle, late, twin], ["Lafi", "Markos", "Copy"])
    text = " | ".join(report["warnings"])
    assert report["first_seen"] == [0, 2, 0]
    assert "Markos: not found on the first frame (first seen at frame 2)" in text
    assert "Markos: lost at 1 frame(s) from frame 4" in text
    assert "Lafi and Copy select mostly the same person" in text
    assert "Lafi:" not in text


def test_mask_report_flags_a_person_sam_never_found():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        report = masked.mask_report([_write_masks(d, "n", [None, None])], ["Ghost"])
    assert report["first_seen"] == [None] and report["warnings"][0].startswith("Ghost: SAM did not find this person")


def test_setup_status_lists_missing_pieces():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        status = masked.setup_status(root)
        assert not status["ready"] and len(status["missing"]) == 5
        (root / "custom_nodes" / masked.RELAY_NODE_DIR).mkdir(parents=True)
        (root / "custom_nodes" / masked.RELAY_NODE_DIR / "__init__.py").write_text("")
        for sub, name in (("loras", masked.SWAP_LORA), ("loras", masked.TURBO_LORA), ("checkpoints", masked.SAM_MODEL),
                          ("diffusion_models", masked.graph.UNET)):
            (root / "models" / sub).mkdir(parents=True, exist_ok=True)
            (root / "models" / sub / name).write_bytes(b"x")
        assert masked.setup_status(root) == {"ready": True, "missing": []}


def test_progress_names_relay_stages_including_per_person_nodes():
    msg = lambda node: {"type": "executing", "data": {"prompt_id": "P", "node": node}}  # noqa: E731
    assert progress.from_message(msg("detect_p1"), "P")["stage"] == "Finding people"
    assert progress.from_message(msg("mask_union_1"), "P")["stage"] == "Building masks"
    assert progress.from_message({"type": "progress", "data": {"prompt_id": "P", "node": "sample", "value": 2, "max": 8}}, "P")["stage"] == "Sampling"
    assert progress.from_message(msg("sample"), "P")["stage"].startswith("Sampling (the first step also loads the model)")
    # nodes ComfyUI expands inside Relay's window loop get new ids that contain the original one
    assert progress.from_message(msg("end.0.decode"), "P")["stage"] == "Decoding video"
    assert progress.from_message(msg("123.window.4"), "P")["stage"] == "Preparing window"


def test_runner_renders_a_masked_scene_in_one_job_and_keeps_the_scene_length():
    from backend.swap import runner
    from backend.tests.test_swap_runner import FakeClient, _make

    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        src = _make(d / "src.mp4", 48, "gray")
        out = Path(_make(d / "out.mp4", 48, "gray", "160x96"))
        (d / "a.png").write_bytes(b"x")
        (d / "b.png").write_bytes(b"x")
        project = {
            "id": "p1", "source": {"path": src, "fps": 24.0}, "settings": {"seed": 7, "method": "masked"},
            "cast": [{**c, "image_path": str(d / c["image_path"])} for c in _cast()],
            "scenes": [{"index": 0, "start_frame_src": 0, "end_frame_src": 47, "frames_24": 48, "people": _people(),
                        "chunks": [{"index": 0, "start": 0, "end": 47, "frames_24": 48, "padded_frames": 56}]}],
        }
        pass_ = {"id": "passmmmm0000", "scene_index": 0, "chunk_index": 0, "order": 0, "method": "masked", "quality": "preview",
                 "prompt": "PROMPT", "seed": 3}
        client = FakeClient(out.read_bytes(), entry={"status": {"status_str": "success"},
                                                     "outputs": {masked.SAVE_NODE: {"images": [{"filename": "o.mp4", "type": "output"}]}}})
        result = runner.run_pass(project, pass_, client, paths={"dir": d / "passes"})
        # SAM-only look-ups first (same-person check, where each person is), then both people in ONE render
        renders = [g for g in client.graphs if masked.SAVE_NODE in g]
        assert len(renders) == 1 and client.graphs[-1] is renders[0] and "mask_save" in client.graphs[0]
        uploads = [c[1] for c in client.calls if c[0] == "upload"]
        assert uploads[-2:] == ["lafi.png", "markos.png"]
        g = renders[0]
        assert g["prepare"]["inputs"]["resolution"] == "480" and g["plan"]["inputs"]["seed"] == 3
        assert g["subject_p1"]["inputs"]["text"] == "man in a brown jacket" and g["select_p1"]["inputs"]["selection"] == "leftmost"
        assert g["reference_conditioning"]["inputs"]["prompt"] == "PROMPT"
        assert scenes.count_frames(result["output_path"]) == 48 and (result["width"], result["height"]) == (160, 96)
        assert result["lead_used"] == 0 and result["seed"] == 3



def test_runner_keeps_comfyui_models_loaded_when_another_comfyui_job_is_next():
    from backend.swap import runner
    from backend.tests.test_swap_runner import FakeClient

    class Store:
        project = {"passes": [{"id": "x", "status": "queued", "history": []}]}

        def find(self, _):
            return self.project

        def update_pass(self, _pid, _pass_id, **fields):
            self.project["passes"][0].update(fields)

        def project_dir(self, _):
            return Path(tempfile.gettempdir())

    for keep, expect_free in ((True, False), (False, True)):
        client = FakeClient(b"")
        original = runner.run_pass
        runner.run_pass = lambda *a, **k: (_ for _ in ()).throw(runner.PassError("stop"))  # end the pass right after setup
        try:
            run = runner.make_runner("p", "x", store_mod=Store(), client_factory=lambda: client, release_wangp=lambda: None,
                                     keep_loaded=lambda: keep)
            try:
                run(Path("unused"))
            except runner.PassError:
                pass
        finally:
            runner.run_pass = original
        assert (("free",) in client.calls) == expect_free, (keep, client.calls)


def test_wait_flags_a_stall_only_when_quiet_and_the_gpu_shows_the_stall_pattern():
    from backend.swap import runner

    class Comfy:
        def _get(self, _path):
            return {}  # never finishes

    def client(stuck: bool, quiet_s: float):
        c = runner.ComfyClient.__new__(runner.ComfyClient)
        c._c, c._timeout_s = Comfy(), 30
        c._listening = runner.threading.Event()
        c._listening.set()
        c._last_activity = runner.time.time() - quiet_s
        c.gpu_looks_stuck = lambda: stuck
        return c

    saved = runner.POLL_S, runner.STALL_QUIET_S, runner.STALL_CONFIRM_S
    runner.POLL_S, runner.STALL_QUIET_S, runner.STALL_CONFIRM_S = 0.01, 5, 0.05
    try:
        try:
            client(True, 60).wait("P")
            raise AssertionError("expected a stall")
        except runner.Stalled:
            pass
        # quiet but the GPU is really computing (or recently active): keeps waiting, ends on the normal timeout
        for stuck, quiet in ((False, 60), (True, 0)):
            c = client(stuck, quiet)
            c._timeout_s = 0.2
            try:
                c.wait("P")
            except runner.Stalled:
                raise AssertionError((stuck, quiet))
            except runner.PassError as exc:
                assert "timed out" in str(exc)
    finally:
        runner.POLL_S, runner.STALL_QUIET_S, runner.STALL_CONFIRM_S = saved


def test_a_stalled_pass_restarts_comfyui_and_runs_once_more():
    from backend.swap import runner
    from backend.tests.test_swap_runner import FakeClient

    class Store:
        project = {"passes": [{"id": "x", "status": "queued", "history": []}]}

        def find(self, _):
            return self.project

        def update_pass(self, _pid, _pass_id, **fields):
            self.project["passes"][0].update(fields)

        def project_dir(self, _):
            return Path(tempfile.gettempdir())

    done = {"run_id": "r1", "quality": "preview", "width": 8, "height": 8, "seed": 1, "seconds": 1.0, "mean_luma": 50.0,
            "output_path": "o.mp4", "raw_path": "r.mp4", "prompt": "", "extra_loras": [], "control": None, "raw_frames": 1, "lead_used": 0}
    for owned, expect in ((True, "done"), (False, "failed")):
        client = FakeClient(b"")
        client.restart = lambda owned=owned: client.calls.append(("restart",)) or owned
        attempts = []

        def fake_run(*_a, **_k):
            attempts.append(1)
            if len(attempts) == 1:
                raise runner.Stalled("ComfyUI stalled")
            return done

        original, runner.run_pass = runner.run_pass, fake_run
        store = Store()
        store.project["passes"][0].update(status="queued", error=None)
        try:
            run = runner.make_runner("p", "x", store_mod=store, client_factory=lambda: client, release_wangp=lambda: None)
            try:
                run(Path("unused"))
            except runner.PassError:
                pass
        finally:
            runner.run_pass = original
        assert ("restart",) in client.calls
        assert len(attempts) == (2 if owned else 1)
        assert store.project["passes"][0]["status"] == expect, store.project["passes"][0]
        if not owned:
            assert "started by hand" in store.project["passes"][0]["error"]


# ----- manual tracks: a person whose mask comes from SAM 2.1 seeded by a box on any frame (swap/track.py) -----

EXT = {"image_name": "kavra.png", "sam_text": "the raised arms at the right edge", "mask_video": "arms.mp4", "expand_px": 24}


def _links_resolve(g):
    for node in g.values():
        for value in node["inputs"].values():
            if isinstance(value, list) and value and isinstance(value[0], str):
                assert value[0] in g, value


def test_external_person_gets_a_mask_video_chain_merged_with_the_sam_person():
    g = masked.build_graph(video_name="v.mp4", people=[LAFI, EXT], prompt="P", quality="final", seed=7, prefix="p")
    assert g["ext0_video"]["class_type"] == "LoadVideo" and g["ext0_video"]["inputs"]["file"] == "arms.mp4"
    assert g["ext0_size"]["inputs"]["image"] == ["prepare", 0]
    assert g["ext0_scaled"]["inputs"]["width"] == ["ext0_size", 0] and g["ext0_scaled"]["inputs"]["height"] == ["ext0_size", 1]
    assert g["ext0_bin"]["class_type"] == "ThresholdMask" and g["ext0_grow"]["inputs"]["expand"] == 24
    union = g["mask_union_1"]
    assert union["inputs"]["destination"] == ["expand_mask", 0] and union["inputs"]["source"] == ["ext0_grow", 0]
    assert g["window"]["inputs"]["mask"] == ["mask_union_1", 0]
    assert g["subject"]["inputs"]["text"] == LAFI["sam_text"] and "subject_p1" not in g  # no SAM chain for the external person
    rc = g["reference_conditioning"]["inputs"]
    assert rc["ref_images.ref_image_0"] == ["reference", 0] and rc["ref_images.ref_image_1"] == ["reference_p1", 0]
    assert g["reference_p1"]["inputs"]["image"] == "kavra.png"
    _links_resolve(g)


def test_external_first_keeps_the_picture_order_and_the_sam_person_the_template_chain():
    g = masked.build_graph(video_name="v.mp4", people=[EXT, LAFI], prompt="P", quality="final", seed=7, prefix="p")
    assert g["reference"]["inputs"]["image"] == "kavra.png" and g["reference_p1"]["inputs"]["image"] == "lafi.png"
    assert g["subject"]["inputs"]["text"] == LAFI["sam_text"] and "subject_p1" not in g
    assert g["window"]["inputs"]["mask"] == ["mask_union_1", 0]
    _links_resolve(g)


def test_scene_with_only_external_people_drops_the_sam_chain():
    g = masked.build_graph(video_name="v.mp4", people=[EXT], prompt="P", quality="final", seed=7, prefix="p")
    for name in masked.SAM_CHAIN + ("sam",):
        assert name not in g, name
    assert g["window"]["inputs"]["mask"] == ["ext0_grow", 0]
    two = masked.build_graph(video_name="v.mp4", people=[EXT, {**EXT, "mask_video": "b.mp4", "image_name": "b.png"}], prompt="P", quality="final",
                             seed=7, prefix="p")
    assert two["ext1_video"]["inputs"]["file"] == "b.mp4" and two["mask_union_1"]["inputs"]["source"] == ["ext1_grow", 0]
    assert two["window"]["inputs"]["mask"] == ["mask_union_1", 0]
    _links_resolve(g)
    _links_resolve(two)


def test_a_scene_person_with_a_track_counts_as_external():
    assert masked.is_external({"track": {"frame": 3, "box": [0, 0, 5, 5]}}) and masked.is_external({"mask_video": "m.mp4"})
    assert not masked.is_external({"sam_text": "man"}) and not masked.is_external({"track": None})


def test_mask_report_works_on_arrays_for_manual_tracks():
    full = np.zeros((6, 8, 8), bool)
    full[:, 2:6, 2:6] = True
    late = full.copy()
    late[:2] = False
    lost = full.copy()
    lost[4] = False
    r = masked.mask_report_arrays([full, late, lost], ["A", "B", "C"])
    assert r["first_seen"] == [0, 2, 0]
    assert any("B: not found on the first frame (first seen at frame 2)" in w for w in r["warnings"])
    assert any("C: lost at 1 frame(s) from frame 4" in w for w in r["warnings"])
    assert any("select mostly the same person" in w for w in r["warnings"])


def test_mask_report_gives_a_manual_track_notes_not_first_frame_warnings():
    full = np.zeros((6, 8, 8), bool)
    full[:, 2:6, 2:6] = True
    arm = np.zeros((6, 8, 8), bool)
    arm[2:5, 0:2, 4:8] = True  # enters on frame 2 and leaves after frame 4, above the other person (a mask under 5 px counts as absent)
    r = masked.mask_report_arrays([full, arm], ["A", "Arm"], external={1})
    assert r["warnings"] == [] and r["notes"] == ["Arm: manual mask on frames 2-4 of 6"] and r["first_seen"] == [0, 2]
    empty = masked.mask_report_arrays([full, np.zeros_like(full)], ["A", "Arm"], external={1})
    assert empty["warnings"] == ["Arm: the tracker found nothing. Check the box and the frame it is on."]


def test_track_helpers_map_frames_scale_boxes_pad_and_merge_directions():
    from backend.swap import track
    assert track.clip_frame(184, 165, 30.0, 39) == 15 and track.clip_frame(100, 165, 30.0, 39) == 0 and track.clip_frame(999, 165, 30.0, 39) == 38
    assert track.scale_box([10, 20, 30, 40], (720, 1280), (360, 640)) == [5.0, 10.0, 15.0, 20.0]
    on = np.full((2, 2), True)
    m = track.merge_directions([on, None, on], [on, on], 6, 3, (2, 2))  # frames 3,4,5 forward (4 empty) and 3,2 backward
    assert m.shape == (6, 2, 2) and [bool(x.any()) for x in m] == [False, False, True, True, False, True]
    assert [len(track.pad_masks(np.zeros((n, 2, 2), bool))) for n in (5, 19, 22, 23)] == [5, 22, 22, 39]


def test_mask_video_is_padded_to_the_h3_grid_and_stays_binary():
    from backend.swap import track
    m = np.zeros((19, 64, 64), bool)
    m[:, 10:40, 20:50] = True
    with tempfile.TemporaryDirectory() as d:
        dest = Path(d) / "m.mp4"
        assert track.write_mask_video(m, dest, scenes.ffmpeg_exe()) == 22 and scenes.count_frames(str(dest)) == 22
        cap = cv2.VideoCapture(str(dest))
        ok, img = cap.read()
        cap.release()
        assert ok and img[25, 35].mean() > 240 and img[2, 2].mean() < 15


def test_lost_spans_and_suggested_cuts_follow_where_a_person_disappears():
    import numpy as np

    present = np.zeros((40, 8, 8), bool)
    present[:10, 2:6, 2:6] = True      # found on frames 0-9
    present[25:, 2:6, 2:6] = True      # lost 10-24, found again from 25
    rep = masked.mask_report_arrays([present], ["Raul"])
    assert rep["lost_spans"] == [[[10, 24]]]
    # 24 fps scene of 40 frames starting at source frame 100, source also 24 fps: cut where he goes (110) and where he is back (125)
    assert masked.suggest_cuts(rep["lost_spans"], 40, 100, 139, 24.0) == [110, 125]
    # a gap of a few frames is flicker, and a cut right at the scene's edge makes a part too short to render
    assert masked.suggest_cuts([[[10, 13]]], 40, 100, 139, 24.0) == []
    assert masked.suggest_cuts([[[1, 30]]], 40, 100, 139, 24.0) == [131]
    # a 30 fps source: scene-local 24 fps frames map to more source frames
    assert masked.suggest_cuts([[[12, 30]]], 60, 0, 74, 30.0) == [15, 39]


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
