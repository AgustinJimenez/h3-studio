"""HTTP routes for Remake projects (/remakes)."""

from __future__ import annotations

import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from ..swap import scenes
from . import edit, generate, media, segment, store

router = APIRouter()

_job_store: Any = None
_release_wangp: Callable[[], None] = lambda: None
_client_factory: Callable[[], Any] | None = None
_qwen_factory: Callable[..., Any] | None = None  # tests put a fake image editor here
_session: Any = None  # the WanGP session, for the Ideogram painter
EDIT_PIXELS = 1_200_000  # frames are edited at about 1.2 MP (Qwen); they are scaled down to the clip's size when a clip is generated
ACTIVE = ("queued", "running")


def set_job_store(js: Any, release_wangp: Callable[[], None] | None = None, client_factory: Callable[[], Any] | None = None, session: Any = None) -> None:
    global _job_store, _release_wangp, _client_factory, _session
    if session is not None:
        _session = session
    _job_store = js
    if release_wangp is not None:
        _release_wangp = release_wangp
    if client_factory is not None:
        _client_factory = client_factory


def media_url(path: str | None) -> str | None:
    if not path:
        return None
    try:
        rel = Path(path).resolve().relative_to(store.ROOT.resolve())
    except ValueError:
        return None
    stamp = int(Path(path).stat().st_mtime) if Path(path).exists() else 0
    return f"/remake-media/{rel.as_posix()}?v={stamp}"


def view(project: dict[str, Any]) -> dict[str, Any]:
    w, h = generate.size_for_project(project)
    frames = []
    for f in project["frames"]:
        takes = [{**t, "url": media_url(t["path"])} for t in f.get("takes") or []]
        chosen = store.chosen_take(f)
        frames.append({**f, "image_url": media_url(f["image_path"]), "takes": takes, "chosen": chosen["id"] if chosen else None,
                       "mask_url": media_url(f.get("mask_preview"))})
    clips = []
    for c in project["clips"]:
        problems = store.validate_pins(project, c["start"], c["end"], c.get("pins") or [])
        clips.append({**c, "output_url": media_url(c.get("output_path")), "problems": problems,
                      "length": media.padded_length(c["end"] - c["start"]), "runs": [{**r, "url": media_url(r["output_path"])} for r in c.get("runs") or []]})
    src = project["source"]
    return {**project, "refs": [{**r, "url": media_url(r["path"])} for r in project["refs"]], "frames": frames, "clips": clips,
            "cast": [{**c, "url": media_url(c.get("image_path"))} for c in project["cast"]],
            "source": {**src, "preview_url": media_url(src.get("preview")), "work_size": [w, h]},
            "final": {**project["final"], "url": media_url(project["final"].get("path"))}, "max_pins": store.MAX_PINS}


def _find(project_id: str) -> dict[str, Any]:
    try:
        return store.find(project_id)
    except store.NotFound:
        raise HTTPException(404, "remake project not found")


def _frame(project: dict[str, Any], frame_id: str) -> dict[str, Any]:
    try:
        return store.get_frame(project, frame_id)
    except store.NotFound:
        raise HTTPException(404, "frame not found")


def _clip(project: dict[str, Any], clip_id: str) -> dict[str, Any]:
    try:
        return store.get_clip(project, clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")


def _busy(item: dict[str, Any]) -> bool:
    return item.get("status") in ACTIVE


# ---------------------------------------------------------------- projects --

@router.get("/remakes")
def list_remakes() -> list[dict[str, Any]]:
    return [view(p) for p in store.load_all()]


@router.post("/remakes")
async def create_remake(title: str = Form(""), file: UploadFile = File(...)) -> dict[str, Any]:
    suffix = Path(file.filename or "video.mp4").suffix or ".mp4"
    tmp = store.ROOT / f"upload_{uuid.uuid4().hex}{suffix}"
    store.ROOT.mkdir(parents=True, exist_ok=True)
    with tmp.open("wb") as fh:
        shutil.copyfileobj(file.file, fh)
    try:
        info = media.probe(str(tmp))
        if not info["width"] or not info["frames"]:
            raise HTTPException(400, "that file is not a readable video")
        project = store.new_project(title or Path(file.filename or "Remake").stem, {})
        src_dir = store.project_dir(project) / "source"
        original = src_dir / f"original{suffix}"
        shutil.move(str(tmp), original)
        preview = src_dir / "preview.mp4"
        media.preview_copy(str(original), str(preview))
        w, h = media.size_for(info["width"], info["height"], store.QUALITY_PIXELS[project["settings"]["quality"]])
        work = generate.ensure_work_copy({**project, "source": {"original": str(original), "width": info["width"], "height": info["height"]}}, w, h)

        def go(p: dict[str, Any]) -> None:
            p["source"] = {"original": str(original), "preview": str(preview), "width": info["width"], "height": info["height"],
                           "fps": media.FPS, "frames": scenes.count_frames(str(work)), "has_audio": info["has_audio"], "name": file.filename}
        store.mutate(project["id"], go)
        return view(store.find(project["id"]))
    finally:
        tmp.unlink(missing_ok=True)


@router.get("/remakes/{project_id}")
def get_remake(project_id: str) -> dict[str, Any]:
    return view(_find(project_id))


@router.delete("/remakes/{project_id}")
def delete_remake(project_id: str) -> dict[str, bool]:
    _find(project_id)
    store.delete(project_id)
    return {"ok": True}


class CastIn(BaseModel):
    id: str | None = None
    name: str
    description: str = ""
    image_path: str | None = None


class ProjectPatch(BaseModel):
    title: str | None = None
    quality: str | None = None
    seed: int | None = None
    source_description: str | None = None
    cast: list[CastIn] | None = None


@router.patch("/remakes/{project_id}")
def patch_remake(project_id: str, body: ProjectPatch) -> dict[str, Any]:
    _find(project_id)

    def go(p: dict[str, Any]) -> None:
        if body.title is not None:
            p["title"] = body.title.strip() or p["title"]
        if body.quality is not None:
            if body.quality not in store.QUALITY_PIXELS:
                raise HTTPException(400, f"quality must be one of {', '.join(store.QUALITY_PIXELS)}")
            p["settings"]["quality"] = body.quality
        if body.seed is not None:
            p["settings"]["seed"] = body.seed
        if body.source_description is not None:
            p["settings"]["source_description"] = body.source_description.strip()
        if body.cast is not None:
            p["cast"] = [{"id": c.id or uuid.uuid4().hex[:8], "name": c.name.strip(), "description": c.description.strip(), "image_path": c.image_path}
                         for c in body.cast if c.name.strip()]
    store.mutate(project_id, go)
    return view(store.find(project_id))


# ------------------------------------------------------------------- refs --

@router.post("/remakes/{project_id}/refs")
async def add_ref(project_id: str, file: UploadFile = File(...), name: str = Form("")) -> dict[str, Any]:
    project = _find(project_id)
    ref_id = uuid.uuid4().hex[:8]
    dest = store.project_dir(project) / "refs" / f"{ref_id}{Path(file.filename or 'ref.png').suffix or '.png'}"
    with dest.open("wb") as fh:
        shutil.copyfileobj(file.file, fh)
    store.mutate(project_id, lambda p: p["refs"].append({"id": ref_id, "path": str(dest), "name": name or Path(file.filename or "").stem}))
    return view(store.find(project_id))


@router.delete("/remakes/{project_id}/refs/{ref_id}")
def delete_ref(project_id: str, ref_id: str) -> dict[str, Any]:
    _find(project_id)

    def go(p: dict[str, Any]) -> None:
        p["refs"] = [r for r in p["refs"] if r["id"] != ref_id]
        for f in p["frames"]:
            f["ref_ids"] = [i for i in f.get("ref_ids") or [] if i != ref_id]
            for person in f.get("people") or []:
                person["ref_ids"] = [i for i in person.get("ref_ids") or [] if i != ref_id]
    store.mutate(project_id, go)
    return view(store.find(project_id))


# ----------------------------------------------------------------- frames --

class FrameIn(BaseModel):
    frame: int


class PersonIn(BaseModel):
    id: str | None = None
    label: str = ""
    box: list[float] | None = None  # x1, y1, x2, y2 in the frame image's pixels
    text: str = ""  # SAM text when there is no box
    select: str = "largest"
    index: int = 0
    cast_id: str | None = None
    ref_ids: list[str] = []
    prompt: str = ""


class FramePatch(BaseModel):
    prompt: str | None = None
    ref_ids: list[str] | None = None
    people: list[PersonIn] | None = None
    chosen: str | None = None


@router.post("/remakes/{project_id}/frames")
def add_frame(project_id: str, body: FrameIn) -> dict[str, Any]:
    project = _find(project_id)
    total = int(project["source"]["frames"])
    if not (0 <= body.frame < total):
        raise HTTPException(400, f"frame must be between 0 and {total - 1}")
    if any(f["frame"] == body.frame for f in project["frames"]):
        raise HTTPException(400, f"frame {body.frame} is already picked")
    fid = uuid.uuid4().hex[:8]
    w, h = media.size_for(project["source"]["width"], project["source"]["height"], EDIT_PIXELS)
    dest = store.project_dir(project) / "frames" / f"{fid}.png"
    try:
        media.extract_frame_hq(project["source"]["original"], body.frame, str(dest), w, h)
    except RuntimeError as exc:
        raise HTTPException(400, str(exc))
    if not dest.is_file():
        raise HTTPException(400, f"could not read frame {body.frame}")
    entry = {"id": fid, "frame": body.frame, "image_path": str(dest), "width": w, "height": h, "prompt": "", "ref_ids": [], "people": [],
             "takes": [], "chosen": None, "status": "draft", "job_id": None, "error": None, "mask_preview": None, "created_at": time.time()}
    store.mutate(project_id, lambda p: (p["frames"].append(entry), p["frames"].sort(key=lambda f: f["frame"])))
    return view(store.find(project_id))


@router.patch("/remakes/{project_id}/frames/{frame_id}")
def patch_frame(project_id: str, frame_id: str, body: FramePatch) -> dict[str, Any]:
    _frame(_find(project_id), frame_id)

    def go(p: dict[str, Any]) -> None:
        f = store.get_frame(p, frame_id)
        if body.prompt is not None:
            f["prompt"] = body.prompt
        if body.ref_ids is not None:
            f["ref_ids"] = [i for i in body.ref_ids if any(r["id"] == i for r in p["refs"])]
        if body.people is not None:
            f["people"] = [{**x.model_dump(), "id": x.id or uuid.uuid4().hex[:6]} for x in body.people]
            f["mask_preview"] = None
        if body.chosen is not None:
            if not any(t["id"] == body.chosen for t in f.get("takes") or []):
                raise HTTPException(400, "that take does not exist")
            f["chosen"] = body.chosen
    store.mutate(project_id, go)
    return view(store.find(project_id))


@router.delete("/remakes/{project_id}/frames/{frame_id}")
def delete_frame(project_id: str, frame_id: str) -> dict[str, Any]:
    project = _find(project_id)
    _frame(project, frame_id)
    if any(frame_id in (c.get("pins") or []) for c in project["clips"]):
        raise HTTPException(409, "that frame is pinned in a clip; unpin it first")

    def go(p: dict[str, Any]) -> None:
        p["frames"] = [f for f in p["frames"] if f["id"] != frame_id]
    store.mutate(project_id, go)
    return view(store.find(project_id))


class EditIn(BaseModel):
    count: int = 1
    seed: int | None = None
    painter: str = "qwen"  # "qwen" (ComfyUI Qwen edit) or "ideogram" (WanGP Ideogram 4.6 Dev)


@router.post("/remakes/{project_id}/frames/{frame_id}/edit")
def edit_frame(project_id: str, frame_id: str, body: EditIn) -> dict[str, Any]:
    project = _find(project_id)
    frame = _frame(project, frame_id)
    if _job_store is None:
        raise HTTPException(503, "the job queue is not ready")
    if _busy(frame):
        raise HTTPException(409, "this frame is already being edited")
    if not (frame.get("prompt") or "").strip() and not frame.get("people"):
        raise HTTPException(400, "write a prompt, or add the people to replace")
    if not frame.get("ref_ids") and not any(p.get("ref_ids") for p in frame.get("people") or []):
        raise HTTPException(400, "pick at least one reference image")
    edit.start(project_id, frame_id, store_mod=store, job_store=_job_store, release_wangp=_release_wangp, count=body.count, seed=body.seed,
               client_factory=_client_factory, qwen_factory=_qwen_factory,
               painter=body.painter if body.painter in ("qwen", "ideogram") else "qwen", session=_session)
    return view(store.find(project_id))


@router.post("/remakes/{project_id}/frames/{frame_id}/masks")
def preview_masks(project_id: str, frame_id: str) -> dict[str, Any]:
    """Mask preview from the drawn boxes (SAM 2.1, a few seconds). People selected by text are checked when the edit runs."""
    project = _find(project_id)
    frame = _frame(project, frame_id)
    people = [p for p in frame.get("people") or [] if p.get("box")]
    if not people:
        raise HTTPException(400, "draw a box around at least one person first")
    if _job_store is not None and _job_store.snapshot():
        raise HTTPException(409, "the GPU is busy; try again when the queue is empty")
    _release_wangp()
    try:
        masks = segment.masks_from_boxes(Path(frame["image_path"]), [p["box"] for p in people])
    except segment.SegmentError as exc:
        raise HTTPException(500, str(exc))
    dest = store.project_dir(project) / "frames" / f"{frame_id}_masks.jpg"
    segment.overlay(Path(frame["image_path"]), masks, dest)
    store.update_frame(project_id, frame_id, mask_preview=str(dest))
    return view(store.find(project_id))


# ------------------------------------------------------------------ clips --

class ClipIn(BaseModel):
    start: int
    end: int  # exclusive
    pins: list[str] = []
    action: str = ""
    seed: int | None = None


class ClipPatch(BaseModel):
    start: int | None = None
    end: int | None = None
    pins: list[str] | None = None
    action: str | None = None
    seed: int | None = None


def _check_clip(project: dict[str, Any], start: int, end: int, pins: list[str], own: str | None = None) -> None:
    total = int(project["source"]["frames"])
    if not (0 <= start < end <= total):
        raise HTTPException(400, f"a clip must sit inside the video (0-{total})")
    problems = store.validate_pins(project, start, end, pins)
    for c in project["clips"]:
        if c["id"] != own and c["start"] < end and start < c["end"]:
            problems.append(f"it overlaps the clip at {c['start']}-{c['end']}")
    if problems:
        raise HTTPException(400, "; ".join(problems))


@router.post("/remakes/{project_id}/clips")
def add_clip(project_id: str, body: ClipIn) -> dict[str, Any]:
    project = _find(project_id)
    _check_clip(project, body.start, body.end, body.pins)
    entry = {"id": uuid.uuid4().hex[:8], "start": body.start, "end": body.end, "pins": list(body.pins), "action": body.action, "seed": body.seed,
             "status": "draft", "job_id": None, "error": None, "runs": [], "output_path": None, "created_at": time.time()}
    store.mutate(project_id, lambda p: (p["clips"].append(entry), p["clips"].sort(key=lambda c: c["start"])))
    return view(store.find(project_id))


@router.patch("/remakes/{project_id}/clips/{clip_id}")
def patch_clip(project_id: str, clip_id: str, body: ClipPatch) -> dict[str, Any]:
    project = _find(project_id)
    clip = _clip(project, clip_id)
    if _busy(clip):
        raise HTTPException(409, "this clip is being generated")
    start = clip["start"] if body.start is None else body.start
    end = clip["end"] if body.end is None else body.end
    pins = clip["pins"] if body.pins is None else body.pins
    _check_clip(project, start, end, pins, own=clip_id)

    def go(p: dict[str, Any]) -> None:
        c = store.get_clip(p, clip_id)
        c.update(start=start, end=end, pins=list(pins))
        if body.action is not None:
            c["action"] = body.action
        if body.seed is not None:
            c["seed"] = body.seed
        p["clips"].sort(key=lambda x: x["start"])
    store.mutate(project_id, go)
    return view(store.find(project_id))


@router.delete("/remakes/{project_id}/clips/{clip_id}")
def delete_clip(project_id: str, clip_id: str) -> dict[str, Any]:
    clip = _clip(_find(project_id), clip_id)
    if _busy(clip):
        raise HTTPException(409, "cancel the clip first")
    store.mutate(project_id, lambda p: p.update(clips=[c for c in p["clips"] if c["id"] != clip_id]))
    return view(store.find(project_id))


@router.post("/remakes/{project_id}/clips/{clip_id}/generate")
def generate_clip(project_id: str, clip_id: str) -> dict[str, Any]:
    project = _find(project_id)
    clip = _clip(project, clip_id)
    if _job_store is None:
        raise HTTPException(503, "the job queue is not ready")
    if _busy(clip):
        raise HTTPException(409, "this clip is already queued or running")
    if not clip.get("pins"):
        raise HTTPException(400, "pin at least one edited frame")
    problems = store.validate_pins(project, clip["start"], clip["end"], clip["pins"])
    if problems:
        raise HTTPException(400, "; ".join(problems))
    generate.start_clip(project_id, clip_id, store_mod=store, job_store=_job_store)
    return view(store.find(project_id))


@router.post("/remakes/{project_id}/clips/{clip_id}/cancel")
def cancel_clip(project_id: str, clip_id: str) -> dict[str, Any]:
    clip = _clip(_find(project_id), clip_id)
    if _job_store is not None and clip.get("job_id"):
        _job_store.cancel(clip["job_id"])
    store.update_clip(project_id, clip_id, status="draft", job_id=None)
    return view(store.find(project_id))


@router.post("/remakes/{project_id}/assemble")
def assemble_remake(project_id: str) -> dict[str, Any]:
    project = _find(project_id)
    if not any(c.get("output_path") for c in project["clips"]):
        raise HTTPException(400, "generate at least one clip first")
    try:
        final = generate.assemble(project_id, store_mod=store)
    except Exception as exc:  # noqa: BLE001
        store.mutate(project_id, lambda p: p["final"].update(status="failed", error=str(exc)))
        raise HTTPException(500, f"assembling failed: {exc}")
    store.mutate(project_id, lambda p: p["final"].update(path=str(final), status="done", error=None))
    return view(store.find(project_id))
