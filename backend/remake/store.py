"""Remake projects on disk (Viggle Remake: re-cast people in a video from a few edited frames).

Layout: data/remakes/<slug>-<id8>/config.json plus source/ (the upload and a 24 fps copy), refs/ (reference images), frames/ (the picked
frames and their edited takes), clips/ (generated clips) and final/. One RLock guards every read-modify-write.
"""

from __future__ import annotations

import json
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent / "data" / "remakes"
_LOCK = threading.RLock()
SUBDIRS = ("source", "refs", "frames", "clips", "final")
QUALITY_PIXELS = {"preview": 400_000, "final": 942_080}  # WanGP's Viggle Remake budget is 1280x736 = 942,080 px
MAX_PINS = 4  # Viggle Remake takes 1 to 4 painted frames per generation


class NotFound(Exception):
    pass


def _slug(text: str) -> str:
    return (re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "remake")[:40]


def project_dir(project: dict[str, Any]) -> Path:
    return ROOT / project["folder"]


def new_project(title: str, source: dict[str, Any]) -> dict[str, Any]:
    pid = uuid.uuid4().hex
    project = {
        "id": pid, "title": title or "Remake", "created_at": time.time(), "folder": f"{_slug(title)}-{pid[:8]}",
        "source": dict(source),
        "settings": {"quality": "preview", "seed": 42, "source_description": ""},
        "cast": [], "refs": [], "frames": [], "clips": [], "final": {"path": None, "status": "none", "error": None},
    }
    with _LOCK:
        for sub in SUBDIRS:
            (project_dir(project) / sub).mkdir(parents=True, exist_ok=True)
        save(project)
    return project


def save(project: dict[str, Any]) -> None:
    with _LOCK:
        path = project_dir(project) / "config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(project, indent=2), encoding="utf-8")
        tmp.replace(path)


def load_all() -> list[dict[str, Any]]:
    with _LOCK:
        ROOT.mkdir(parents=True, exist_ok=True)
        out = []
        for entry in ROOT.iterdir():
            cfg = entry / "config.json"
            if entry.is_dir() and cfg.exists():
                try:
                    out.append(json.loads(cfg.read_text(encoding="utf-8")))
                except json.JSONDecodeError:
                    continue
        out.sort(key=lambda p: p.get("created_at", 0), reverse=True)
        return out


def find(project_id: str) -> dict[str, Any]:
    for p in load_all():
        if p["id"] == project_id:
            return p
    raise NotFound(project_id)


def delete(project_id: str) -> None:
    with _LOCK:
        project = find(project_id)
        shutil.rmtree(project_dir(project), ignore_errors=True)


def mutate(project_id: str, fn: Callable[[dict[str, Any]], Any]) -> Any:
    """Read, change and save one project under the lock; returns what fn returns."""
    with _LOCK:
        project = find(project_id)
        result = fn(project)
        save(project)
        return result


def get_frame(project: dict[str, Any], frame_id: str) -> dict[str, Any]:
    for f in project["frames"]:
        if f["id"] == frame_id:
            return f
    raise NotFound(frame_id)


def get_clip(project: dict[str, Any], clip_id: str) -> dict[str, Any]:
    for c in project["clips"]:
        if c["id"] == clip_id:
            return c
    raise NotFound(clip_id)


def update_frame(project_id: str, frame_id: str, **fields: Any) -> dict[str, Any]:
    def go(p: dict[str, Any]) -> dict[str, Any]:
        f = get_frame(p, frame_id)
        f.update(fields)
        return f
    return mutate(project_id, go)


def update_clip(project_id: str, clip_id: str, **fields: Any) -> dict[str, Any]:
    def go(p: dict[str, Any]) -> dict[str, Any]:
        c = get_clip(p, clip_id)
        c.update(fields)
        return c
    return mutate(project_id, go)


def chosen_take(frame: dict[str, Any]) -> dict[str, Any] | None:
    """The take the user picked for a frame (the first one when none is picked), or None while it has no takes."""
    takes = frame.get("takes") or []
    pick = next((t for t in takes if t["id"] == frame.get("chosen")), None)
    return pick or (takes[0] if takes else None)


def validate_pins(project: dict[str, Any], start: int, end: int, pin_ids: list[str]) -> list[str]:
    """Problems with a clip's pinned frames (empty list = fine): at most 4, each inside the clip and with an edited take."""
    problems: list[str] = []
    if len(pin_ids) > MAX_PINS:
        problems.append(f"a clip takes at most {MAX_PINS} pinned frames")
    seen: set[int] = set()
    for fid in pin_ids:
        try:
            f = get_frame(project, fid)
        except NotFound:
            problems.append(f"unknown frame {fid}")
            continue
        if not (start <= f["frame"] < end):
            problems.append(f"frame {f['frame']} is outside the clip ({start}-{end - 1})")
        if f["frame"] in seen:
            problems.append(f"frame {f['frame']} is pinned twice")
        seen.add(f["frame"])
        if not chosen_take(f):
            problems.append(f"frame {f['frame']} has no edited take yet")
    return problems
