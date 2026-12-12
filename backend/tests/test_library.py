from __future__ import annotations

import tempfile
from pathlib import Path

from backend import library


def _isolate() -> Path:
    root = Path(tempfile.mkdtemp())
    library.ROOT, library.INDEX, library.FILES = root, root / "library.json", root / "files"
    return root


def _character(tmp: Path, *names: str) -> dict:
    refs = []
    for n in names:
        (tmp / n).write_bytes(b"x")
        refs.append({"id": n, "type": "image", "path": str(tmp / n), "note": "wardrobe and outfit" if "suit" in n else ""})
    return {"name": "Markos", "kind": "person", "identity_description": "a heavy-set man", "wardrobe_notes": "jersey",
            "retention": "fully_preserved", "image_gen": {"provider": "h3still"}, "references": refs}


def test_saving_copies_the_reference_files_into_the_library():
    root = _isolate()
    src = Path(tempfile.mkdtemp())
    entry = library.save_character(_character(src, "markos.png", "suit.png"))
    paths = [Path(r["path"]) for r in entry["references"]]
    assert all(p.exists() and root in p.parents for p in paths)
    assert [r["note"] for r in entry["references"]] == ["", "wardrobe and outfit"]
    (src / "markos.png").unlink()  # the video's file going away does not break the library
    assert all(p.exists() for p in paths)


def test_a_linked_character_gets_the_library_files_and_its_id():
    _isolate()
    entry = library.save_character(_character(Path(tempfile.mkdtemp()), "markos.png"))
    fields = library.as_character_fields(entry)
    assert fields["library_id"] == entry["id"] and fields["references"][0]["path"] == entry["references"][0]["path"]
    assert fields["references"][0]["id"] != entry["references"][0]["id"]


def test_updating_keeps_library_files_and_copies_only_new_ones():
    _isolate()
    src = Path(tempfile.mkdtemp())
    entry = library.save_character(_character(src, "markos.png"))
    linked = library.as_character_fields(entry)
    (src / "hat.png").write_bytes(b"y")
    linked["references"].append({"id": "h", "type": "image", "path": str(src / "hat.png"), "note": ""})
    linked["wardrobe_notes"] = "a hat"
    updated = library.update_from_character(entry["id"], {**entry, **linked})
    assert updated["wardrobe_notes"] == "a hat" and len(updated["references"]) == 2
    assert updated["references"][0]["path"] == entry["references"][0]["path"]
    assert Path(updated["references"][1]["path"]).parent == library.FILES / entry["id"]


def test_deleting_removes_the_entry_and_its_files():
    _isolate()
    entry = library.save_character(_character(Path(tempfile.mkdtemp()), "markos.png"))
    library.delete(entry["id"])
    assert library.list_entries() == [] and not (library.FILES / entry["id"]).exists()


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
