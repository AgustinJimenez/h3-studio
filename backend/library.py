"""The shared asset library: characters and places saved once and reused by any video.

A library entry is a character/place record (name, kind, descriptions, retention, image settings, references) whose
reference files are COPIED into data/library/files/<entry id>/, so deleting the video it came from never breaks it. A
video character added from the library keeps its own record (the prompt code is unchanged) plus `library_id`; it can
be refreshed from the entry, or push its own changes back to it.
"""

from __future__ import annotations

import json
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent / "data" / "library"
INDEX = ROOT / "library.json"
FILES = ROOT / "files"
_LOCK = threading.RLock()

# What an entry carries over from / into a video character.
FIELDS = ("name", "kind", "identity_description", "wardrobe_notes", "retention", "image_gen")


class NotFound(KeyError):
    pass


def _load() -> list[dict[str, Any]]:
    if not INDEX.exists():
        return []
    try:
        return json.loads(INDEX.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []


def _save(entries: list[dict[str, Any]]) -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    INDEX.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")


def list_entries() -> list[dict[str, Any]]:
    with _LOCK:
        return _load()


def find(entry_id: str) -> dict[str, Any]:
    with _LOCK:
        for entry in _load():
            if entry["id"] == entry_id:
                return entry
    raise NotFound(entry_id)


def _copy_references(entry_id: str, references: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copies every reference file into the entry's own folder (missing files are skipped) and returns the new list."""
    folder = FILES / entry_id
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for ref in references:
        src = Path(ref.get("path") or "")
        if not src.is_file():
            continue
        dest = folder / f"{uuid.uuid4().hex[:6]}_{src.name}"
        shutil.copy2(src, dest)
        out.append({"id": uuid.uuid4().hex, "type": ref.get("type") or "image", "path": str(dest).replace("\\", "/"),
                    "note": ref.get("note") or "", "depth_transfer": bool(ref.get("depth_transfer"))})
    return out


def save_character(character: dict[str, Any]) -> dict[str, Any]:
    """A new library entry from a video character (files copied)."""
    with _LOCK:
        entry_id = uuid.uuid4().hex
        entry = {"id": entry_id, **{k: character.get(k) for k in FIELDS},
                 "references": _copy_references(entry_id, character.get("references") or [])}
        entries = _load()
        entries.append(entry)
        _save(entries)
        return entry


def update_from_character(entry_id: str, character: dict[str, Any]) -> dict[str, Any]:
    """Replaces an entry's fields and references with a video character's: references already in the library are kept
    as they are, new ones are copied in. Old copies are left on disk (another video's linked character may still use
    them until it is refreshed)."""
    with _LOCK:
        entries = _load()
        entry = next((e for e in entries if e["id"] == entry_id), None)
        if entry is None:
            raise NotFound(entry_id)
        old_paths = {r["path"] for r in entry.get("references") or []}
        keep = [r for r in character.get("references") or [] if r.get("path") in old_paths]
        fresh = _copy_references(entry_id, [r for r in character.get("references") or [] if r.get("path") not in old_paths])
        entry.update({k: character.get(k) for k in FIELDS})
        entry["references"] = [{**r} for r in keep] + fresh
        _save(entries)
        return entry


def delete(entry_id: str) -> None:
    with _LOCK:
        entries = _load()
        if not any(e["id"] == entry_id for e in entries):
            raise NotFound(entry_id)
        _save([e for e in entries if e["id"] != entry_id])
        shutil.rmtree(FILES / entry_id, ignore_errors=True)


def as_character_fields(entry: dict[str, Any]) -> dict[str, Any]:
    """The fields a linked video character takes from the entry (references point at the library's own files)."""
    return {**{k: entry.get(k) for k in FIELDS if entry.get(k) is not None},
            "references": [{**r, "id": uuid.uuid4().hex} for r in entry.get("references") or []],
            "library_id": entry["id"]}
