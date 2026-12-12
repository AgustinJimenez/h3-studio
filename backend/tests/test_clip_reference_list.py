from __future__ import annotations

from backend import prompt

MARKOS = {"id": "m", "name": "Markos", "kind": "person", "order": 0, "identity_description": "a heavy-set man", "wardrobe_notes": "",
          "retention": "fully_preserved",
          "references": [{"id": "m1", "type": "image", "path": "markos.png", "note": ""},
                         {"id": "m2", "type": "image", "path": "suit.png", "note": "wardrobe and outfit"},
                         {"id": "m3", "type": "audio", "path": "markos.wav", "note": ""}]}
KITCHEN = {"id": "k", "name": "Kitchen", "kind": "environment", "order": 1, "identity_description": "an old kitchen", "wardrobe_notes": "",
           "retention": "fully_preserved", "references": [{"id": "k1", "type": "image", "path": "kitchen.png", "note": ""}]}


def _video() -> dict:
    return {"id": "v", "title": "t", "characters": [MARKOS, KITCHEN], "template_settings": {"resolution": "1280x704"}, "base_prompt": {}}


def _clip(**kw) -> dict:
    return {"id": "c", "order": 0, "shot_prompt": "<Subject 1> waits.", "seed": 1, "video_length": 124, **kw}


def test_without_a_first_frame_the_characters_pictures_start_at_1_in_settings_order():
    video, clip = _video(), _clip()
    refs = prompt.clip_reference_list(video, clip)
    images = [i for i in refs["items"] if i["type"] == "image"]
    assert [i["tag"] for i in images] == ["<Picture 1>", "<Picture 2>", "<Picture 3>"]
    assert [i["path"] for i in images] == prompt.build_generation_settings(video, clip)["image_refs"]
    assert [i["role"] for i in images] == ["identity", "wardrobe and outfit", "the place"]
    assert images[0]["subject"] == "<Subject 1>" and images[2]["owner_kind"] == "place"
    assert refs["counts"] == {"image": 3, "video": 0, "audio": 1} and not refs["warnings"]


def test_a_first_frame_is_picture_1_and_shifts_every_character_picture_like_the_prompt_does():
    video, clip = _video(), _clip(start_frame_path="start.png")
    items = prompt.clip_reference_list(video, clip)["items"]
    assert items[0]["tag"] == "<Picture 1>" and items[0]["owner_kind"] == "first_frame"
    markos = next(i for i in items if i["path"] == "markos.png")
    assert markos["tag"] == "<Picture 2>"
    assert "identity comes from <Picture 2>" in prompt.build_generation_settings(video, clip)["prompt"]


def test_shot_references_come_after_the_cast_with_their_own_ids():
    clip = _clip(shot_references=[{"id": "s1", "path": "prop.png", "note": "the red box"}])
    items = prompt.clip_reference_list(_video(), clip)["items"]
    shot = items[-1]
    assert shot["owner_kind"] == "shot" and shot["ref_id"] == "s1" and shot["tag"] == "<Picture 4>" and shot["role"] == "the red box"


def test_a_clip_with_part_of_the_cast_numbers_only_that_part():
    items = prompt.clip_reference_list(_video(), _clip(active_character_ids=["k"]))["items"]
    assert [(i["tag"], i["path"]) for i in items] == [("<Picture 1>", "kitchen.png")]


def test_more_audio_than_pictures_is_flagged():
    voice_only = {**MARKOS, "references": [{"id": "a", "type": "audio", "path": "a.wav"}]}
    refs = prompt.clip_reference_list({**_video(), "characters": [voice_only]}, _clip())
    assert any("more audio" in w for w in refs["warnings"])


def test_a_chosen_last_frame_is_sent_as_the_end_image_after_the_first_frame():
    video, clip = _video(), _clip(start_frame_path="start.png", end_frame_path="end.png")
    s = prompt.build_generation_settings(video, clip)
    assert s["image_start"] == ["start.png"] and s["image_end"] == ["end.png"] and "S" in s["image_prompt_type"] and "E" in s["image_prompt_type"]
    items = prompt.clip_reference_list(video, clip)["items"]
    assert [(i["tag"], i["owner_kind"]) for i in items[:2]] == [("<Picture 1>", "first_frame"), ("<Picture 2>", "last_frame")]
    assert next(i for i in items if i["path"] == "markos.png")["tag"] == "<Picture 3>"


def test_a_photo_used_as_the_first_frame_is_not_also_sent_as_a_reference_in_that_clip():
    video, clip = _video(), _clip(start_frame_path="kitchen.png")
    s = prompt.build_generation_settings(video, clip)
    assert "kitchen.png" not in s["image_refs"] and s["image_start"] == ["kitchen.png"]
    paths = [i["path"] for i in prompt.clip_reference_list(video, clip)["items"]]
    assert paths.count("kitchen.png") == 1
    # other clips still get it
    assert "kitchen.png" in prompt.build_generation_settings(video, _clip())["image_refs"]


def test_a_character_photo_added_as_a_shot_reference_is_sent_once_as_the_shot_reference():
    clip = _clip(shot_references=[{"id": "s1", "path": "suit.png", "note": "the suit he wears here"}])
    s = prompt.build_generation_settings(_video(), clip)
    assert s["image_refs"].count("suit.png") == 1
    item = next(i for i in prompt.clip_reference_list(_video(), clip)["items"] if i["path"] == "suit.png")
    assert item["owner_kind"] == "shot" and item["role"] == "the suit he wears here"


def test_the_bridge_frame_wins_over_a_chosen_last_frame():
    s = prompt.build_generation_settings(_video(), _clip(end_frame_path="end.png"), bridge_end_frame_path="bridge.png")
    assert s["image_end"] == ["bridge.png"]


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
