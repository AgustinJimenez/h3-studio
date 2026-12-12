"""FastAPI backend for the clip-based H3 video editor (h3-studio).

This app is not standalone: it runs INSIDE WanGP's own .venv and imports
WanGP's shared.api module directly as source (not an installed package).
It needs a WanGP checkout on disk -- override its location via the
WANGP_ROOT env var if it isn't at the default path below.

Run from this repo's root with WanGP's own venv:
    E:\\repo\\wan2.1gp\\.venv\\Scripts\\python.exe -m uvicorn backend.main:app --reload --port 8787
"""

from __future__ import annotations

import copy
import json
import logging
import mimetypes
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# h3-studio and WanGP are sibling checkouts on disk, not nested -- this is a
# runtime dependency on WanGP's source tree + its .venv, not something git
# submodules can express (see AGENTS.md's move-to-h3-studio note).
WANGP_ROOT = Path(os.environ.get("WANGP_ROOT", r"E:\repo\wan2.1gp"))
if str(WANGP_ROOT) not in sys.path:
    sys.path.insert(0, str(WANGP_ROOT))

# WanGP always writes a fresh generation into this flat, session-wide
# staging dir first (shared.api.init's output_dir can't vary per task); the
# job watcher then moves the finished file into the owning video's own
# clips/ folder under store.VIDEOS_ROOT. Treat this as transient scratch
# space, not the source of truth for any clip's output.
STAGING_DIR = Path(__file__).resolve().parent / "outputs"
STAGING_DIR.mkdir(parents=True, exist_ok=True)

from . import animate, clip_history, comfy, control, jobs, library, lint, options, prompt, qa, reveal, store  # noqa: E402
from .swap import api as swap_api, progress as swap_progress, store as swap_store  # noqa: E402
from .remake import api as remake_api, store as remake_store  # noqa: E402

MEDIA_ROOT = store.VIDEOS_ROOT


# The frontend polls these every few seconds and loads media through these prefixes; logging every successful
# GET filled backend_server.log with thousands of identical lines. Errors and every non-GET request still log.
_QUIET_GET = re.compile(r"^/(model-status|jobs/active|videos(/[0-9a-f]{32})?|swaps(/[^/?]+)?|media/|reference-preview)(\?|$|(?<=/))")


class _QuietPollingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5:
            _client, method, path, _version, status = args
            if method == "GET" and isinstance(status, int) and status < 400 and _QUIET_GET.match(str(path)):
                return False
        return True


logging.getLogger("uvicorn.access").addFilter(_QuietPollingFilter())

app = FastAPI(title="H3 Clip Video Editor")

app.add_middleware(
    CORSMiddleware,
    # Matches this app's own frontend dev server on any host (localhost, a
    # LAN IP like 192.168.x.x, ...) so opening the app from another device
    # on the network -- e.g. a Mac reaching http://<this-pc-ip>:5173 -- isn't
    # blocked by CORS. Still scoped to port 5173 specifically, not "*".
    allow_origin_regex=r"http://.*:5173$",
    allow_methods=["*"],
    allow_headers=["*"],
)

MEDIA_ROOT.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=str(MEDIA_ROOT)), name="media")

store.ANIMATE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/animate-media", StaticFiles(directory=str(store.ANIMATE_OUTPUT_DIR)), name="animate-media")

swap_store.ROOT.mkdir(parents=True, exist_ok=True)
app.mount("/swap-media", StaticFiles(directory=str(swap_store.ROOT)), name="swap-media")
app.include_router(swap_api.router)

remake_store.ROOT.mkdir(parents=True, exist_ok=True)
app.mount("/remake-media", StaticFiles(directory=str(remake_store.ROOT)), name="remake-media")
app.include_router(remake_api.router)

_session = None
_job_store: jobs.JobStore | None = None


@app.on_event("startup")
def _startup() -> None:
    global _session, _job_store
    from shared.api import init

    store.migrate_reference_video_shape()
    _session = init(root=WANGP_ROOT, output_dir=STAGING_DIR, console_output=True)
    _job_store = jobs.JobStore(_session)
    swap_api.set_job_store(_job_store, release_wangp=_session.release_model)
    remake_api.set_job_store(_job_store, release_wangp=_session.release_model, session=_session)
    comfy.manager.adopt()  # re-own a ComfyUI auto-started before a restart


@app.on_event("shutdown")
def _shutdown() -> None:
    comfy.manager.stop()  # only stops a ComfyUI this backend auto-started
    if _session is not None:
        _session.close()


# ---------------------------------------------------------------- helpers --

def _prompt_tags_by_key() -> dict[str, str]:
    return {t["key"]: t["body"] for t in store.load_prompt_tags()}


def to_output_url(path_str: str | None) -> str | None:
    if not path_str:
        return None
    try:
        rel = Path(path_str).resolve().relative_to(MEDIA_ROOT.resolve())
    except ValueError:
        return None
    return f"/media/{rel.as_posix()}"


def versioned_output_url(path_str: str | None) -> str | None:
    """Like to_output_url, for files that are rewritten under the same name (own segment, tail frames, upscale): the file's
    modification time is added so a browser never shows a cached older version."""
    url = to_output_url(path_str)
    if not url:
        return None
    try:
        return f"{url}?v={Path(path_str).stat().st_mtime_ns}"
    except OSError:
        return url


def animate_output_url(path_str: str | None) -> str | None:
    if not path_str:
        return None
    try:
        rel = Path(path_str).resolve().relative_to(store.ANIMATE_OUTPUT_DIR.resolve())
    except ValueError:
        return None
    return f"/animate-media/{rel.as_posix()}"


def animate_job_view(job: dict[str, Any]) -> dict[str, Any]:
    return {**job, "output_url": animate_output_url(job.get("output_path"))}


def clip_view(clip: dict[str, Any]) -> dict[str, Any]:
    # own_segment_url: this clip's own new portion only (trimmed of the
    # inherited lead-in from continuation mode), for review — falls back to
    # the full output when there's nothing to trim (not a continuation clip).
    own_segment_url = versioned_output_url(clip.get("own_segment_path")) or to_output_url(clip.get("output_path"))
    tail_frame_urls = [url for p in (clip.get("tail_frame_paths") or []) if (url := versioned_output_url(p))]
    upscale = clip.get("upscale") or {}
    return {
        **clip,
        "output_url": to_output_url(clip.get("output_path")),
        "control_video_url": to_output_url(clip.get("control_video_path")),
        "control_video_info": control.video_info(clip.get("control_video_path")),
        "own_segment_url": own_segment_url,
        "tail_frame_urls": tail_frame_urls,
        "history": [
            {**{k: v for k, v in e.items() if k != "settings"}, "output_url": to_output_url(e["output_path"]), "current": e["output_path"] == clip.get("output_path")}
            for e in clip.get("history") or []
            if Path(e["output_path"]).exists()
        ],
        "upscale": {**upscale, "output_url": versioned_output_url(upscale.get("output_path"))} if upscale else upscale,
        "stills": [{**st, "output_url": to_output_url(st.get("output_path"))} for st in clip.get("stills") or []],
    }


def reference_video_view(rv: dict[str, Any]) -> dict[str, Any]:
    upscale = rv.get("upscale") or {}
    return {
        **rv,
        "output_url": to_output_url(rv.get("output_path")),
        "upscale": {**upscale, "output_url": to_output_url(upscale.get("output_path"))},
    }


def reference_view(ref: dict[str, Any]) -> dict[str, Any]:
    upscale = ref.get("upscale") or {}
    return {
        **ref,
        "upscale": {**upscale, "output_url": to_output_url(upscale.get("output_path"))} if upscale else upscale,
    }


def generated_image_view(image: dict[str, Any]) -> dict[str, Any]:
    return {**image, "output_url": to_output_url(image.get("output_path"))}


def character_view(character: dict[str, Any]) -> dict[str, Any]:
    return {
        **character,
        "kind": character.get("kind") or "person",  # characters created before `kind` existed
        "image_gen": {**prompt.DEFAULT_CHARACTER["image_gen"], **(character.get("image_gen") or {})},
        "generated_images": [generated_image_view(i) for i in character.get("generated_images") or []],
        "references": [reference_view(r) for r in character.get("references") or []],
        "reference_videos": [reference_video_view(rv) for rv in character.get("reference_videos") or []],
        # Same numbering build_reference_video_settings actually uses (a
        # solo [character] list, not the whole video's roster) -- so the
        # reference-video studio's prompt fields can offer the right
        # <Subject 1>/<Picture N> tags for this character in isolation.
        "model_tags": prompt.compose_model_tags([character]),
    }


def _clip_reference_list(video: dict[str, Any], clip: dict[str, Any]) -> dict[str, Any] | None:
    try:
        return prompt.clip_reference_list(video, clip)
    except Exception:  # a half-edited clip must never break the whole video view
        logging.getLogger(__name__).exception("reference list for clip %s", clip.get("id"))
        return None


def video_view(video: dict[str, Any]) -> dict[str, Any]:
    characters = video.get("characters") or []
    return {
        **video,
        "characters": [character_view(c) for c in sorted(characters, key=lambda c: c["order"])],
        "clips": [{**clip_view(c), "reference_list": _clip_reference_list(video, c)} for c in sorted(video["clips"], key=lambda c: c["order"])],
        "concat_output_url": versioned_output_url(video.get("concat_output_path")),
        "soundtrack": [_soundtrack_view(t) for t in video.get("soundtrack") or []],
        # Read-only preview of what generation will actually send — these
        # sections are always derived from `characters`, never hand-edited.
        "composed_subject_definitions": prompt.compose_subject_definitions(characters),
        "composed_retention_analysis": prompt.compose_retention_analysis(characters),
        "model_tags": prompt.compose_model_tags(characters),
    }


def _find_thumbnail_url(video: dict[str, Any]) -> str | None:
    for clip in video.get("clips") or []:
        if clip.get("tail_frame_paths"):
            return to_output_url(clip["tail_frame_paths"][0])
        if clip.get("output_path"):
            return to_output_url(clip["output_path"])
    if video.get("concat_output_path"):
        return to_output_url(video["concat_output_path"])
    return None


def _continuation_source(video: dict[str, Any], clip: dict[str, Any]) -> dict[str, Any] | None:
    """The clip a continuation clip continues: `continue_from_clip_id`, or the one just before it."""
    clips = video.get("clips") or []
    if clip.get("continue_from_clip_id"):
        return next((c for c in clips if c["id"] == clip["continue_from_clip_id"]), None)
    return next((c for c in clips if c["order"] == clip["order"] - 1), None)


def _calculate_total_duration(video: dict[str, Any]) -> float:
    total = 0.0
    done_by_order = {
        c["order"]: c
        for c in video.get("clips", [])
        if c["status"] == "done" and c.get("output_path")
    }
    for order, clip in done_by_order.items():
        next_clip = done_by_order.get(order + 1)
        if next_clip is not None and next_clip.get("continue_from_previous") and not next_clip.get("continue_from_clip_id"):
            continue
        # WanGP rounds an off-grid length DOWN onto H3's 17k+5 grid, so that's what the clip really is.
        frames = lint.rendered_frames(clip.get("video_length", 124))
        total += frames / 24.0
    return round(total, 1)


def video_summary(video: dict[str, Any]) -> dict[str, Any]:
    clips = video.get("clips") or []
    characters = video.get("characters") or []
    settings = video.get("template_settings") or {}

    char_names = [c["name"] for c in characters if c.get("name")]
    char_avatars = []
    for c in characters:
        for ref in c.get("references") or []:
            if ref.get("type") == "image" and ref.get("path"):
                char_avatars.append(to_output_url(ref["path"]))
                break

    return {
        "id": video["id"],
        "title": video["title"],
        "created_at": video.get("created_at"),
        "clip_count": len(clips),
        "done_count": sum(1 for c in clips if c["status"] == "done"),
        "thumbnail_url": _find_thumbnail_url(video),
        "concat_output_url": to_output_url(video.get("concat_output_path")),
        "resolution": settings.get("resolution", "1280x704"),
        "model_type": settings.get("model_type", "minimax_h3_ref2va"),
        "character_names": char_names,
        "character_avatars": char_avatars[:4],
        "total_duration_seconds": _calculate_total_duration(video),
        "has_running_job": any(c.get("status") in ("running", "queued") for c in clips),
    }


# -------------------------------------------------------------- pydantic ---

class VideoCreate(BaseModel):
    title: str
    description: Optional[str] = None
    template_settings: Optional[dict[str, Any]] = None
    base_prompt: Optional[dict[str, str]] = None


class VideoUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    template_settings: Optional[dict[str, Any]] = None
    base_prompt: Optional[dict[str, str]] = None


class ClipCreate(BaseModel):
    shot_prompt: str = ""
    seed: int = -1
    video_length: Optional[int] = None
    continue_from_previous: bool = False
    continuation_keep_frames: Optional[int] = None
    bridge_to_next: bool = False
    active_character_ids: Optional[list[str]] = None
    start_frame_path: Optional[str] = None  # storyboard first frame (image_start)
    control_video_path: Optional[str] = None  # per-clip depth control video (H3 "DV")
    control_video_enabled: Optional[bool] = None  # False: keep it attached but generate without it


class ClipUpdate(BaseModel):
    shot_prompt: Optional[str] = None
    note: Optional[str] = None  # a short label for the timeline ("Opening scene"); never sent to the model
    seed: Optional[int] = None
    video_length: Optional[int] = None
    continue_from_previous: Optional[bool] = None
    continue_from_clip_id: Optional[str] = None  # which clip to continue; null/"" = the one just before
    continuation_keep_frames: Optional[int] = None
    bridge_to_next: Optional[bool] = None
    active_character_ids: Optional[list[str]] = None
    start_frame_path: Optional[str] = None  # "" clears it
    end_frame_path: Optional[str] = None  # the clip ends exactly on this image (H3 image_end); "" clears it
    control_video_path: Optional[str] = None  # "" clears it
    control_video_enabled: Optional[bool] = None
    resolution_override: Optional[str] = None  # "" = the video template's resolution
    trim_start_frames: Optional[int] = None  # frames cut off the start of this clip's output when the video is joined
    model_preset: Optional[str] = None  # "" = the video template's model; "pdd8" = fast 8-step
    two_phase: Optional[bool] = None  # draft at half size + H3 latent upscale + refine
    video_references_enabled: Optional[bool] = None  # False: this clip leaves out the characters' video references
    audio_references_enabled: Optional[bool] = None  # False: this clip leaves out the characters' voices
    # This clip's own reference images (a prop, a layout, a lighting look...), cited as <Picture N> after the characters'
    shot_references: Optional[list["ShotReference"]] = None
    frame_reference: Optional["FrameReference"] = None  # null turns it off
    loras: Optional[list["ClipLora"]] = None  # this clip's own LoRAs, added after the model's


class ClipLora(BaseModel):
    name: str  # a file name in WanGP's LoRA folder for the clip's model (GET /clips/{id}/loras)
    multiplier: float = 1.0


class FrameReference(BaseModel):
    """A frame of another clip of this video (its current take, taken again at every generation) as an image reference for
    this clip: by default the end of the previous clip, so a cut lands in the same place."""
    clip_id: Optional[str] = None  # None = the clip just before this one
    at: Any = "end"  # "start", "end" or seconds into that clip
    note: str = ""
    crop: Optional[list[float]] = None  # [x, y, width, height] as fractions of the frame; None = the whole frame


class ShotReference(BaseModel):
    id: Optional[str] = None
    path: str
    type: Optional[str] = None  # "image" or "video" (a clip as a movement reference); guessed from the file when left out
    note: str = ""  # what the image is for, e.g. "the kitchen layout behind her"


ClipUpdate.model_rebuild()


class ReorderRequest(BaseModel):
    clip_ids: list[str]


class CharacterCreate(BaseModel):
    kind: str = "person"  # "person" | "environment" (see prompt.DEFAULT_CHARACTER)
    name: str = ""
    identity_description: str = ""
    wardrobe_notes: str = ""
    retention: str = "fully_preserved"


class CharacterUpdate(BaseModel):
    kind: Optional[str] = None
    name: Optional[str] = None
    identity_description: Optional[str] = None
    wardrobe_notes: Optional[str] = None
    retention: Optional[str] = None
    # id of a reference_videos[] entry to substitute for this character's raw
    # references in future generations, or "" to clear it back to raw refs.
    active_reference_video_id: Optional[str] = None
    # Character image generator settings: {"lora", "lora_multiplier", "trigger"}
    # (merged into the stored dict, so a partial update keeps the other keys).
    image_gen: Optional[dict[str, Any]] = None


class CharacterImageCreate(BaseModel):
    prompt: str = ""
    # Images to edit from (Qwen 2.1 reference images, in prompt order as
    # <image1>, <image2>...). Empty = plain text-to-image.
    source_paths: list[str] = []
    seed: int = -1  # -1 = random; with count > 1, entry i uses seed + i
    count: int = 1
    aspect: str = "square"  # key of prompt.CHARACTER_IMAGE_ASPECTS
    # When set, each finished image is added to the character's references with this note ("" = identity reference).
    # Used for a place made from a clip frame: the Qwen edit that removes the people becomes the place's picture.
    use_as_reference_note: Optional[str] = None


class UseAsReferenceBody(BaseModel):
    # "" = identity reference (feeds the face). Anything else keeps the image
    # out of the identity clause: compose_subject_definitions renders it as
    # "...whose <note> comes from <Picture N>" (e.g. "wardrobe and outfit").
    note: str = ""


class ReferenceCreate(BaseModel):
    type: str  # "image" | "video" | "audio"
    path: str
    note: str = ""  # e.g. "wardrobe and costume style reference" — see prompt.py's
    # compose_subject_definitions: a non-empty note keeps this reference OUT of the
    # character's identity clause and calls it out separately instead, so it can't
    # silently leak facial/proportion/art-style traits it wasn't meant to contribute.
    # Experimental (2026-08-19): only meaningful for type="video". When True, the
    # video is fed as H3's "DV" depth-transfer control mode (DepthAnything-extracted
    # geometry only) instead of the default "V-" raw-frame reference mode — see
    # prompt.py::compose_references. Testing whether this avoids the raw-reference
    # mode's appearance/identity leakage from whoever is actually in the source video.
    depth_transfer: bool = False


class ReferenceVideoCreate(BaseModel):
    name: str = ""
    style_prompt: str = ""  # defaults to prompt.CINEMATIC_REALISM_PRESET if left blank
    environment_prompt: str = ""
    character_prompt: str = ""
    action_prompt: str = ""
    seed: int = -1
    video_length: int = 174


class ReferenceVideoUpdate(BaseModel):
    name: Optional[str] = None
    style_prompt: Optional[str] = None
    environment_prompt: Optional[str] = None
    character_prompt: Optional[str] = None
    action_prompt: Optional[str] = None
    seed: Optional[int] = None
    video_length: Optional[int] = None


class CaptureFrameRequest(BaseModel):
    timestamp: float
    source: str = "auto"  # "auto" (prefer upscaled, fall back to raw) | "raw" | "upscaled"
    note: str = ""


class PromptTagCreate(BaseModel):
    name: str
    key: str  # referenced inline in any free-text prompt field as [[key]]
    body: str


class PromptTagUpdate(BaseModel):
    name: Optional[str] = None
    key: Optional[str] = None
    body: Optional[str] = None


# ----------------------------------------------------------------- options -

@app.get("/options")
def get_generation_options(model_type: Optional[str] = None):
    """Real WanGP-sourced dropdown choices (resolution/attention/profile/
    model type) for the frontend's template_settings form — see options.py."""
    if _session is None:
        raise HTTPException(503, "server still starting up")
    return options.get_generation_options(_session, model_type)


# ------------------------------------------------------------- prompt tags -
# Global, reusable named prompt snippets (see store.py's module docstring) —
# expanded from `[[key]]` tokens into their body text right before a
# generation is submitted (prompt.py::expand_prompt_tags, called from
# generate_clip/generate_reference_video below).

_TAG_KEY_RE = re.compile(r"^[a-zA-Z0-9_-]+$")


class PresetCreate(BaseModel):
    name: str
    resolution: str = ""  # "" = the video template's size
    model_preset: str = ""  # "" = the video template's model, else a key of prompt.MODEL_PRESETS


@app.get("/presets")
def list_presets():
    return store.load_presets()


@app.post("/presets")
def create_preset(body: PresetCreate):
    if not body.name.strip():
        raise HTTPException(400, "a preset needs a name")
    if body.resolution and not re.fullmatch(r"\d+x\d+", body.resolution.strip()):
        raise HTTPException(400, f"resolution must look like 1280x704, got {body.resolution!r}")
    if body.model_preset and body.model_preset not in prompt.MODEL_PRESETS:
        raise HTTPException(400, f"unknown model {body.model_preset!r}")
    return store.create_preset(body.name, body.resolution, body.model_preset)


@app.delete("/presets/{preset_id}")
def delete_preset(preset_id: str):
    try:
        store.delete_preset(preset_id)
    except store.NotFound:
        raise HTTPException(404, "preset not found (built-in presets can't be deleted)")
    return {"ok": True}


@app.get("/prompt-tags")
def list_prompt_tags():
    return store.load_prompt_tags()


@app.post("/prompt-tags")
def create_prompt_tag(body: PromptTagCreate):
    if not _TAG_KEY_RE.match(body.key):
        raise HTTPException(400, "key must contain only letters, numbers, underscores, or hyphens")
    try:
        return store.create_prompt_tag(body.name, body.key, body.body)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.put("/prompt-tags/{tag_id}")
def update_prompt_tag(tag_id: str, body: PromptTagUpdate):
    if body.key is not None and not _TAG_KEY_RE.match(body.key):
        raise HTTPException(400, "key must contain only letters, numbers, underscores, or hyphens")
    try:
        return store.update_prompt_tag(tag_id, **body.model_dump(exclude_none=True))
    except store.NotFound:
        raise HTTPException(404, "prompt tag not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.delete("/prompt-tags/{tag_id}")
def delete_prompt_tag(tag_id: str):
    try:
        store.delete_prompt_tag(tag_id)
    except store.NotFound:
        raise HTTPException(404, "prompt tag not found")
    return {"ok": True}


# ----------------------------------------------------------- video routes -

@app.get("/videos")
def list_videos():
    data = store.load()
    return [video_summary(v) for v in data["videos"]]


@app.post("/videos")
def create_video(body: VideoCreate):
    video = store.create_video(
        title=body.title,
        description=body.description or "",
        template_settings={**prompt.DEFAULT_TEMPLATE_SETTINGS, **(body.template_settings or {})},
        base_prompt={**prompt.DEFAULT_BASE_PROMPT, **(body.base_prompt or {})},
    )
    return video_view(video)


@app.get("/videos/{video_id}")
def get_video(video_id: str):
    data = store.load()
    try:
        video = store.find_video(data, video_id)
    except store.NotFound:
        raise HTTPException(404, "video not found")
    return video_view(video)


@app.put("/videos/{video_id}")
def update_video(video_id: str, body: VideoUpdate):
    def apply(data):
        video = store.find_video(data, video_id)
        if body.title is not None:
            video["title"] = body.title
        if body.description is not None:
            video["description"] = body.description
        if body.template_settings is not None:
            video["template_settings"] = {**video["template_settings"], **body.template_settings}
        if body.base_prompt is not None:
            video["base_prompt"] = {**video["base_prompt"], **body.base_prompt}
        return video

    try:
        video = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video not found")
    return video_view(video)


@app.delete("/videos/{video_id}")
def delete_video(video_id: str):
    try:
        store.remove_video(video_id)
    except store.NotFound:
        raise HTTPException(404, "video not found")
    return {"ok": True}


# ------------------------------------------------------- character routes -

@app.get("/videos/{video_id}/characters/{character_id}")
def get_character(video_id: str, character_id: str):
    data = store.load()
    try:
        video = store.find_video(data, video_id)
        character = store.find_character(video, character_id)
    except store.NotFound:
        raise HTTPException(404, "video or character not found")
    return character_view(character)


@app.post("/videos/{video_id}/characters")
def create_character(video_id: str, body: CharacterCreate):
    def apply(data):
        video = store.find_video(data, video_id)
        character = {
            **copy.deepcopy(prompt.DEFAULT_CHARACTER),
            "id": store.new_id(),
            "order": len(video.setdefault("characters", [])),
            "kind": body.kind if body.kind in ("person", "environment") else "person",
            "name": body.name,
            "identity_description": body.identity_description,
            "wardrobe_notes": body.wardrobe_notes,
            "retention": body.retention,
        }
        video["characters"].append(character)
        return character

    try:
        character = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video not found")
    return character_view(character)


# ------------------------------------------------------------ asset library --
# Characters and places saved once (files copied into data/library) and linked into any video; see backend/library.py.

class LibrarySave(BaseModel):
    video_id: str
    character_id: str


class LibraryAdd(BaseModel):
    video_id: str


def _linked_characters(entry_id: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    return [(v, c) for v in store.load()["videos"] for c in v.get("characters") or [] if c.get("library_id") == entry_id]


def _library_view(entry: dict[str, Any]) -> dict[str, Any]:
    return {**entry, "used_in": [{"video_id": v["id"], "video_title": v["title"], "character_id": c["id"]} for v, c in _linked_characters(entry["id"])]}


def _relink(video_id: str, character_id: str, entry: dict[str, Any]) -> None:
    """Makes a video character a copy of the library entry (fields + references pointing at the library's files)."""
    def apply(data):
        character = store.find_character(store.find_video(data, video_id), character_id)
        character.update(library.as_character_fields(entry))
    store.mutate(apply)


@app.get("/library")
def list_library():
    return [_library_view(e) for e in library.list_entries()]


@app.post("/library")
def save_to_library(body: LibrarySave):
    """Saves a video's character or place to the library (its reference files are copied there) and links it."""
    try:
        character = store.find_character(store.find_video(store.load(), body.video_id), body.character_id)
    except store.NotFound:
        raise HTTPException(404, "video or character not found")
    if character.get("library_id"):
        raise HTTPException(400, "this character is already in the library: use \"Save changes to library\"")
    entry = library.save_character(character)
    _relink(body.video_id, body.character_id, entry)
    return _library_view(entry)


@app.post("/library/{entry_id}/add-to-video")
def add_library_entry_to_video(entry_id: str, body: LibraryAdd):
    """Adds a library character or place to a video, linked to the entry."""
    try:
        entry = library.find(entry_id)
    except library.NotFound:
        raise HTTPException(404, "library entry not found")

    def apply(data):
        video = store.find_video(data, body.video_id)
        if any(c.get("library_id") == entry_id for c in video.get("characters") or []):
            raise ValueError(f"{entry.get('name')} is already in this video")
        character = {**copy.deepcopy(prompt.DEFAULT_CHARACTER), "id": store.new_id(), "order": len(video.setdefault("characters", [])),
                     **library.as_character_fields(entry)}
        video["characters"].append(character)
        return character

    try:
        return character_view(store.mutate(apply))
    except store.NotFound:
        raise HTTPException(404, "video not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/videos/{video_id}/characters/{character_id}/library/pull")
def pull_from_library(video_id: str, character_id: str):
    """Replaces a linked character's descriptions, settings and references with the library entry's."""
    try:
        character = store.find_character(store.find_video(store.load(), video_id), character_id)
        entry = library.find(character.get("library_id") or "")
    except (store.NotFound, library.NotFound):
        raise HTTPException(404, "character not found or not linked to the library")
    _relink(video_id, character_id, entry)
    return character_view(store.find_character(store.find_video(store.load(), video_id), character_id))


@app.post("/videos/{video_id}/characters/{character_id}/library/push")
def push_to_library(video_id: str, character_id: str):
    """Saves this linked character's current state to the library and updates every other linked copy in every video."""
    try:
        character = store.find_character(store.find_video(store.load(), video_id), character_id)
        entry = library.update_from_character(character.get("library_id") or "", character)
    except (store.NotFound, library.NotFound):
        raise HTTPException(404, "character not found or not linked to the library")
    for video, linked in _linked_characters(entry["id"]):
        _relink(video["id"], linked["id"], entry)
    return _library_view(entry)


@app.delete("/library/{entry_id}")
def delete_library_entry(entry_id: str):
    linked = _linked_characters(entry_id)
    if linked:
        names = ", ".join(sorted({v["title"] for v, _ in linked}))
        raise HTTPException(400, f"still used in: {names} -- unlink or delete those characters first (their references point at the library's files)")
    try:
        library.delete(entry_id)
    except library.NotFound:
        raise HTTPException(404, "library entry not found")
    return {"ok": True}


@app.put("/videos/{video_id}/characters/{character_id}")
def update_character(video_id: str, character_id: str, body: CharacterUpdate):
    def apply(data):
        video = store.find_video(data, video_id)
        character = store.find_character(video, character_id)
        if body.kind in ("person", "environment"):
            character["kind"] = body.kind
        if body.name is not None:
            character["name"] = body.name
        if body.identity_description is not None:
            character["identity_description"] = body.identity_description
        if body.wardrobe_notes is not None:
            character["wardrobe_notes"] = body.wardrobe_notes
        if body.retention is not None:
            character["retention"] = body.retention
        if body.active_reference_video_id is not None:
            character["active_reference_video_id"] = body.active_reference_video_id or None
        if body.image_gen is not None:
            character["image_gen"] = {**prompt.DEFAULT_CHARACTER["image_gen"], **(character.get("image_gen") or {}), **body.image_gen}
        return character

    try:
        character = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video or character not found")
    return character_view(character)


# ------------------------------------------- reference-video "studio" routes -
# A character can hold any number of small generated reference videos (a
# turnaround, a specific pose/emotion, ...) instead of just one — each is
# independently generatable, upscalable, and frame-pickable. See AGENTS.md.

@app.post("/videos/{video_id}/characters/{character_id}/reference-videos")
def create_reference_video(video_id: str, character_id: str, body: ReferenceVideoCreate):
    def apply(data):
        video = store.find_video(data, video_id)
        character = store.find_character(video, character_id)
        rv = {
            **copy.deepcopy(prompt.DEFAULT_REFERENCE_VIDEO),
            "id": store.new_id(),
            "name": body.name,
            "environment_prompt": body.environment_prompt,
            "character_prompt": body.character_prompt,
            "action_prompt": body.action_prompt,
            "seed": body.seed,
            "video_length": body.video_length,
        }
        if body.style_prompt:
            rv["style_prompt"] = body.style_prompt
        character.setdefault("reference_videos", []).append(rv)
        return character

    try:
        character = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video or character not found")
    return character_view(character)


@app.put("/videos/{video_id}/characters/{character_id}/reference-videos/{reference_video_id}")
def update_reference_video(video_id: str, character_id: str, reference_video_id: str, body: ReferenceVideoUpdate):
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    try:
        store.update_reference_video(video_id, character_id, reference_video_id, **fields)
        data = store.load()
        video = store.find_video(data, video_id)
        character = store.find_character(video, character_id)
    except store.NotFound:
        raise HTTPException(404, "video, character, or reference video not found")
    return character_view(character)


@app.delete("/videos/{video_id}/characters/{character_id}/reference-videos/{reference_video_id}")
def delete_reference_video(video_id: str, character_id: str, reference_video_id: str):
    def apply(data):
        video = store.find_video(data, video_id)
        character = store.find_character(video, character_id)
        before = len(character.get("reference_videos") or [])
        character["reference_videos"] = [rv for rv in (character.get("reference_videos") or []) if rv["id"] != reference_video_id]
        if len(character["reference_videos"]) == before:
            raise store.NotFound(reference_video_id)
        if character.get("active_reference_video_id") == reference_video_id:
            character["active_reference_video_id"] = None

    try:
        store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video, character, or reference video not found")
    return {"ok": True}


@app.post("/characters/{character_id}/reference-videos/{reference_video_id}/generate")
def generate_reference_video(character_id: str, reference_video_id: str):
    if _job_store is None:
        raise HTTPException(503, "server still starting up")

    data = store.load()
    try:
        video, character, reference_video = store.find_reference_video_anywhere(data, reference_video_id)
    except store.NotFound:
        raise HTTPException(404, "reference video not found")
    if character["id"] != character_id:
        raise HTTPException(404, "reference video does not belong to this character")

    try:
        settings = prompt.build_reference_video_settings(video, character, reference_video)
        settings["prompt"] = prompt.expand_prompt_tags(settings["prompt"], _prompt_tags_by_key())
    except prompt.TooManyReferences as exc:
        raise HTTPException(400, str(exc))
    except prompt.UnknownPromptTags as exc:
        raise HTTPException(400, str(exc))
    dest_path = store.characters_dir(video["folder"]) / f"{character_id}_{reference_video_id}.mp4"

    def mark_queued(job_id: str) -> None:
        store.update_reference_video(video["id"], character_id, reference_video_id, status="queued", job_id=job_id, error=None, last_generation_settings=settings)

    def mark_running() -> None:
        store.update_reference_video(video["id"], character_id, reference_video_id, status="running")

    def on_done(status: str, output_path: str | None, error: str | None, duration_seconds: float | None = None) -> None:
        store.update_reference_video(video["id"], character_id, reference_video_id, status=status, output_path=output_path, error=error, generation_duration_seconds=duration_seconds)

    job_id = _job_store.submit(settings, dest_path, on_done, on_queued=mark_queued, on_running=mark_running)

    return {"job_id": job_id, "status": "queued"}


@app.post("/characters/{character_id}/reference-videos/{reference_video_id}/upscale")
def upscale_reference_video(character_id: str, reference_video_id: str):
    """FlashVSR-upscales one reference-video entry (typically 720p) to
    ~1080p, so capture-frame below has a higher-res source to pull still
    frames from. Standalone postprocessing pass, not a fresh H3 generation —
    same JobStore, since submit_task() accepts any settings dict shaped by
    shared.api's build helpers, not just H3 ones."""
    if _job_store is None:
        raise HTTPException(503, "server still starting up")

    data = store.load()
    try:
        video, character, reference_video = store.find_reference_video_anywhere(data, reference_video_id)
    except store.NotFound:
        raise HTTPException(404, "reference video not found")
    if character["id"] != character_id:
        raise HTTPException(404, "reference video does not belong to this character")

    src_path = reference_video.get("output_path")
    if not src_path:
        raise HTTPException(400, "reference video has no completed output to upscale")

    output_filename = f"{video['id']}_char_{character_id}_ref_{reference_video_id}_upscaled"
    settings = prompt.build_upscale_settings(src_path, output_filename, scale=1.5)
    dest_path = store.characters_dir(video["folder"]) / f"{character_id}_{reference_video_id}_upscaled.mp4"

    def mark_queued(job_id: str) -> None:
        store.update_reference_video_upscale(video["id"], character_id, reference_video_id, status="queued", job_id=job_id, error=None, last_generation_settings=settings)

    def mark_running() -> None:
        store.update_reference_video_upscale(video["id"], character_id, reference_video_id, status="running")

    def on_done(status: str, output_path: str | None, error: str | None, duration_seconds: float | None = None) -> None:
        store.update_reference_video_upscale(video["id"], character_id, reference_video_id, status=status, output_path=output_path, error=error, generation_duration_seconds=duration_seconds)

    job_id = _job_store.submit(settings, dest_path, on_done, on_queued=mark_queued, on_running=mark_running)

    return {"job_id": job_id, "status": "queued"}


@app.post("/characters/{character_id}/reference-videos/{reference_video_id}/capture-frame")
def capture_reference_frame(character_id: str, reference_video_id: str, body: CaptureFrameRequest):
    """Extracts a single still frame (via ffmpeg) from a reference-video
    entry at a given timestamp and adds it as a new image reference. The
    point: video/audio references are duration-capped at 15s combined
    across ALL characters in a generation, but image_refs are not — pulling
    clean stills out of an (optionally upscaled) reference video sidesteps
    that cap for identity, since H3 reads faces well from images."""
    data = store.load()
    try:
        video, character, reference_video = store.find_reference_video_anywhere(data, reference_video_id)
    except store.NotFound:
        raise HTTPException(404, "reference video not found")
    if character["id"] != character_id:
        raise HTTPException(404, "reference video does not belong to this character")

    upscale = reference_video.get("upscale") or {}
    upscaled_path = upscale.get("output_path") if upscale.get("status") == "done" else None
    raw_path = reference_video.get("output_path")

    if body.source == "raw":
        src_path = raw_path
    elif body.source == "upscaled":
        src_path = upscaled_path
    else:
        src_path = upscaled_path or raw_path
    if not src_path:
        raise HTTPException(400, "no reference video available to capture a frame from")

    characters_dir = store.characters_dir(video["folder"])
    characters_dir.mkdir(parents=True, exist_ok=True)
    frame_id = store.new_id()
    frame_path = characters_dir / f"{character_id}_frame_{frame_id}.png"

    result = subprocess.run(
        ["ffmpeg", "-y", "-ss", str(body.timestamp), "-i", str(src_path), "-frames:v", "1", str(frame_path)],
        capture_output=True, text=True,
    )
    if result.returncode != 0 or not frame_path.exists():
        raise HTTPException(500, f"ffmpeg frame extraction failed: {result.stderr[-500:]}")

    def apply(data: dict[str, Any]) -> dict[str, Any]:
        v = store.find_video(data, video["id"])
        c = store.find_character(v, character_id)
        reference = {"id": store.new_id(), "type": "image", "path": str(frame_path), "note": body.note}
        c.setdefault("references", []).append(reference)
        return c

    character = store.mutate(apply)
    return character_view(character)


# ------------------------------------------- character image generator -
# Qwen-Image 2.1 stills (text-to-image, or edits of existing images) with the
# character's own LoRA/trigger word; any result can be promoted into the
# character's references[] so H3 clips pick it up like any other image ref.

@app.get("/character-images/options")
def character_image_options():
    """Providers for the character image generator, with their LoRA lists."""
    wangp_loras: list[str] = []
    if _session is not None:
        try:
            wangp_loras = list(_session.list_loras(prompt.CHARACTER_IMAGE_MODEL_TYPE).get("loras") or [])
        except Exception:
            wangp_loras = []
    return {"providers": [
        {"id": "comfyui", "name": "ComfyUI (Qwen 2.1 GGUF)", "available": comfy.is_available() or comfy.can_autostart(),
         "loras": comfy.list_loras(),
         "note": "" if comfy.is_available() else (
             f"Not running -- starts automatically on the first job (~30s extra), stops after {int(comfy.IDLE_SHUTDOWN_S // 60)} idle minutes."
             if comfy.can_autostart() else f"Not running at {comfy.COMFY_URL} and no portable install found to start it.")},
        {"id": "h3still", "name": "ComfyUI (MiniMax H3 still)", "available": comfy.h3_still_available() and (comfy.is_available() or comfy.can_autostart()),
         "loras": [],
         "note": "The clips' own model rendering one frame: about 1 min per image. Picked images are <Picture 1>, <Picture 2>... "
                 "in the prompt; no LoRA or trigger word." if comfy.h3_still_available() else
                 f"The Fizgig H3 Still nodes are not installed in {comfy.H3_STILL_NODE_DIR}."},
        {"id": "ideogram", "name": "WanGP (Ideogram 4.6 Dev)", "available": _session is not None, "loras": [],
         "note": "Edits the FIRST source image (it sets the size; Snapback keeps untouched pixels), ~25-45 s warm. "
                 "Write the prompt as an instruction: what to change and what stays. Non-commercial license."},
        {"id": "wangp", "name": "WanGP (Qwen 2.1 native)", "available": _session is not None, "loras": wangp_loras,
         "note": "Edits currently come out broken and it's 2-4x slower (A/B 2026-09-23)."},
    ]}


@app.post("/videos/{video_id}/characters/{character_id}/generated-images")
def generate_character_images(video_id: str, character_id: str, body: CharacterImageCreate):
    if _job_store is None:
        raise HTTPException(503, "server still starting up")
    if not body.prompt.strip():
        raise HTTPException(400, "a prompt is required")
    if body.aspect not in prompt.CHARACTER_IMAGE_ASPECTS:
        raise HTTPException(400, f"unknown aspect {body.aspect!r}")
    for path in body.source_paths:
        if not Path(path).is_file():
            raise HTTPException(400, f"source image not found: {path}")
    count = max(1, min(int(body.count), 4))
    base_seed = body.seed if body.seed >= 0 else random.randint(0, 2**31 - 1 - count)

    def apply(data):
        video = store.find_video(data, video_id)
        character = store.find_character(video, character_id)
        created = []
        for i in range(count):
            image = {
                "id": store.new_id(),
                "prompt": body.prompt,
                "source_paths": list(body.source_paths),
                "seed": base_seed + i,
                "aspect": body.aspect,
                "status": "none",
                "job_id": None,
                "output_path": None,
                "error": None,
            }
            character.setdefault("generated_images", []).append(image)
            created.append(image)
        return copy.deepcopy(video), copy.deepcopy(character), created

    try:
        video, character, created = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video or character not found")

    provider = (character.get("image_gen") or {}).get("provider") or prompt.DEFAULT_CHARACTER["image_gen"]["provider"]
    for image in created:
        if provider == "h3still":
            settings = prompt.build_character_image_h3still_params(video, character, image)
        elif provider == "comfyui":
            settings = prompt.build_character_image_comfy_params(video, character, image)
        elif provider == "ideogram":
            settings = prompt.build_character_image_ideogram_settings(video, character, image)
        else:
            settings = prompt.build_character_image_settings(video, character, image)
        try:
            settings["prompt"] = prompt.expand_prompt_tags(settings["prompt"], _prompt_tags_by_key())
        except prompt.UnknownPromptTags as exc:
            raise HTTPException(400, str(exc))
        # No suffix: jobs.py keeps whatever image format WanGP wrote.
        dest_path = store.characters_dir(video["folder"]) / f"{character_id}_img_{image['id']}"
        image_id = image["id"]

        def mark_queued(job_id: str, image_id=image_id, settings=settings) -> None:
            store.update_generated_image(video_id, character_id, image_id, status="queued", job_id=job_id, error=None, last_generation_settings=settings)

        def mark_running(image_id=image_id) -> None:
            store.update_generated_image(video_id, character_id, image_id, status="running")

        def on_done(status: str, output_path: str | None, error: str | None, duration_seconds: float | None = None, image_id=image_id) -> None:
            store.update_generated_image(video_id, character_id, image_id, status=status, output_path=output_path, error=error, generation_duration_seconds=duration_seconds)
            if status == "done" and output_path and body.use_as_reference_note is not None:
                _add_reference(video_id, character_id, str(output_path), body.use_as_reference_note)

        if provider in ("comfyui", "h3still"):
            runner = comfy.make_runner(settings, release_wangp=_session.release_model, keep_loaded=_job_store.next_is_callable)
            _job_store.submit_callable(runner, dest_path, on_done, on_queued=mark_queued, on_running=mark_running)
        else:
            _job_store.submit(settings, dest_path, on_done, on_queued=mark_queued, on_running=mark_running)

    data = store.load()
    return character_view(store.find_character(store.find_video(data, video_id), character_id))


@app.delete("/videos/{video_id}/characters/{character_id}/generated-images/{image_id}")
def delete_character_image(video_id: str, character_id: str, image_id: str):
    def apply(data):
        video = store.find_video(data, video_id)
        character = store.find_character(video, character_id)
        images = character.get("generated_images") or []
        image = next((i for i in images if i["id"] == image_id), None)
        if image is None:
            raise store.NotFound(image_id)
        character["generated_images"] = [i for i in images if i["id"] != image_id]
        # Keep the file if it was promoted to a reference — that reference points at it.
        in_use = any(r.get("path") == image.get("output_path") for r in character.get("references") or [])
        return image.get("output_path") if not in_use else None

    try:
        orphan_path = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video, character, or generated image not found")
    if orphan_path:
        Path(orphan_path).unlink(missing_ok=True)
    return {"ok": True}


@app.post("/videos/{video_id}/characters/{character_id}/generated-images/{image_id}/use-as-reference")
def use_character_image_as_reference(video_id: str, character_id: str, image_id: str, body: Optional[UseAsReferenceBody] = None):
    """Promote a generated image into references[]. Generated faces are Qwen's
    interpretation of the person, and H3 favours the cleanest frontal face it
    gets (a Qwen headshot overrode the real photo in a 2026-09-23 A/B), so the
    usual use is as an outfit reference (note) rather than an identity one.
    Calling it again for the same image switches its role instead of duplicating."""
    note = (body.note if body else "").strip()

    def apply(data):
        video = store.find_video(data, video_id)
        character = store.find_character(video, character_id)
        image = next((i for i in character.get("generated_images") or [] if i["id"] == image_id), None)
        if image is None:
            raise store.NotFound(image_id)
        if image.get("status") != "done" or not image.get("output_path"):
            raise ValueError("image has not finished generating")
        refs = character.setdefault("references", [])
        existing = next((r for r in refs if r.get("path") == image["output_path"]), None)
        if existing is not None:
            existing["note"] = note
        else:
            refs.append({"id": store.new_id(), "type": "image", "path": image["output_path"], "note": note})
        return character

    try:
        character = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video, character, or generated image not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return character_view(character)


@app.delete("/videos/{video_id}/characters/{character_id}")
def delete_character(video_id: str, character_id: str):
    def apply(data):
        video = store.find_video(data, video_id)
        before = len(video.get("characters") or [])
        video["characters"] = [c for c in (video.get("characters") or []) if c["id"] != character_id]
        if len(video["characters"]) == before:
            raise store.NotFound(character_id)
        for index, character in enumerate(sorted(video["characters"], key=lambda c: c["order"])):
            character["order"] = index

    try:
        store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video or character not found")
    return {"ok": True}


@app.post("/videos/{video_id}/characters/{character_id}/references")
def add_reference(video_id: str, character_id: str, body: ReferenceCreate):
    if body.type not in ("image", "video", "audio"):
        raise HTTPException(400, "type must be 'image', 'video', or 'audio'")

    def apply(data):
        video = store.find_video(data, video_id)
        character = store.find_character(video, character_id)
        reference = {"id": store.new_id(), "type": body.type, "path": body.path, "note": body.note, "depth_transfer": body.depth_transfer}
        character.setdefault("references", []).append(reference)
        return character

    try:
        character = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video or character not found")
    return character_view(character)


@app.post("/videos/{video_id}/characters/{character_id}/references/upload")
async def upload_reference(
    video_id: str,
    character_id: str,
    ref_type: str = Form(..., alias="type"),
    note: str = Form(""),
    file: UploadFile = File(...),
):
    """Same as POST .../references, but for a file the user picked from their
    own machine rather than an existing path already on this server -- saves
    it under this character's own data folder (same convention as captured
    reference-video frames/upscales) and registers it with that saved path."""
    if ref_type not in ("image", "video", "audio"):
        raise HTTPException(400, "type must be 'image', 'video', or 'audio'")

    data = store.load()
    try:
        video = store.find_video(data, video_id)
    except store.NotFound:
        raise HTTPException(404, "video not found")

    characters_dir = store.characters_dir(video["folder"])
    characters_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", file.filename or "upload")
    dest_path = characters_dir / f"{character_id}_upload_{store.new_id()}_{safe_name}"
    dest_path.write_bytes(await file.read())

    def apply(data):
        video = store.find_video(data, video_id)
        character = store.find_character(video, character_id)
        reference = {"id": store.new_id(), "type": ref_type, "path": str(dest_path), "note": note, "depth_transfer": False}
        character.setdefault("references", []).append(reference)
        return character

    try:
        character = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video or character not found")
    return character_view(character)


class TrimBody(BaseModel):
    start: float  # seconds
    end: float


def _trimmed_copy(src: str, folder: Path, body: TrimBody) -> str:
    """A cut copy of a reference file next to the video's other files (the original is kept)."""
    source = Path(src)
    if not source.exists():
        raise HTTPException(404, f"reference file not found: {src}")
    suffix = source.suffix.lower() if source.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm", ".wav", ".mp3", ".m4a", ".flac", ".ogg") else ".mp4"
    dest = folder / f"{source.stem[:40]}_trim_{body.start:.1f}-{body.end:.1f}_{store.new_id()[:4]}{suffix}"
    try:
        return str(control.trim_media(str(source), str(dest), body.start, body.end)).replace("\\", "/")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(500, str(exc))


@app.post("/videos/{video_id}/characters/{character_id}/references/{reference_id}/trim")
def trim_character_reference(video_id: str, character_id: str, reference_id: str, body: TrimBody):
    """Cuts a character's video or audio reference to [start, end] s and points the reference at the cut copy."""
    data = store.load()
    try:
        video = store.find_video(data, video_id)
        ref = next(r for r in store.find_character(video, character_id).get("references") or [] if r["id"] == reference_id)
    except (store.NotFound, StopIteration):
        raise HTTPException(404, "video, character or reference not found")
    if ref.get("type") not in ("video", "audio"):
        raise HTTPException(400, "only video and audio references can be trimmed")
    path = _trimmed_copy(ref["path"], store.characters_dir(video["folder"]), body)

    def apply(data):
        for r in store.find_character(store.find_video(data, video_id), character_id).get("references") or []:
            if r["id"] == reference_id:
                r["path"], r["trimmed_from"] = path, r.get("trimmed_from") or ref["path"]
        return store.find_character(store.find_video(data, video_id), character_id)

    return character_view(store.mutate(apply))


@app.post("/clips/{clip_id}/shot-references/{reference_id}/trim")
def trim_shot_reference(clip_id: str, reference_id: str, body: TrimBody):
    """Cuts one of this clip's own video references to [start, end] s and points it at the cut copy."""
    data = store.load()
    try:
        video, clip = store.find_clip_anywhere(data, clip_id)
        ref = next(r for r in clip.get("shot_references") or [] if r.get("id") == reference_id)
    except (store.NotFound, StopIteration):
        raise HTTPException(404, "clip or shot reference not found")
    if prompt.shot_reference_type(ref) != "video":
        raise HTTPException(400, "only video references can be trimmed")
    path = _trimmed_copy(ref["path"], store.clips_dir(video["folder"]), body)

    def apply(data):
        _, target = store.find_clip_anywhere(data, clip_id)
        for r in target.get("shot_references") or []:
            if r.get("id") == reference_id:
                r["path"], r["trimmed_from"] = path, r.get("trimmed_from") or ref["path"]
        return target

    return clip_view(store.mutate(apply))


@app.delete("/videos/{video_id}/characters/{character_id}/references/{reference_id}")
def delete_reference(video_id: str, character_id: str, reference_id: str):
    def apply(data):
        video = store.find_video(data, video_id)
        character = store.find_character(video, character_id)
        before = len(character.get("references") or [])
        character["references"] = [r for r in (character.get("references") or []) if r["id"] != reference_id]
        if len(character["references"]) == before:
            raise store.NotFound(reference_id)
        return character

    try:
        character = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video, character, or reference not found")
    return character_view(character)


@app.post("/videos/{video_id}/characters/{character_id}/references/{reference_id}/upscale")
def upscale_reference(video_id: str, character_id: str, reference_id: str):
    """FlashVSR-upscales a single picked image reference in place (a
    captured frame, or any other image reference) — same edit_postprocessing
    settings as the video upscale above, wgp.py just auto-detects image vs
    video from the file extension. Never overwrites the original file;
    prompt.py's effective_path() prefers the upscale output once it's done."""
    if _job_store is None:
        raise HTTPException(503, "server still starting up")

    data = store.load()
    try:
        video = store.find_video(data, video_id)
        character = store.find_character(video, character_id)
        reference = store.find_reference(character, reference_id)
    except store.NotFound:
        raise HTTPException(404, "video, character, or reference not found")

    if reference.get("type") != "image":
        raise HTTPException(400, "only image references can be upscaled")
    src_path = reference.get("path")
    if not src_path:
        raise HTTPException(400, "reference has no file to upscale")

    output_filename = f"{video_id}_ref_{reference_id}_upscaled"
    settings = prompt.build_upscale_settings(src_path, output_filename, scale=1.5)
    dest_path = store.characters_dir(video["folder"]) / f"{character_id}_ref_{reference_id}_upscaled.png"

    def mark_queued(job_id: str) -> None:
        store.update_reference_upscale(video_id, character_id, reference_id, status="queued", job_id=job_id, error=None, last_generation_settings=settings)

    def mark_running() -> None:
        store.update_reference_upscale(video_id, character_id, reference_id, status="running")

    def on_done(status: str, output_path: str | None, error: str | None, duration_seconds: float | None = None) -> None:
        store.update_reference_upscale(video_id, character_id, reference_id, status=status, output_path=output_path, error=error, generation_duration_seconds=duration_seconds)

    job_id = _job_store.submit(settings, dest_path, on_done, on_queued=mark_queued, on_running=mark_running)

    return {"job_id": job_id, "status": "queued"}


@app.get("/reference-preview")
def reference_preview(path: str):
    """Serve a local reference file (image/video/audio) back to the
    frontend for inline preview. The backend already reads arbitrary local
    paths directly for generation (WanGP does the same), so this is not a
    new trust boundary — just exposing what's already readable."""
    file_path = Path(path)
    if not file_path.is_file():
        raise HTTPException(404, "file not found")
    media_type = mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
    return FileResponse(str(file_path), media_type=media_type)


# ------------------------------------------------------- animate job routes -
# Standalone Wan2.2-Animate "Replacement mode" jobs — a flat list, separate
# from the Video/Clip chain concept above. See backend/animate.py.

class AnimateJobCreate(BaseModel):
    label: str = ""
    control_video_path: str = ""
    character_image_path: str = ""
    mask_path: Optional[str] = None
    prompt: str = ""
    mode: str = "replace"  # "replace" | "replace_see_through"
    relighting: bool = False
    seed: int = -1
    video_length: Optional[int] = None
    resolution: Optional[str] = None


class AnimateJobUpdate(BaseModel):
    label: Optional[str] = None
    control_video_path: Optional[str] = None
    character_image_path: Optional[str] = None
    mask_path: Optional[str] = None
    prompt: Optional[str] = None
    mode: Optional[str] = None
    relighting: Optional[bool] = None
    seed: Optional[int] = None
    video_length: Optional[int] = None
    resolution: Optional[str] = None


@app.get("/animate-jobs")
def list_animate_jobs():
    return [animate_job_view(j) for j in store.load_animate_jobs()]


@app.post("/animate-jobs")
def create_animate_job(body: AnimateJobCreate):
    job = store.create_animate_job(**body.model_dump())
    return animate_job_view(job)


@app.get("/animate-jobs/{job_id}")
def get_animate_job(job_id: str):
    try:
        job = store.find_animate_job(job_id)
    except store.NotFound:
        raise HTTPException(404, "animate job not found")
    return animate_job_view(job)


@app.put("/animate-jobs/{job_id}")
def update_animate_job(job_id: str, body: AnimateJobUpdate):
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    try:
        job = store.update_animate_job(job_id, **fields)
    except store.NotFound:
        raise HTTPException(404, "animate job not found")
    return animate_job_view(job)


@app.delete("/animate-jobs/{job_id}")
def delete_animate_job(job_id: str):
    try:
        store.delete_animate_job(job_id)
    except store.NotFound:
        raise HTTPException(404, "animate job not found")
    return {"ok": True}


def _generate_full_frame_mask(control_video_path: str, dest_path: Path) -> str:
    """WanGP hard-requires video_mask for Replacement mode's "A" letter
    (wgp.py: "if 'A' in video_prompt_type ... video_mask is None: return
    err('You must provide a Video Mask')") -- there is no server-side
    full-frame auto-fallback reachable before that check, despite
    forced_guide_mask_inputs (confirmed empirically: generation fails
    outright with mask_path omitted, contradicting the initial research).
    Materializes a plain white video (mask value 1 = "replace this area",
    per shared/utils/utils.py's prepare_video_guide_and_mask default of
    torch.ones_like) matching the control video's own resolution/fps/
    duration, so omitting mask_path still means "full frame", just as a
    real file WanGP will accept instead of an implicit default."""
    probe = subprocess.run(
        [
            "ffprobe", "-v", "quiet", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,r_frame_rate",
            "-show_entries", "format=duration", "-of", "json", control_video_path,
        ],
        capture_output=True, text=True,
    )
    try:
        info = json.loads(probe.stdout)
        stream = info["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
        num, den = stream["r_frame_rate"].split("/")
        fps = float(num) / float(den) if float(den) else 24.0
        duration = float(info["format"]["duration"])
    except (json.JSONDecodeError, KeyError, IndexError, ValueError, ZeroDivisionError) as exc:
        raise RuntimeError(f"could not read control video properties for mask generation: {exc}") from exc

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=white:s={width}x{height}:r={fps}",
            "-t", str(duration), "-pix_fmt", "yuv420p", str(dest_path),
        ],
        capture_output=True, text=True,
    )
    if result.returncode != 0 or not dest_path.exists():
        raise RuntimeError(f"ffmpeg full-frame mask generation failed: {result.stderr[-500:]}")
    return str(dest_path)


@app.post("/animate-jobs/{job_id}/generate")
def generate_animate_job(job_id: str):
    if _job_store is None:
        raise HTTPException(503, "server still starting up")

    try:
        job = store.find_animate_job(job_id)
    except store.NotFound:
        raise HTTPException(404, "animate job not found")

    if not job.get("control_video_path") or not Path(job["control_video_path"]).is_file():
        raise HTTPException(400, "control_video_path does not point to an existing file")
    if not job.get("character_image_path") or not Path(job["character_image_path"]).is_file():
        raise HTTPException(400, "character_image_path does not point to an existing file")
    if job.get("mask_path"):
        if not Path(job["mask_path"]).is_file():
            raise HTTPException(400, "mask_path does not point to an existing file")
        effective_job = job
    else:
        mask_dest = store.ANIMATE_OUTPUT_DIR / f"{job_id}_full_mask.mp4"
        try:
            generated_mask_path = _generate_full_frame_mask(job["control_video_path"], mask_dest)
        except RuntimeError as exc:
            raise HTTPException(500, str(exc))
        effective_job = {**job, "mask_path": generated_mask_path}

    settings = animate.build_animate_settings(effective_job)
    try:
        settings["prompt"] = prompt.expand_prompt_tags(settings["prompt"], _prompt_tags_by_key())
    except prompt.UnknownPromptTags as exc:
        raise HTTPException(400, str(exc))

    dest_path = store.ANIMATE_OUTPUT_DIR / f"{job_id}.mp4"

    def mark_queued(new_job_id: str) -> None:
        store.update_animate_job(job_id, status="queued", job_id=new_job_id, error=None)

    def mark_running() -> None:
        store.update_animate_job(job_id, status="running")

    def on_done(status: str, output_path: str | None, error: str | None, duration_seconds: float | None = None) -> None:
        store.update_animate_job(job_id, status=status, output_path=output_path, error=error, generation_duration_seconds=duration_seconds)

    new_job_id = _job_store.submit(settings, dest_path, on_done, on_queued=mark_queued, on_running=mark_running)

    return {"job_id": new_job_id, "status": "queued"}


# ------------------------------------------------------------ clip routes -

@app.post("/videos/{video_id}/clips")
def create_clip(video_id: str, body: ClipCreate):
    def apply(data):
        video = store.find_video(data, video_id)
        clip = {
            "id": store.new_id(),
            "order": len(video["clips"]),
            "shot_prompt": body.shot_prompt,
            "seed": body.seed,
            "video_length": body.video_length or prompt.DEFAULT_VIDEO_LENGTH,
            "continue_from_previous": body.continue_from_previous,
            "continuation_keep_frames": body.continuation_keep_frames,
            "bridge_to_next": body.bridge_to_next,
            "start_frame_path": body.start_frame_path or None,
            "control_video_path": body.control_video_path or None,
            "active_character_ids": body.active_character_ids,
            "status": "draft",
            "job_id": None,
            "output_path": None,
            "error": None,
        }
        video["clips"].append(clip)
        return clip

    try:
        clip = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video not found")
    return clip_view(clip)


@app.put("/videos/{video_id}/clips/{clip_id}")
def update_clip(video_id: str, clip_id: str, body: ClipUpdate):
    def apply(data):
        video = store.find_video(data, video_id)
        clip = store.find_clip(video, clip_id)
        if body.shot_prompt is not None:
            clip["shot_prompt"] = body.shot_prompt
        if body.note is not None:
            clip["note"] = body.note.strip()
        if body.loras is not None:
            clip["loras"] = [{"name": lora.name.strip(), "multiplier": lora.multiplier} for lora in body.loras if lora.name.strip()]
        if body.seed is not None:
            clip["seed"] = body.seed
        if body.video_length is not None:
            clip["video_length"] = body.video_length
        if body.continue_from_previous is not None:
            clip["continue_from_previous"] = body.continue_from_previous
        if "continue_from_clip_id" in body.model_fields_set:
            source_id = body.continue_from_clip_id or None
            if source_id is not None:
                source = next((c for c in video["clips"] if c["id"] == source_id), None)
                if source is None or source_id == clip_id or source["order"] >= clip["order"]:
                    raise HTTPException(400, "a clip can only continue an earlier clip of this video")
            clip["continue_from_clip_id"] = source_id
        if body.continuation_keep_frames is not None:
            clip["continuation_keep_frames"] = body.continuation_keep_frames
        if body.bridge_to_next is not None:
            clip["bridge_to_next"] = body.bridge_to_next
        if body.start_frame_path is not None:
            if body.start_frame_path and not Path(body.start_frame_path).is_file():
                raise HTTPException(400, f"start frame not found: {body.start_frame_path}")
            clip["start_frame_path"] = body.start_frame_path or None
        if body.end_frame_path is not None:
            if body.end_frame_path and not Path(body.end_frame_path).is_file():
                raise HTTPException(400, f"last frame not found: {body.end_frame_path}")
            clip["end_frame_path"] = body.end_frame_path or None
        if body.control_video_path is not None:
            if body.control_video_path and not Path(body.control_video_path).is_file():
                raise HTTPException(400, f"control video not found: {body.control_video_path}")
            clip["control_video_path"] = body.control_video_path or None
        if body.control_video_enabled is not None:
            clip["control_video_enabled"] = body.control_video_enabled
        if body.resolution_override is not None:
            if body.resolution_override and not re.fullmatch(r"\d{3,4}x\d{3,4}", body.resolution_override):
                raise HTTPException(400, "resolution must look like 576x1024")
            clip["resolution_override"] = body.resolution_override or None
        if body.model_preset is not None:
            if body.model_preset and body.model_preset not in prompt.MODEL_PRESETS:
                raise HTTPException(400, f"unknown model preset: {body.model_preset}")
            clip["model_preset"] = body.model_preset or None
        if body.two_phase is not None:
            clip["two_phase"] = body.two_phase
        if body.video_references_enabled is not None:
            clip["video_references_enabled"] = body.video_references_enabled
        if body.audio_references_enabled is not None:
            clip["audio_references_enabled"] = body.audio_references_enabled
        if body.trim_start_frames is not None:
            if body.trim_start_frames < 0:
                raise HTTPException(400, "trim_start_frames cannot be negative")
            clip["trim_start_frames"] = body.trim_start_frames or None
        if "active_character_ids" in body.model_fields_set:
            clip["active_character_ids"] = body.active_character_ids
        if "frame_reference" in body.model_fields_set:
            ref = body.frame_reference
            if ref is not None:
                if ref.clip_id is not None and (ref.clip_id == clip_id or not any(c["id"] == ref.clip_id for c in video["clips"])):
                    raise HTTPException(400, "the frame reference must come from another clip of this video")
                try:
                    control.crop_filter(ref.crop)
                    at = _frame_time(ref.at)
                except (TypeError, ValueError) as exc:
                    raise HTTPException(400, str(exc))
                clip["frame_reference"] = {**ref.model_dump(), "at": at, "note": ref.note.strip()}
            else:
                clip["frame_reference"] = None
            clip.pop("previous_end_reference", None)
        if body.shot_references is not None:
            for ref in body.shot_references:
                if not Path(ref.path).is_file():
                    raise HTTPException(400, f"shot reference not found: {ref.path}")
            clip["shot_references"] = [{"id": r.id or store.new_id(), "type": prompt.shot_reference_type(r.model_dump()), "path": r.path, "note": r.note.strip()}
                                       for r in body.shot_references]
        return clip

    try:
        clip = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video or clip not found")
    if body.trim_start_frames is not None and clip.get("status") == "done" and clip.get("output_path") and Path(clip["output_path"]).exists():
        # A finished clip: its trimmed preview and the joined video follow the new trim right away.
        video = store.find_video(store.load(), video_id)
        store.update_clip(video_id, clip_id, own_segment_path=_compute_own_segment_path(video, clip, clip["output_path"]))
        try:
            _run_concat(video_id)
        except Exception:
            pass
        clip = store.find_clip(store.find_video(store.load(), video_id), clip_id)
    return clip_view(clip)


FRAME_REFERENCE_NOTE = "the same place as that shot: its layout and what is behind the people"


def _frame_time(at: Any) -> str | float:
    """"start", "end" or a number of seconds (a numeric string too); anything else is a ValueError."""
    if at in ("start", "end"):
        return at
    seconds = float(at)
    if seconds < 0:
        raise ValueError(f"a frame time cannot be negative, got {at}")
    return seconds


def _frame_reference(clip: dict[str, Any]) -> dict[str, Any] | None:
    """The clip's frame reference; clips saved with the older "end of previous clip" field read as one."""
    if clip.get("frame_reference"):
        return clip["frame_reference"]
    old = clip.get("previous_end_reference")
    return {"clip_id": None, "at": "end", "note": old.get("note") or "", "crop": old.get("crop")} if old else None


def _frame_source(video: dict[str, Any], clip: dict[str, Any], clip_id: str | None) -> dict[str, Any] | None:
    """The clip a frame reference takes its frame from: `clip_id`, or the clip just before `clip`."""
    if clip_id:
        return next((c for c in video.get("clips") or [] if c["id"] == clip_id and c["id"] != clip["id"]), None)
    return next((c for c in video.get("clips") or [] if c["order"] == clip["order"] - 1), None)


@app.get("/clips/{clip_id}/frame-reference-preview")
def frame_reference_preview(clip_id: str, source: Optional[str] = None, at: str = "end"):
    """The chosen frame, whole (for picking the crop of "Frame from a clip"); `source` empty = the previous clip."""
    try:
        video, clip = store.find_clip_anywhere(store.load(), clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")
    src = _frame_source(video, clip, source or None)
    if src is None or not src.get("output_path") or not Path(src["output_path"]).exists():
        raise HTTPException(404, "that clip has no finished take")
    frame = store.clips_dir(video["folder"]) / f"{clip_id}_frame_ref_preview.png"
    try:
        control.frame_at(src["output_path"], str(frame), _frame_time(at))
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(400, str(exc))
    return FileResponse(frame, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/videos/{video_id}/clips/{clip_id}/shot-references/upload")
async def upload_shot_reference(video_id: str, clip_id: str, note: str = Form(""), file: UploadFile = File(...)):
    """Add an image or a video from the user's machine to this clip's own references (saved in the video's clips folder)."""
    data = store.load()
    try:
        video = store.find_video(data, video_id)
        store.find_clip(video, clip_id)
    except store.NotFound:
        raise HTTPException(404, "video or clip not found")
    clips_dir = store.clips_dir(video["folder"])
    clips_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", file.filename or "upload")
    dest_path = clips_dir / f"{clip_id}_ref_{store.new_id()}_{safe_name}"
    dest_path.write_bytes(await file.read())

    def apply(data):
        clip = store.find_clip(store.find_video(data, video_id), clip_id)
        clip.setdefault("shot_references", []).append(
            {"id": store.new_id(), "type": prompt.shot_reference_type({"path": str(dest_path)}), "path": str(dest_path), "note": note.strip()})
        return clip

    return clip_view(store.mutate(apply))


def _add_reference(video_id: str, character_id: str, path: str, note: str) -> None:
    """Add an image to a character's (or place's) references unless it is already there."""
    def apply(data):
        character = store.find_character(store.find_video(data, video_id), character_id)
        refs = character.setdefault("references", [])
        if not any(r.get("path") == path for r in refs):
            refs.append({"id": store.new_id(), "type": "image", "path": path, "note": note, "depth_transfer": False})

    try:
        store.mutate(apply)
    except store.NotFound:
        pass  # the character was deleted while the image was being made


PLACE_FROM_FRAME_PROMPT = (
    "Remove every person from <image1>, including anyone partly in the foreground or at the edges of the frame. Show the same empty "
    "place from exactly the same camera angle and framing, with the floor, walls and furniture filled in naturally where the people "
    "were. Keep the same colours, light and every other object. Photorealistic, sharp, no people.")


class PlaceFromFrame(BaseModel):
    clip_id: str
    seconds: float = 0.5  # where in the clip's output to take the frame
    name: str = ""
    description: str = ""  # what the place is, used in every prompt that includes it


@app.post("/videos/{video_id}/places/from-frame")
def place_from_frame(video_id: str, body: PlaceFromFrame):
    """A new place (environment) from a frame of one of this video's clips: the frame is taken, Qwen removes the people,
    and the empty room becomes the place's picture, so later shots can be cut back into the same room."""
    data = store.load()
    try:
        video = store.find_video(data, video_id)
        clip = store.find_clip(video, body.clip_id)
    except store.NotFound:
        raise HTTPException(404, "video or clip not found")
    source = clip.get("output_path")
    if not source or not Path(source).is_file():
        raise HTTPException(409, "that clip has no finished video to take a frame from")
    folder = store.characters_dir(video["folder"])
    folder.mkdir(parents=True, exist_ok=True)
    frame_path = folder / f"place_frame_{store.new_id()}.png"
    import imageio_ffmpeg
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    result = subprocess.run([ffmpeg_exe, "-y", "-ss", str(max(0.0, body.seconds)), "-i", str(source), "-frames:v", "1", str(frame_path)],
                            capture_output=True)
    if result.returncode != 0 or not frame_path.is_file():
        raise HTTPException(500, "could not take a frame from that clip")
    place = create_character(video_id, CharacterCreate(kind="environment", name=body.name.strip() or "Place",
                                                       identity_description=body.description.strip()))
    generate_character_images(video_id, place["id"], CharacterImageCreate(
        prompt=PLACE_FROM_FRAME_PROMPT, source_paths=[str(frame_path)], seed=-1, count=1, aspect="square", use_as_reference_note=""))
    return character_view(store.find_character(store.find_video(store.load(), video_id), place["id"]))


@app.delete("/videos/{video_id}/clips/{clip_id}")
def delete_clip(video_id: str, clip_id: str):
    def apply(data):
        video = store.find_video(data, video_id)
        before = len(video["clips"])
        video["clips"] = [c for c in video["clips"] if c["id"] != clip_id]
        if len(video["clips"]) == before:
            raise store.NotFound(clip_id)
        for index, clip in enumerate(sorted(video["clips"], key=lambda c: c["order"])):
            clip["order"] = index

    try:
        store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video or clip not found")
    return {"ok": True}


def _clip_model_type(video: dict[str, Any], clip: dict[str, Any]) -> str:
    preset = prompt.MODEL_PRESETS.get(clip.get("model_preset") or "", {})
    return preset.get("model_type") or {**prompt.DEFAULT_TEMPLATE_SETTINGS, **(video.get("template_settings") or {})}["model_type"]


@app.get("/clips/{clip_id}/loras")
def clip_loras(clip_id: str):
    """The LoRAs WanGP can load for this clip's model (read from its LoRA folder; no model is loaded)."""
    try:
        video, clip = store.find_clip_anywhere(store.load(), clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")
    model_type = _clip_model_type(video, clip)
    if _session is None:
        raise HTTPException(503, "server still starting up")
    try:
        found = _session.list_loras(model_type)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"could not list LoRAs for {model_type}: {exc}")
    return {"model_type": model_type, "supported": found.get("supported", True), "loras": [Path(str(x)).name for x in found.get("loras") or []]}


@app.get("/loras/library")
def lora_library():
    """Every H3 LoRA file on disk: WanGP's H3 LoRA folder (used by clips) and ComfyUI's (used by the swap and still
    graphs), with where each WanGP one is used."""
    def files(folder: Path, keep=lambda name: True) -> list[dict[str, Any]]:
        if not folder.is_dir():
            return []
        return [{"name": p.name, "size_mb": round(p.stat().st_size / 1e6), "modified": p.stat().st_mtime}
                for p in sorted(folder.rglob("*.safetensors")) if keep(p.name.lower())]

    wangp_dir = WANGP_ROOT / "loras" / "minimax_h3"
    comfy_dir = comfy.COMFY_ROOT / "models" / "loras"
    used: dict[str, list[str]] = {}
    for video in store.load()["videos"]:
        for clip in video.get("clips") or []:
            for lora in clip.get("loras") or []:
                used.setdefault(lora["name"], []).append(f"{video['title']} · clip {clip['order'] + 1}")
    wangp = [{**f, "used_in": used.get(f["name"], [])} for f in files(wangp_dir)]
    return {"wangp_dir": str(wangp_dir), "wangp": wangp, "comfy_dir": str(comfy_dir),
            "comfy": files(comfy_dir, lambda n: "minimax" in n or re.search(r"(^|[_\-.])h3([_\-.]|$)", n) is not None)}


class ExtendBody(BaseModel):
    # "continue": the camera carries on (video continuation, no cut); "last_frame": a cut that opens on this clip's last
    # frame; "new": an independent next shot. All three copy the cast, size, model and prompt.
    mode: str = "continue"


OUTFIT_NOTE = "wardrobe and outfit"
REFERENCE_ROLES = ("identity", "outfit", "place", "shot", "first_frame", "last_frame")


class ReferenceRoleBody(BaseModel):
    path: str  # the image file
    role: str  # one of REFERENCE_ROLES
    character_id: Optional[str] = None  # who it belongs to, for identity / outfit / place
    from_character_id: Optional[str] = None  # the character it is moved away from, if any
    note: str = ""  # for a shot reference: what it is for


@app.post("/clips/{clip_id}/reference-role")
def set_reference_role(clip_id: str, body: ReferenceRoleBody):
    """Gives one image a role in this clip (the References panel's role menu): identity / outfit of a person, a place,
    a shot reference, or the clip's first / last frame. Clip-only roles are set and cleared on the clip itself; identity,
    outfit and place add it to that character (or change its role note there). A character's photo used here as a frame or
    shot reference stays on the character for its other clips (prompt.clip_roster sends each file once per clip)."""
    if body.role not in REFERENCE_ROLES:
        raise HTTPException(400, f"unknown role {body.role!r}")
    path = body.path.strip()
    if not Path(path).is_file():
        raise HTTPException(400, f"file not found: {path}")
    same = lambda p: (p or "").strip().replace("\\", "/").lower() == path.replace("\\", "/").lower()

    def apply(data):
        video, clip = store.find_clip_anywhere(data, clip_id)
        # 1) leave its current clip-only role
        if same(clip.get("start_frame_path")):
            clip["start_frame_path"] = None
        if same(clip.get("end_frame_path")):
            clip["end_frame_path"] = None
        clip["shot_references"] = [r for r in clip.get("shot_references") or [] if not same(r.get("path"))]
        if body.from_character_id and body.from_character_id != body.character_id and body.role in ("identity", "outfit", "place"):
            source = store.find_character(video, body.from_character_id)
            source["references"] = [r for r in source.get("references") or [] if not same(r.get("path"))]
        # 2) take the new one
        if body.role == "first_frame":
            clip["start_frame_path"], clip["continue_from_previous"] = path, False
        elif body.role == "last_frame":
            clip["end_frame_path"], clip["bridge_to_next"] = path, False
        elif body.role == "shot":
            clip["shot_references"].append({"id": store.new_id(), "type": "image", "path": path, "note": body.note.strip()})
        else:
            if not body.character_id:
                raise ValueError("pick the character or place it belongs to")
            target = store.find_character(video, body.character_id)
            if body.role == "place" and target.get("kind") != "environment":
                raise ValueError(f"{target.get('name')} is not a place")
            if body.role in ("identity", "outfit") and target.get("kind") == "environment":
                raise ValueError(f"{target.get('name')} is a place, not a person")
            note = OUTFIT_NOTE if body.role == "outfit" else ""
            refs = target.setdefault("references", [])
            existing = next((r for r in refs if same(r.get("path"))), None)
            if existing is not None:
                existing["note"] = note
            else:
                refs.append({"id": store.new_id(), "type": "image", "path": path, "note": note, "depth_transfer": False})
            # make sure the character is in this shot
            active = clip.get("active_character_ids")
            if active is not None and target["id"] not in active:
                clip["active_character_ids"] = [*active, target["id"]]
        return clip

    try:
        return clip_view(store.mutate(apply))
    except store.NotFound:
        raise HTTPException(404, "clip or character not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/clips/{clip_id}/extend")
def extend_clip(clip_id: str, body: Optional[ExtendBody] = None):
    """A new clip right after this one (later clips move down one), in one of three modes (see ExtendBody)."""
    mode = (body.mode if body else "continue")
    if mode not in ("continue", "last_frame", "new"):
        raise HTTPException(400, f"unknown mode {mode!r}")
    data = store.load()
    try:
        video, source = store.find_clip_anywhere(data, clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")
    start_frame = None
    if mode == "last_frame":
        if source.get("status") != "done" or not source.get("output_path") or not Path(source["output_path"]).exists():
            raise HTTPException(400, "this clip has no finished take yet to take its last frame from")
        start_frame = store.clips_dir(video["folder"]) / f"{clip_id}_last_{store.new_id()[:6]}.png"
        try:
            control.frame_at(source["output_path"], str(start_frame), "end")
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(500, str(exc))

    def apply(data):
        video, clip = store.find_clip_anywhere(data, clip_id)
        for other in video["clips"]:
            if other["order"] > clip["order"]:
                other["order"] += 1
        label = clip.get("note") or f"clip {clip['order'] + 1}"
        new = {
            "id": store.new_id(), "order": clip["order"] + 1, "shot_prompt": clip.get("shot_prompt") or "", "seed": -1,
            "video_length": clip.get("video_length") or prompt.DEFAULT_VIDEO_LENGTH,
            "continue_from_previous": mode == "continue", "continuation_keep_frames": 22 if mode == "continue" else None,
            "bridge_to_next": False, "start_frame_path": str(start_frame) if start_frame else None, "control_video_path": None,
            "active_character_ids": clip.get("active_character_ids"), "resolution_override": clip.get("resolution_override"),
            "model_preset": clip.get("model_preset"), "video_references_enabled": clip.get("video_references_enabled"),
            "audio_references_enabled": clip.get("audio_references_enabled"),
            "loras": clip.get("loras") or [],
            "note": f"{label} ({'continued' if mode == 'continue' else 'cut from its last frame' if mode == 'last_frame' else 'next shot'})",
            "status": "draft", "job_id": None, "output_path": None, "error": None,
        }
        video["clips"].append(new)
        return new

    return clip_view(store.mutate(apply))


@app.post("/clips/{clip_id}/first-frame-from-previous")
def first_frame_from_previous(clip_id: str):
    """Makes the previous clip's last frame (its current take) this clip's first frame: a cut that starts exactly where
    the last shot ended. Leaves continuation off (the two are exclusive in the UI)."""
    data = store.load()
    try:
        video, clip = store.find_clip_anywhere(data, clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")
    previous = _frame_source(video, clip, None)
    if previous is None or previous.get("status") != "done" or not previous.get("output_path") or not Path(previous["output_path"]).exists():
        raise HTTPException(400, "the previous clip has no finished take yet")
    dest = store.clips_dir(video["folder"]) / f"{clip_id}_prev_last_{store.new_id()[:6]}.png"
    try:
        control.frame_at(previous["output_path"], str(dest), "end")
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(500, str(exc))
    store.update_clip(video["id"], clip_id, start_frame_path=str(dest), continue_from_previous=False)
    return clip_view(store.find_clip_anywhere(store.load(), clip_id)[1])


@app.patch("/videos/{video_id}/clips/reorder")
def reorder_clips(video_id: str, body: ReorderRequest):
    def apply(data):
        video = store.find_video(data, video_id)
        by_id = {c["id"]: c for c in video["clips"]}
        if set(by_id.keys()) != set(body.clip_ids):
            raise ValueError("clip_ids must match the video's existing clip ids exactly")
        for index, clip_id in enumerate(body.clip_ids):
            by_id[clip_id]["order"] = index
        return video

    try:
        video = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return video_view(video)


# -------------------------------------------------------------- generate --

def _with_frame_reference(video: dict[str, Any], clip: dict[str, Any]) -> dict[str, Any]:
    """The clip with its "Frame from a clip" (taken now from that clip's current take) added to its shot references."""
    frame_ref = _frame_reference(clip)
    if not frame_ref:
        return clip
    src = _frame_source(video, clip, frame_ref.get("clip_id"))
    if src is None or src.get("status") != "done" or not src.get("output_path"):
        raise HTTPException(400, "\"Frame from a clip\" is on but that clip has no finished take to take the frame from")
    frame = store.clips_dir(video["folder"]) / f"{clip['id']}_frame_ref.png"
    try:
        control.frame_at(src["output_path"], str(frame), _frame_time(frame_ref.get("at", "end")), frame_ref.get("crop"))
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(400, str(exc))
    note = (frame_ref.get("note") or "").strip() or FRAME_REFERENCE_NOTE
    return {**clip, "shot_references": [*(clip.get("shot_references") or []), {"type": "image", "path": str(frame), "note": note}]}


@app.post("/clips/{clip_id}/generate")
def generate_clip(clip_id: str):
    if _job_store is None:
        raise HTTPException(503, "server still starting up")

    data = store.load()
    try:
        video, clip = store.find_clip_anywhere(data, clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")

    previous_clip = None
    if clip.get("continue_from_previous"):
        previous_clip = _continuation_source(video, clip)
        if previous_clip is None or previous_clip.get("status") != "done" or not previous_clip.get("output_path"):
            raise HTTPException(400, "continue_from_previous is set but the clip it continues has no completed output to continue from")
        keep = clip.get("continuation_keep_frames")
        if clip.get("continue_from_clip_id") and not keep:
            # The whole earlier clip would come back inside this one and the clips in between would be lost in the join.
            raise HTTPException(400, "continuing an earlier clip (not the one just before) needs context frames: pick how many in Advanced")
        if keep:
            # WanGP keeps the FIRST frames of the source video, so hand it only the previous clip's last `keep` frames.
            tail = store.clips_dir(video["folder"]) / f"{clip_id}_context.mp4"
            tail.parent.mkdir(parents=True, exist_ok=True)
            control.context_tail(previous_clip["output_path"], str(tail), int(keep))
            previous_clip = {**previous_clip, "output_path": str(tail)}

    bridge_end_frame_path = None
    if clip.get("bridge_to_next"):
        next_clip = next((c for c in video.get("clips") or [] if c["order"] == clip["order"] + 1), None)
        if next_clip is None or next_clip.get("status") != "done" or not next_clip.get("output_path"):
            raise HTTPException(400, "bridge_to_next is set but the next clip has no completed output to bridge into")
        bridge_dir = store.clips_dir(video["folder"])
        bridge_dir.mkdir(parents=True, exist_ok=True)
        bridge_frame_path = bridge_dir / f"{clip_id}_bridge_target.png"
        result = subprocess.run(
            ["ffmpeg", "-y", "-i", str(next_clip["output_path"]), "-frames:v", "1", str(bridge_frame_path)],
            capture_output=True, text=True,
        )
        if result.returncode != 0 or not bridge_frame_path.exists():
            raise HTTPException(500, f"ffmpeg bridge-target frame extraction failed: {result.stderr[-500:]}")
        bridge_end_frame_path = str(bridge_frame_path)

    clip = _with_frame_reference(video, clip)

    try:
        settings = prompt.build_generation_settings(video, clip, previous_clip, bridge_end_frame_path)
        settings["prompt"] = prompt.expand_prompt_tags(settings["prompt"], _prompt_tags_by_key())
    except prompt.TooManyReferences as exc:
        raise HTTPException(400, str(exc))
    except prompt.UnknownPromptTags as exc:
        raise HTTPException(400, str(exc))
    # One file per run, so an earlier take is never overwritten by the next one (see clip_history).
    dest_path = store.clips_dir(video["folder"]) / f"{clip_id}_{store.new_id()[:8]}.mp4"

    def mark_queued(job_id: str) -> None:
        store.update_clip(video["id"], clip_id, status="queued", job_id=job_id, error=None, last_generation_settings=settings)

    def mark_running() -> None:
        store.update_clip(video["id"], clip_id, status="running")

    def on_done(status: str, output_path: str | None, error: str | None, duration_seconds: float | None = None) -> None:
        fields: dict[str, Any] = dict(status=status, output_path=output_path, error=error, generation_duration_seconds=duration_seconds)
        if status == "done" and output_path:
            fields["history"] = clip_history.add(
                store.find_clip_anywhere(store.load(), clip_id)[1].get("history"),
                clip_history.make_entry(output_path, settings, duration_seconds, time.time()),
            )
            fields["own_segment_path"] = _compute_own_segment_path(video, clip, output_path)
            fields["tail_frame_paths"] = _extract_tail_frames(video, clip, output_path)
        else:
            fields["own_segment_path"] = None
            fields["tail_frame_paths"] = []
        store.update_clip(video["id"], clip_id, **fields)
        if status == "done" and output_path:
            try:
                _run_concat(video["id"])
            except Exception:
                pass

    if prompt.COMFY_MODEL_PRESETS.get(clip.get("model_preset") or ""):
        # HyperFlow H3 Flash 14B: rendered by ComfyUI in the same queue (it frees WanGP's model first).
        engine = prompt.COMFY_MODEL_PRESETS[clip.get("model_preset")]
        opens_on_frame = bool((clip.get("start_frame_path") or "").strip())
        if engine == "pika":
            if not comfy.pika_available():
                raise HTTPException(400, f"Pika H3 Flex is not installed in ComfyUI (loras/{comfy.PIKA_LORA_NAME} and models/diffusion_models/{comfy.H3_UNET_NAME})")
        elif not comfy.hyperflow_available(frames=opens_on_frame):
            name = comfy.HYPERFLOW_FL2VA_UNET_NAME if opens_on_frame else comfy.HYPERFLOW_UNET_NAME
            raise HTTPException(400, f"HyperFlow is not installed in ComfyUI ({comfy.HYPERFLOW_NODE_DIR}, {name})")
        try:
            shot_text = prompt.expand_prompt_tags(clip.get("shot_prompt") or "", _prompt_tags_by_key())
            params = prompt.build_hyperflow_params(video, clip, settings, shot_text, provider=engine)
        except prompt.UnsupportedForEngine as exc:
            raise HTTPException(400, str(exc))
        settings = {**params, "engine": "comfyui", "model_preset": clip.get("model_preset"), "resolution": f"{params['width']}x{params['height']}"}
        runner = comfy.make_runner(params, release_wangp=_session.release_model, keep_loaded=_job_store.next_is_callable, progress_key=clip_id)
        job_id = _job_store.submit_callable(runner, dest_path, on_done, on_queued=mark_queued, on_running=mark_running)
    else:
        job_id = _job_store.submit(settings, dest_path, on_done, on_queued=mark_queued, on_running=mark_running)

    # Advisory only (never blocks): grid rounding, cut timing, wardrobe drift. See backend/lint.py.
    return {"job_id": job_id, "status": "queued", "lint": lint.lint_clip(video, clip, previous_clip, bridge_end_frame_path)}


class ClipStillCreate(BaseModel):
    seed: int = -1  # -1 = random
    count: int = 1  # 1-4, seeds seed, seed+1, ...


@app.post("/clips/{clip_id}/stills")
def render_clip_stills(clip_id: str, body: ClipStillCreate):
    """One-frame H3 renders of this clip's prompt and image references (comfy.build_h3_still_graph), at the clip's
    aspect and ~2 MP: about a minute each, against several for the clip itself. For a first frame to open the clip on
    (StartFramePicker), or a cheap look at what the prompt gives before rendering the clip."""
    if _job_store is None:
        raise HTTPException(503, "server still starting up")
    if not comfy.h3_still_available():
        raise HTTPException(400, f"the Fizgig H3 Still ComfyUI nodes are not installed ({comfy.H3_STILL_NODE_DIR})")
    data = store.load()
    try:
        video, clip = store.find_clip_anywhere(data, clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")
    count = max(1, min(int(body.count), 4))
    base_seed = body.seed if body.seed >= 0 else random.randint(0, 2**31 - 1 - count)
    still_clip = _with_frame_reference(video, clip)
    template = {**prompt.DEFAULT_TEMPLATE_SETTINGS, **(video.get("template_settings") or {})}
    width, height = comfy.h3_still_size(clip.get("resolution_override") or template["resolution"])

    jobs_to_submit = []
    for i in range(count):
        still = {"id": store.new_id(), "seed": base_seed + i, "width": width, "height": height, "status": "none",
                 "job_id": None, "output_path": None, "error": None, "created_at": time.time()}
        try:
            params = prompt.build_clip_still_params(video, still_clip, still, width, height)
            params["prompt"] = prompt.expand_prompt_tags(params["prompt"], _prompt_tags_by_key())
        except (prompt.TooManyReferences, prompt.UnknownPromptTags) as exc:
            raise HTTPException(400, str(exc))
        jobs_to_submit.append((still, params))

    def apply(data):
        target = store.find_clip(store.find_video(data, video["id"]), clip_id)
        target.setdefault("stills", []).extend(s for s, _ in jobs_to_submit)

    store.mutate(apply)
    for still, params in jobs_to_submit:
        still_id = still["id"]
        dest_path = store.clips_dir(video["folder"]) / f"{clip_id}_still_{still_id[:8]}"

        def mark_queued(job_id: str, still_id=still_id, params=params) -> None:
            store.update_clip_still(video["id"], clip_id, still_id, status="queued", job_id=job_id, error=None, last_generation_settings=params)

        def mark_running(still_id=still_id) -> None:
            store.update_clip_still(video["id"], clip_id, still_id, status="running")

        def on_done(status: str, output_path: str | None, error: str | None, duration_seconds: float | None = None, still_id=still_id) -> None:
            store.update_clip_still(video["id"], clip_id, still_id, status=status, output_path=output_path, error=error,
                                    generation_duration_seconds=duration_seconds)

        runner = comfy.make_runner(params, release_wangp=_session.release_model, keep_loaded=_job_store.next_is_callable)
        _job_store.submit_callable(runner, dest_path, on_done, on_queued=mark_queued, on_running=mark_running)
    return {"ok": True, "stills": [s["id"] for s, _ in jobs_to_submit]}


@app.delete("/clips/{clip_id}/stills/{still_id}")
def delete_clip_still(clip_id: str, still_id: str):
    """Removes a still; its file is kept while the clip uses it as its first frame."""
    def apply(data):
        _, clip = store.find_clip_anywhere(data, clip_id)
        stills = clip.get("stills") or []
        still = next((s for s in stills if s["id"] == still_id), None)
        if still is None:
            raise store.NotFound(still_id)
        if still.get("status") in ("queued", "running"):
            raise ValueError("that still is still being rendered")
        clip["stills"] = [s for s in stills if s["id"] != still_id]
        path = still.get("output_path")
        return path if path and path != clip.get("start_frame_path") else None

    try:
        orphan = store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "clip or still not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if orphan:
        Path(orphan).unlink(missing_ok=True)
    return {"ok": True}


@app.post("/clips/{clip_id}/history/{entry_id}/use")
def use_history_entry(clip_id: str, entry_id: str):
    """Makes an earlier take the clip's current output again (with the settings that made it) and re-joins the video."""
    data = store.load()
    try:
        video, clip = store.find_clip_anywhere(data, clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")
    entry = clip_history.find(clip.get("history"), entry_id)
    if entry is None or not Path(entry["output_path"]).exists():
        raise HTTPException(404, "that take is not available any more")
    out = entry["output_path"]
    store.update_clip(
        video["id"], clip_id, status="done", error=None, output_path=out, last_generation_settings=entry.get("settings"),
        generation_duration_seconds=entry.get("seconds"), own_segment_path=_compute_own_segment_path(video, clip, out),
        tail_frame_paths=_extract_tail_frames(video, clip, out),
    )
    try:
        _run_concat(video["id"])
    except Exception:
        pass
    return {"ok": True}


@app.post("/clips/{clip_id}/control-video/upload")
async def upload_control_video(clip_id: str, file: UploadFile = File(...)):
    """Saves a control video picked on the user's machine into this video's own folder and returns its path (the caller then
    sets it on the clip, like any other edit)."""
    data = store.load()
    try:
        video, clip = store.find_clip_anywhere(data, clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")
    folder = store.video_dir(video["folder"]) / "controls"
    folder.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", file.filename or "control.mp4")
    dest = folder / f"{clip_id[:8]}_{store.new_id()[:6]}_{safe_name}"
    dest.write_bytes(await file.read())
    if control.video_info(str(dest)) is None:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "that file is not a readable video")
    return {"path": str(dest).replace("\\", "/"), "info": control.video_info(str(dest))}


class ControlFromSwap(BaseModel):
    swap_id: str
    first_scene: int  # scene numbers of that swap project, 1-based and inclusive
    last_scene: int
    size: int = 320  # shorter side in px; the control video sets the output size
    frames: int | None = None  # fit the clip to exactly this many frames (the clip's length); empty = keep it, at least 124


@app.post("/clips/{clip_id}/control-video/from-swap")
def control_video_from_swap(clip_id: str, body: ControlFromSwap):
    """Builds a control video from consecutive scenes of a swap project's source video (24 fps, scaled, slowed to H3's minimum
    length when shorter) and returns its path."""
    data = store.load()
    try:
        video, clip = store.find_clip_anywhere(data, clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")
    try:
        project = swap_store.find(body.swap_id)
    except swap_store.NotFound:
        raise HTTPException(404, "swap project not found")
    scn = {s["index"] + 1: s for s in project["scenes"]}
    if body.first_scene not in scn or body.last_scene not in scn or body.last_scene < body.first_scene:
        raise HTTPException(400, f"choose scenes between 1 and {len(scn)}, the first not after the last")
    start, end = scn[body.first_scene]["start_frame_src"], scn[body.last_scene]["end_frame_src"]
    src = project["source"]
    width, height = swap_store.size_for_short_side(src["width"], src["height"], body.size)
    folder = store.video_dir(video["folder"]) / "controls"
    dest = folder / f"swap_{project['id'][:8]}_s{body.first_scene}-{body.last_scene}_{min(width, height)}p_{store.new_id()[:6]}.mp4"
    try:
        info = control.build_control_clip(src["path"], start, end, float(src["fps"]), width, height, str(dest), frames=body.frames)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(500, str(exc))
    return {"path": str(dest).replace("\\", "/"), "info": {**info, "width": width, "height": height}}


@app.get("/clips/{clip_id}/lint")
def lint_clip_endpoint(clip_id: str):
    """Pre-flight report for a clip: what will actually render (frames/seconds after H3's frame-grid
    rounding) and any advisory findings, without queueing anything."""
    data = store.load()
    try:
        video, clip = store.find_clip_anywhere(data, clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")
    previous_clip = _continuation_source(video, clip) if clip.get("continue_from_previous") else None
    return lint.lint_clip(video, clip, previous_clip)


class ClipUpscaleBody(BaseModel):
    scale: float = 1.5  # FlashVSR factor


@app.post("/clips/{clip_id}/upscale")
def upscale_clip(clip_id: str, body: ClipUpscaleBody | None = None):
    """FlashVSR-upscales one finished story clip in place-ish (never
    overwrites the raw output; a sibling `upscale: {status, output_path,
    ...}` sub-dict is attached, same pattern as reference-video/reference
    upscaling above). Useful when clips in this video aren't being
    concatenated into one final output -- each clip is its own deliverable,
    so each needs its own upscale pass rather than one upscale-after-concat
    step."""
    if _job_store is None:
        raise HTTPException(503, "server still starting up")

    data = store.load()
    try:
        video, clip = store.find_clip_anywhere(data, clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")

    src_path = clip.get("output_path")
    if not src_path:
        raise HTTPException(400, "clip has no completed output to upscale")

    output_filename = f"{video['id']}_clip_{clip_id}_upscaled"
    settings = prompt.build_upscale_settings(src_path, output_filename, scale=(body.scale if body else 1.5))
    dest_path = store.clips_dir(video["folder"]) / f"{clip_id}_upscaled.mp4"

    def mark_queued(job_id: str) -> None:
        store.update_clip_upscale(video["id"], clip_id, status="queued", job_id=job_id, error=None, last_generation_settings=settings)

    def mark_running() -> None:
        store.update_clip_upscale(video["id"], clip_id, status="running")

    def on_done(status: str, output_path: str | None, error: str | None, duration_seconds: float | None = None) -> None:
        store.update_clip_upscale(video["id"], clip_id, status=status, output_path=output_path, error=error, generation_duration_seconds=duration_seconds)

    job_id = _job_store.submit(settings, dest_path, on_done, on_queued=mark_queued, on_running=mark_running)

    return {"job_id": job_id, "status": "queued"}


@app.post("/clips/{clip_id}/analyze")
def analyze_clip(clip_id: str):
    """On-demand post-generation QA: VideoChat3 for duplicated/cloned
    subjects and ghosting artifacts, speaker verification for voice-bleed
    (see qa.py's module docstring for the full rationale/scope notes).
    Shares the GPU with generation, so it's guarded by the same busy check
    and releases WanGP's own resident model first -- see qa.run_qa."""
    if _job_store is None:
        raise HTTPException(503, "server still starting up")
    if _job_store.is_busy():
        raise HTTPException(409, "a generation is currently running; try again once it finishes")

    data = store.load()
    try:
        video, clip = store.find_clip_anywhere(data, clip_id)
    except store.NotFound:
        raise HTTPException(404, "clip not found")

    if not clip.get("output_path") or not Path(clip["output_path"]).is_file():
        raise HTTPException(400, "clip has no completed output to analyze")

    settings = clip.get("last_generation_settings") or {}
    reference_audio_paths = [p for p in (settings.get("audio_guide"), settings.get("audio_guide2")) if p]
    scene_prompt = settings.get("prompt")

    try:
        report = qa.run_qa(clip["output_path"], reference_audio_paths, _session.release_model, scene_prompt)
    except Exception as exc:  # pragma: no cover - surfaced to the caller, not silently swallowed
        raise HTTPException(500, f"QA analysis failed: {exc}")

    store.update_clip(video["id"], clip_id, qa_report=report)
    return report


@app.post("/unload-model")
def unload_model():
    """Frees the currently-loaded model's GPU/RAM (see
    shared/api.py::WanGPSession.release_model) without shutting the server
    down -- the next generation just transparently reloads. Guarded the
    same way as /clips/{id}/analyze so it can't race an active generation."""
    if _session is None or _job_store is None:
        raise HTTPException(503, "server still starting up")
    if _job_store.is_busy():
        raise HTTPException(409, "a generation is currently running; try again once it finishes")
    _session.release_model()
    return {"ok": True}


class LoadModelRequest(BaseModel):
    model_type: str


def _job_targets() -> dict[str, dict[str, Any]]:
    """job_id -> what that job is for and where it lives in the UI. Built from
    the stored statuses; /jobs/active only keeps ids the JobStore says are live."""
    targets: dict[str, dict[str, Any]] = {}

    def add(job_id: str | None, **info: Any) -> None:
        if job_id:
            targets[job_id] = info

    for video in store.load()["videos"]:
        base = {"video_id": video["id"], "video_title": video.get("title") or ""}
        for clip in video.get("clips") or []:
            add(clip.get("job_id"), **base, kind="clip", label=f"Clip {clip['order'] + 1}", target_id=clip["id"], character_id=None, character_name=None)
            add((clip.get("upscale") or {}).get("job_id"), **base, kind="clip_upscale", label=f"Clip {clip['order'] + 1} upscale", target_id=clip["id"], character_id=None, character_name=None)
            for still in clip.get("stills") or []:
                add(still.get("job_id"), **base, kind="clip_still", label=f"Clip {clip['order'] + 1} still (seed {still.get('seed')})", target_id=clip["id"], character_id=None, character_name=None)
        for character in video.get("characters") or []:
            cbase = {**base, "character_id": character["id"], "character_name": character.get("name") or ""}
            for rv in character.get("reference_videos") or []:
                name = rv.get("name") or "Reference video"
                add(rv.get("job_id"), **cbase, kind="reference_video", label=name, target_id=rv["id"])
                add((rv.get("upscale") or {}).get("job_id"), **cbase, kind="reference_video_upscale", label=f"{name} upscale", target_id=rv["id"])
            for ref in character.get("references") or []:
                add((ref.get("upscale") or {}).get("job_id"), **cbase, kind="reference_upscale", label=f"Upscale {Path(ref['path']).name}", target_id=ref["id"])
            for image in character.get("generated_images") or []:
                add(image.get("job_id"), **cbase, kind="character_image", label=f"Character image (seed {image.get('seed')})", target_id=image["id"])
    for job in store.load_animate_jobs():
        add(job.get("job_id"), kind="animate", label=job.get("label") or "Animate job", target_id=job["id"],
            video_id=None, video_title=None, character_id=None, character_name=None)
    for project in swap_store.load_all():
        ov = (project.get("source") or {}).get("overlay") or {}
        add(ov.get("job_id"), kind="swap", label=f"Remove logo · {project['title']}", target_id=project["id"], swap_id=project["id"],
            video_id=None, video_title=None, character_id=None, character_name=None)
        for p in project.get("passes") or []:
            scene = next((s for s in project["scenes"] if s["index"] == p["scene_index"]), {})
            names = []
            for pid in p.get("person_ids") or [p["person_id"]]:  # a masked pass renders every person of its scene
                person = next((x for x in scene.get("people") or [] if x["id"] == pid), {})
                names.append(next((c for c in project["cast"] if c["id"] == person.get("cast_id")), {}).get("name") or "person")
            add(p.get("job_id"), kind="swap", label=f"Swap {project['title']} · scene {p['scene_index'] + 1} · {' + '.join(names)}",
                target_id=p["id"], swap_id=project["id"], video_id=None, video_title=None, character_id=None, character_name=None)
    for project in remake_store.load_all():
        rbase = dict(kind="remake", remake_id=project["id"], swap_id=None, video_id=None, video_title=None, character_id=None, character_name=None)
        for f in project.get("frames") or []:
            add(f.get("job_id"), **rbase, label=f"Remake {project['title']} · edit frame {f['frame']}", target_id=f["id"])
        for c in project.get("clips") or []:
            add(c.get("job_id"), **rbase, label=f"Remake {project['title']} · clip {c['start']}-{c['end']}", target_id=c["id"])
    return targets


@app.get("/jobs/active")
def list_active_jobs():
    """The real generation queue (running job first, then queued ones in
    order), each resolved to the item it belongs to — feeds the floating
    queue indicator."""
    if _job_store is None:
        return []
    live = _job_store.snapshot()
    if not live:
        return []
    targets = _job_targets()
    out = []
    for position, entry in enumerate(live):
        info = targets.get(entry["job_id"]) or {"kind": "unknown", "label": "Job", "target_id": None,
                                                  "video_id": None, "video_title": None, "character_id": None, "character_name": None}
        live = swap_progress.get(info["target_id"]) if info.get("kind") in ("swap", "clip") and info.get("target_id") else None
        out.append({**entry, **info, "position": position, "progress": live})
    return out


@app.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    """Stops a queued job (drops it from the line) or asks the running one to stop (the queue indicator's ×)."""
    if _job_store is None:
        raise HTTPException(503, "server still starting up")
    if not _job_store.cancel(job_id):
        raise HTTPException(409, "that job is not running or queued, or cannot be stopped")
    return {"ok": True}


@app.get("/model-status")
def model_status():
    if _session is None:
        raise HTTPException(503, "server still starting up")
    return {"model_type": _session.get_current_model_type()}


@app.post("/load-model")
def load_model(body: LoadModelRequest):
    """Preloads a model into GPU/RAM ahead of the first generation that
    needs it (see shared/api.py::WanGPSession.preload_model). Guarded the
    same way as /unload-model so it can't race an active generation."""
    if _session is None or _job_store is None:
        raise HTTPException(503, "server still starting up")
    if _job_store.is_busy():
        raise HTTPException(409, "a generation is currently running; try again once it finishes")
    _session.preload_model(body.model_type)
    return {"ok": True, "model_type": body.model_type}


def _get_video_duration_seconds(path: str) -> float:
    import cv2
    cap = cv2.VideoCapture(str(path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    frames = cap.get(cv2.CAP_PROP_FRAME_COUNT)
    cap.release()
    return (frames / fps) if frames and frames > 0 else 0.0


def _extract_tail_frames(video: dict[str, Any], clip: dict[str, Any], output_path: str) -> list[str]:
    """Stills from the literal last ~2s of the clip's own output file."""
    duration = _get_video_duration_seconds(output_path)
    if duration <= 0:
        return []
    start = max(0.0, duration - 2.0)
    dest_dir = store.clips_dir(video["folder"])
    for stale in dest_dir.glob(f"{clip['id']}_tail_*.jpg"):
        stale.unlink(missing_ok=True)
    pattern = dest_dir / f"{clip['id']}_tail_%02d.jpg"
    import imageio_ffmpeg
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    result = subprocess.run(
        [ffmpeg_exe, "-y", "-ss", str(start), "-i", str(output_path), "-vf", "fps=2", str(pattern)],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        return []
    return sorted(str(p) for p in dest_dir.glob(f"{clip['id']}_tail_*.jpg"))


def _compute_own_segment_path(video: dict[str, Any], clip: dict[str, Any], output_path: str) -> str | None:
    """A continuation clip's own file spans its whole chain so far (e.g.
    clip 2 continuing clip 1 = 0-30s, not just its own new 15-30s). For review
    purposes this trims off the inherited lead-in, producing a clean slice. Frames the user trimmed off the start
    (`trim_start_frames`) are dropped too, for any clip."""
    previous_seconds = 0.0
    if clip.get("continue_from_previous"):
        previous_clip = _continuation_source(video, clip)
        if not previous_clip or not previous_clip.get("output_path"):
            return None
        previous_seconds = _get_video_duration_seconds(previous_clip["output_path"])
        if previous_seconds <= 0:
            return None
    # With context frames the output holds only those (not the whole previous clip) before the new part.
    start = control.start_offset_seconds(clip, previous_seconds)
    if start <= 0:
        return None
    dest = store.clips_dir(video["folder"]) / f"{clip['id']}_own_segment.mp4"
    return str(dest) if control.own_segment(str(output_path), str(dest), start) else None


@app.get("/videos/{video_id}/clips/{clip_id}")
def get_clip(video_id: str, clip_id: str):
    data = store.load()
    try:
        video = store.find_video(data, video_id)
        clip = store.find_clip(video, clip_id)
    except store.NotFound:
        raise HTTPException(404, "video or clip not found")
    return clip_view(clip)


# ---------------------------------------------------------------- concat --

def _run_concat(video_id: str) -> dict[str, Any]:
    data = store.load()
    video = store.find_video(data, video_id)

    segment_paths, mixed = control.segments_to_join(video["clips"])
    if not segment_paths:
        return {"concat_output_path": None, "concat_output_url": None}

    video_folder = store.video_dir(video["folder"])
    out_path = video_folder / "concat.mp4"

    # If there is only one continuous master sequence, copy it directly
    # preserving 100% of WanGP's native frame-by-frame temporal perfection without any splice artifacts.
    if len(segment_paths) == 1:
        import shutil
        shutil.copy2(segment_paths[0], out_path)
    else:
        list_path = video_folder / "concat_list.txt"
        list_path.write_text(
            "\n".join(f"file '{Path(p).resolve().as_posix()}'" for p in segment_paths),
            encoding="utf-8",
        )
        import imageio_ffmpeg
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        # A trimmed part was re-encoded by us, so the pieces differ in stream details: re-encode the join too.
        codec = ["-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", "-c:a", "aac"] if mixed else ["-c", "copy"]
        cmd = [ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", str(list_path), *codec, str(out_path)]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"ffmpeg concat failed: {result.stderr[-2000:]}")

    # The soundtrack (music/sound placed on the timeline) is mixed under the clips' own sound.
    tracks = [t for t in video.get("soundtrack") or [] if Path(t.get("path") or "").exists()]
    if tracks:
        raw = video_folder / "concat_clips_only.mp4"
        shutil.move(str(out_path), raw)
        control.mix_soundtrack(str(raw), tracks, str(out_path))

    def apply(data):
        v = store.find_video(data, video_id)
        v["concat_output_path"] = str(out_path)

    store.mutate(apply)
    return {"concat_output_path": str(out_path), "concat_output_url": versioned_output_url(str(out_path))}


# ------------------------------------------------------------- soundtrack --
# Music and sound files placed on the video's timeline (start in seconds, volume), mixed in when the clips are joined.

def _soundtrack_view(track: dict[str, Any]) -> dict[str, Any]:
    return {**track, "url": to_output_url(track.get("path")), "waveform_url": to_output_url(track.get("waveform_path"))}


@app.post("/videos/{video_id}/soundtrack/upload")
async def upload_soundtrack(video_id: str, start: float = Form(0.0), file: UploadFile = File(...)):
    data = store.load()
    try:
        video = store.find_video(data, video_id)
    except store.NotFound:
        raise HTTPException(404, "video not found")
    folder = store.video_dir(video["folder"]) / "audio"
    folder.mkdir(parents=True, exist_ok=True)
    track_id = store.new_id()
    dest = folder / f"{track_id[:6]}_{re.sub(r'[^A-Za-z0-9._-]', '_', file.filename or 'audio')}"
    dest.write_bytes(await file.read())
    duration = control.media_duration(str(dest))
    if not duration or not control.has_audio(str(dest)):
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "that file has no readable audio")
    try:
        waveform = control.waveform_png(str(dest), str(folder / f"{track_id[:6]}_waveform.png"))
    except RuntimeError:
        waveform = None
    track = {"id": track_id, "name": file.filename or dest.name, "path": str(dest), "waveform_path": waveform,
             "duration": round(duration, 3), "start": max(0.0, start), "volume": 1.0}

    def apply(data):
        store.find_video(data, video_id).setdefault("soundtrack", []).append(track)

    store.mutate(apply)
    return _soundtrack_view(track)


class SoundtrackUpdate(BaseModel):
    start: Optional[float] = None
    volume: Optional[float] = None


@app.put("/videos/{video_id}/soundtrack/{track_id}")
def update_soundtrack(video_id: str, track_id: str, body: SoundtrackUpdate):
    def apply(data):
        track = next((t for t in store.find_video(data, video_id).get("soundtrack") or [] if t["id"] == track_id), None)
        if track is None:
            raise store.NotFound(track_id)
        if body.start is not None:
            track["start"] = max(0.0, body.start)
        if body.volume is not None:
            track["volume"] = min(2.0, max(0.0, body.volume))
        return track

    try:
        return _soundtrack_view(store.mutate(apply))
    except store.NotFound:
        raise HTTPException(404, "video or soundtrack file not found")


@app.delete("/videos/{video_id}/soundtrack/{track_id}")
def delete_soundtrack(video_id: str, track_id: str):
    """Takes a file off the timeline (the file itself stays in the video's audio folder)."""
    def apply(data):
        video = store.find_video(data, video_id)
        before = len(video.get("soundtrack") or [])
        video["soundtrack"] = [t for t in video.get("soundtrack") or [] if t["id"] != track_id]
        if len(video["soundtrack"]) == before:
            raise store.NotFound(track_id)

    try:
        store.mutate(apply)
    except store.NotFound:
        raise HTTPException(404, "video or soundtrack file not found")
    return {"ok": True}


@app.post("/videos/{video_id}/open-folder")
def open_video_folder(video_id: str):
    """File Explorer on this PC, with the joined film selected."""
    try:
        video = store.find_video(store.load(), video_id)
        reveal.show_in_folder(video.get("concat_output_path"))
    except store.NotFound:
        raise HTTPException(404, "video not found")
    except FileNotFoundError:
        raise HTTPException(404, "no assembled video yet")
    return {"ok": True}


@app.post("/videos/{video_id}/concat")
def concat_video(video_id: str):
    try:
        res = _run_concat(video_id)
        if not res.get("concat_output_path"):
            raise HTTPException(400, "no completed clips to join")
        return res
    except store.NotFound:
        raise HTTPException(404, "video not found")
    except RuntimeError as exc:
        raise HTTPException(500, str(exc))
