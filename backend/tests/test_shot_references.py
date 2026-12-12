from __future__ import annotations

from backend import prompt


def _video() -> dict:
    return {
        "id": "v1", "title": "t", "template_settings": {}, "base_prompt": {},
        "characters": [
            {"id": "m", "kind": "person", "name": "Markos", "identity_description": "a heavy-set man",
             "references": [{"type": "image", "path": "markos.png", "note": ""}]},
            {"id": "k", "kind": "environment", "name": "Kitchen", "identity_description": "an old kitchen",
             "references": [{"type": "image", "path": "kitchen.png", "note": ""}]},
        ],
    }


def _clip(**kw) -> dict:
    return {"id": "c1", "order": 0, "shot_prompt": "He aims.", "seed": 5, "video_length": 124, **kw}


def _section(prompt_text: str, name: str) -> str:
    return prompt_text.split(f"{name}:\n", 1)[1].split("\n\n", 1)[0].split("\nsummary:", 1)[0]


def test_without_shot_references_nothing_changes():
    s = prompt.build_generation_settings(_video(), _clip())
    assert s["image_refs"] == ["markos.png", "kitchen.png"]
    assert "shot only" not in s["prompt"]


def test_shot_references_come_after_every_character_and_keep_their_numbers():
    s = prompt.build_generation_settings(_video(), _clip(shot_references=[{"id": "r1", "path": "layout.png", "note": "the wall behind her"}]))
    assert s["image_refs"] == ["markos.png", "kitchen.png", "layout.png"]
    defs = s["prompt"]
    assert "<Subject 1> is Markos, whose identity comes from <Picture 1>" in defs
    assert "<Subject 2> is the Kitchen environment in <Picture 2>" in defs
    assert "<Picture 3> is a reference image for this shot only: the wall behind her." in defs
    assert "<Subject 3>" not in defs  # a shot reference is not a subject
    assert "<Picture 3> (shot reference): attribute_transfer - the wall behind her." in defs


def test_shot_references_are_not_counted_as_people_and_keep_backgrounds():
    v = _video()
    v["characters"] = v["characters"][:1]  # Markos only
    s = prompt.build_generation_settings(v, _clip(shot_references=[{"path": "prop.png", "note": ""}]))
    assert "EXACTLY ONE Markos exists in this scene, one person total" in s["prompt"]
    assert s["remove_background_images_ref"] == 0
    assert "<Picture 2> is a reference image for this shot only: a visual reference for this shot." in s["prompt"]


def test_a_shot_reference_without_a_path_is_ignored():
    s = prompt.build_generation_settings(_video(), _clip(shot_references=[{"path": "  ", "note": "x"}]))
    assert s["image_refs"] == ["markos.png", "kitchen.png"]


def test_places_are_not_counted_as_people():
    s = prompt.build_generation_settings(_video(), _clip())
    assert "EXACTLY ONE Markos exists in this scene, one person total" in s["prompt"]
    assert "Kitchen exists" not in s["prompt"]


def test_a_clip_can_be_a_video_shot_reference():
    s = prompt.build_generation_settings(_video(), _clip(shot_references=[{"path": "clip1.mp4", "note": "his swaying and the handheld drift"}]))
    assert s["image_refs"] == ["markos.png", "kitchen.png"]
    assert s["video_guide"] == "clip1.mp4"
    assert "<Video 1> is a reference video for this shot only: his swaying and the handheld drift." in s["prompt"]
    assert "<Video 1> (shot reference): attribute_transfer - his swaying and the handheld drift." in s["prompt"]


def test_shot_reference_type_is_guessed_from_the_file_when_missing():
    assert prompt.shot_reference_type({"path": "a.MP4"}) == "video"
    assert prompt.shot_reference_type({"path": "a.png"}) == "image"
    assert prompt.shot_reference_type({"path": "a.mp4", "type": "image"}) == "image"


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
