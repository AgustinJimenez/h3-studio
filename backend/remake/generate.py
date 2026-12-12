"""Generate a Remake clip (Viggle Remake, Swap mode) from the source frames start..end and up to 4 pinned edited frames, and assemble the film."""

from __future__ import annotations

import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from ..swap import scenes
from . import media, store as remake_store

MODEL = "viggle_remake"
DEFAULT_ACTION = "performing the same movements with the same timing as the source"


def size_for_project(project: dict[str, Any]) -> tuple[int, int]:
    pixels = remake_store.QUALITY_PIXELS.get(project["settings"].get("quality"), remake_store.QUALITY_PIXELS["preview"])
    return media.size_for(project["source"]["width"], project["source"]["height"], pixels)


def pin_positions(clip: dict[str, Any], frames: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any]]]:
    """(1-based position inside the clip, frame) for each pinned frame, in time order. WanGP counts positions from 1."""
    return sorted(((f["frame"] - clip["start"] + 1, f) for f in frames), key=lambda t: t[0])


def _subjects(project: dict[str, Any], pins: list[tuple[int, dict[str, Any]]]) -> list[dict[str, Any]]:
    """The distinct people in the pinned frames, in order of first appearance: name, look, the pictures they are in, who they replace."""
    cast = {c["id"]: c for c in project.get("cast") or []}
    out: list[dict[str, Any]] = []
    for k, (_, frame) in enumerate(pins, start=1):
        for person in frame.get("people") or [{}]:
            cid = person.get("cast_id") or ""
            name = (cast.get(cid, {}).get("name") or person.get("label") or "the new person").strip()
            entry = next((s for s in out if s["key"] == (cid or name)), None)
            if entry is None:
                entry = {"key": cid or name, "name": name, "look": (cast.get(cid, {}).get("description") or "").strip().rstrip("."),
                         "pictures": [], "replaces": (person.get("label") or "").strip()}
                out.append(entry)
            if k not in entry["pictures"]:
                entry["pictures"].append(k)
    return out


def _tags(numbers: list[int]) -> str:
    tags = [f"<Picture {n}>" for n in numbers]
    return tags[0] if len(tags) == 1 else ", ".join(tags[:-1]) + " and " + tags[-1]


def build_prompt(project: dict[str, Any], clip: dict[str, Any], pins: list[tuple[int, dict[str, Any]]]) -> str:
    """The six sections Viggle Remake expects (same structure the Santi test used), written from the pins, the cast and the clip's action text."""
    src = (project["settings"].get("source_description") or "a continuous take").strip().rstrip(".")
    action = (clip.get("action") or "").strip().rstrip(".") or DEFAULT_ACTION
    subjects = _subjects(project, pins)
    lines = [f"<Video 1> is the source video: {src}."]
    for k, (pos, _) in enumerate(pins, start=1):
        lines.append(f"<Picture {k}> is a frame of the target video, exactly as the target video shows it at about {media.timestamp(pos - 1)}.")
    for n, s in enumerate(subjects, start=1):
        look = f": {s['look']}" if s["look"] else ""
        repl = f" {s['name']} replaces {s['replaces']}." if s["replaces"] else ""
        lines.append(f"<Subject {n}> is {s['name']} in {_tags(s['pictures'])}{look}.{repl}")
    names = " and ".join(f"<Subject {n}>" for n in range(1, len(subjects) + 1)) or "the new people"
    retention = ["<Video 1> (source video editing): fully_preserved - the camera, the scene, the light and the timing of every movement."]
    for k in range(1, len(pins) + 1):
        retention.append(f"<Picture {k}> (a frame of the target video): fully_preserved - the people, faces, clothing, background, framing and lighting "
                         f"are taken from <Picture {k}>.")
    for n, s in enumerate(subjects, start=1):
        retention.append(f"<Subject {n}> (appears in [Shot 1]): fully_preserved - the face, hair and clothes of {s['name']} stay identical in every frame.")
    beats = " ".join(f"At {media.timestamp(pos - 1)} {names} match {'<Picture ' + str(k) + '>'}." for k, (pos, _) in enumerate(pins, start=1))
    return "\n\n".join([
        "subject_definitions:\n" + "\n".join(lines),
        f"summary:\n[video editing + character replacement] The people in the source become {names}, {action}. "
        "The shot, camera, scene and sound of <Video 1> are kept.",
        "retention_analysis:\n" + "\n".join(retention),
        f"detailed_description:\nRealistic footage matching <Video 1>.\n[Shot 1] {names} {action}. {beats}",
        "overall_soundscape:\nThe soundtrack of <Video 1>, unchanged.",
        "non_diegetic_music:\nN/A",
    ])


def build_settings(clip_video: str, image_refs: list[str], positions: list[int], prompt: str, width: int, height: int, length: int, seed: int,
                   output_name: str) -> dict[str, Any]:
    return {"model_type": MODEL, "prompt": prompt, "video_guide": str(clip_video), "image_refs": [str(p) for p in image_refs],
            "video_prompt_type": "FIVU", "frames_positions": " ".join(str(p) for p in positions), "resolution": f"{width}x{height}",
            "video_length": int(length), "sliding_window_size": media.window_for(length), "seed": int(seed), "output_filename": output_name}


def ensure_work_copy(project: dict[str, Any], width: int, height: int) -> Path:
    dest = Path(remake_store.project_dir(project)) / "source" / f"work_{width}x{height}.mp4"
    if not dest.is_file():
        media.work_copy(project["source"]["original"], str(dest), width, height)
    return dest


def start_clip(project_id: str, clip_id: str, *, store_mod: Any, job_store: Any) -> None:
    """Queue the two jobs for one clip: cut the source slice (a callable job), then Viggle Remake (a WanGP job)."""
    project = store_mod.find(project_id)
    clip = store_mod.get_clip(project, clip_id)
    width, height = size_for_project(project)
    pins = pin_positions(clip, [store_mod.get_frame(project, fid) for fid in clip["pins"]])
    real = clip["end"] - clip["start"]
    length = media.padded_length(real)
    run_id = uuid.uuid4().hex[:8]
    base = Path(store_mod.project_dir(project)) / "clips"
    guide = base / f"{clip_id}_{run_id}_source.mp4"
    raw_out = base / f"{clip_id}_{run_id}_raw.mp4"
    out = base / f"{clip_id}_{run_id}.mp4"
    seed = int(clip.get("seed") if clip.get("seed") is not None else project["settings"]["seed"])
    t0 = time.time()
    prompt = build_prompt(project, clip, pins)
    pictures: list[str] = []
    positions = [pos for pos, _ in pins]

    def fail(message: str) -> None:
        store_mod.update_clip(project_id, clip_id, status="failed", error=message, job_id=None)

    def prepare(_dest: Path) -> Path:
        store_mod.update_clip(project_id, clip_id, status="running", error=None)
        work = ensure_work_copy(store_mod.find(project_id), width, height)
        media.cut_padded(str(work), str(guide), clip["start"], real, length)
        for k, (_, frame) in enumerate(pins, start=1):
            dst = base / f"{clip_id}_{run_id}_pin{k}.png"
            media.resize_png(store_mod.chosen_take(frame)["path"], str(dst), width, height)
            pictures.append(str(dst))
        return guide

    def on_prepared(status: str, output_path: Any = None, error: str | None = None, duration_seconds: float | None = None) -> None:
        if status != "done":
            return fail(error or "preparing the clip failed")
        settings = build_settings(str(guide), pictures, positions, prompt, width, height, length, seed, f"remake_{clip_id[:8]}")
        job_store.submit(settings, raw_out, on_remake_done, on_queued=lambda jid: store_mod.update_clip(project_id, clip_id, status="queued", job_id=jid),
                         on_running=lambda: store_mod.update_clip(project_id, clip_id, status="running"))

    def on_remake_done(status: str, output_path: Any = None, error: str | None = None, duration_seconds: float | None = None) -> None:
        if status != "done":
            return fail(error or "Viggle Remake failed")
        try:
            trimmed = base / f"{clip_id}_{run_id}_noaudio.mp4"
            scenes.cut_frames(str(raw_out), str(trimmed), 0, real)
            audio = base / f"{clip_id}_{run_id}.m4a"
            has_audio = media.slice_audio(project["source"]["original"], str(audio), clip["start"], real)
            media.mux(str(trimmed), str(audio) if has_audio else None, str(out), real)
            run = {"id": run_id, "created_at": time.time(), "output_path": str(out), "seconds": round(time.time() - t0, 1), "width": width, "height": height,
                   "seed": seed, "frames": real, "pins": [f["id"] for _, f in pins], "prompt": prompt}

            def finish(p: dict[str, Any]) -> None:
                c = store_mod.get_clip(p, clip_id)
                c["runs"] = list(c.get("runs") or []) + [run]
                c.update(status="done", error=None, job_id=None, output_path=str(out))
            store_mod.mutate(project_id, finish)
        except Exception as exc:  # noqa: BLE001
            fail(f"finishing the clip failed: {exc}")

    job_store.submit_callable(prepare, base / "unused.mp4", on_prepared,
                              on_queued=lambda jid: store_mod.update_clip(project_id, clip_id, status="queued", job_id=jid, error=None))


def assemble(project_id: str, *, store_mod: Any) -> Path:
    """The whole film at the project's size: each finished clip where it sits, the original footage in between, the source audio under it."""
    project = store_mod.find(project_id)
    width, height = size_for_project(project)
    work = ensure_work_copy(project, width, height)
    total = scenes.count_frames(str(work))
    clips = sorted((c for c in project["clips"] if c.get("output_path") and Path(c["output_path"]).is_file()), key=lambda c: c["start"])
    base = Path(store_mod.project_dir(project)) / "final"
    parts: list[Path] = []
    cursor = 0

    def add_original(a: int, b: int) -> None:
        if b > a:
            p = base / f"part_{len(parts):03d}.mp4"
            scenes.cut_frames(str(work), str(p), a, b - a)
            parts.append(p)

    for c in clips:
        start, end = max(c["start"], cursor), min(c["end"], total)
        add_original(cursor, start)
        p = base / f"part_{len(parts):03d}.mp4"
        media.run(["-i", c["output_path"], "-vf", f"scale={width}:{height}:flags=lanczos,fps={media.FPS}", "-an", "-c:v", "libx264", "-crf", "14",
                   "-pix_fmt", "yuv420p", str(p)])
        skip = start - c["start"]
        if skip or end - start != c["end"] - c["start"]:  # an overlapped clip loses its first frames; a clip past the end loses its last
            q = base / f"part_{len(parts):03d}_cut.mp4"
            scenes.cut_frames(str(p), str(q), skip, end - start)
            p = q
        parts.append(p)
        cursor = end
    add_original(cursor, total)
    listing = base / "parts.txt"
    listing.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts), encoding="utf-8")
    joined = base / "joined.mp4"
    media.run(["-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined)])
    audio = base / "audio.m4a"
    has_audio = media.slice_audio(project["source"]["original"], str(audio), 0, total)
    final = base / f"{remake_store._slug(project['title'])}.mp4"
    media.mux(str(joined), str(audio) if has_audio else None, str(final), total)
    for p in parts:
        p.unlink(missing_ok=True)
    return final
