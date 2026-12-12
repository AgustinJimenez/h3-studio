"""HTTP routes of the Swap feature. Mounted by backend/main.py; the job store is injected at startup."""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable

import cv2
from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel

from .. import reveal
from . import assemble, graph, letterbox, masked, overlay, overlay_clean, progress, prompts, runner, scenes, store, track, upscale, viggle

router = APIRouter()

_job_store: Any = None
_release_wangp: Callable[[], None] = lambda: None
_client_factory: Callable[[], Any] = runner.ComfyClient
_still_runner_factory: Callable[..., Any] | None = None  # tests put a fake image editor here
ACTIVE = ("queued", "running")
METHODS = ("masked", "lora")  # how planned passes render; "masked" = akatz V1.5 + Relay SAM masks (swap/masked.py)


def set_job_store(js: Any, release_wangp: Callable[[], None] | None = None, client_factory: Callable[[], Any] | None = None) -> None:
    global _job_store, _release_wangp, _client_factory
    _job_store = js
    if release_wangp is not None:
        _release_wangp = release_wangp
    if client_factory is not None:
        _client_factory = client_factory


def _characters_provider() -> list[dict[str, Any]]:
    from .. import store as main_store
    out: list[dict[str, Any]] = []
    for video in main_store.load()["videos"]:
        for ch in video.get("characters") or []:
            refs = ch.get("references") or []
            if ch.get("kind", "person") != "person" or not refs:
                continue
            out.append({"video_id": video["id"], "video_title": video.get("title") or "", "character_id": ch["id"],
                        "name": ch.get("name") or "", "image_path": refs[0]["path"],
                        "appearance": prompts.clean_look(ch.get("identity_description") or ""), "outfit": ch.get("wardrobe_notes") or ""})
    return out


# ------------------------------------------------------------------ views --

def media_url(path_str: str | None) -> str | None:
    if not path_str:
        return None
    try:
        rel = Path(path_str).resolve().relative_to(store.ROOT.resolve())
    except ValueError:
        return None
    return f"/swap-media/{rel.as_posix()}"


def _raw_frames(p: dict[str, Any], chunk: dict[str, Any]) -> int | None:
    """Frames of the full render behind this pass's result (a result made before this was recorded: read from the file)."""
    if p.get("raw_frames"):
        return p["raw_frames"]
    if p.get("raw_path") and Path(p["raw_path"]).exists():
        cap = cv2.VideoCapture(str(p["raw_path"]))
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        cap.release()
        return n or None
    return chunk.get("padded_frames")


def _pass_params(project: dict[str, Any], p: dict[str, Any]) -> dict[str, Any]:
    """What this pass is (or was) rendered with, for display while it is queued or running."""
    if p.get("method") == "masked":
        scene = next((s for s in project["scenes"] if s["index"] == p["scene_index"]), {})
        chunk = next((c for c in scene.get("chunks", []) if c["index"] == p["chunk_index"]), {})
        cast = {c["id"]: c for c in project["cast"]}
        people = sorted(scene.get("people") or [], key=lambda x: x["order"])
        return {
            "character": ", ".join(cast.get(x.get("cast_id"), {}).get("name", "") for x in people),
            "target": "; ".join(f"{masked.sam_text(x)} ({x.get('select') or 'largest'})" for x in people),
            "steps": 8, "sampler": "er_sde", "scheduler": "normal", "turbo": True, "quality": p.get("quality") or "final",
            "loras": [f"{masked.TURBO_LORA} (1.0)", f"{masked.SWAP_LORA} (1.0)"], "model": graph.UNET,
            "width": p.get("width"), "height": p.get("height"), "resolution": masked.RESOLUTION.get(p.get("quality") or "final"),
            "seed": p.get("seed") or project["settings"]["seed"], "frames_24": chunk.get("frames_24"), "padded_frames": chunk.get("frames_24"),
            "method": "masked", "raw_frames": p.get("raw_frames"), "lead_frames": 0, "lead_used": 0, "trim_frames": chunk.get("frames_24"),
            "source": "original footage, SAM masks per person",
            "crop": p.get("crop"), "unchanged": p.get("unchanged") or [],
        }
    viggle_run = p.get("method") == "viggle"
    q = {"steps": 3, "sampler": "euler", "lora": None} if viggle_run else graph.QUALITY.get(p.get("quality"), graph.QUALITY["final"])
    scene = next((s for s in project["scenes"] if s["index"] == p["scene_index"]), {})
    chunk = next((c for c in scene.get("chunks", []) if c["index"] == p["chunk_index"]), {})
    person = next((x for x in scene.get("people", []) if x["id"] == p["person_id"]), {})
    cast = next((c for c in project["cast"] if c["id"] == person.get("cast_id")), {})
    loras = (["Viggle-Animate (3-step distilled)"] if viggle_run
             else [f"{n} ({st})" for n, st in graph.lora_chain(p.get("quality") or "final", [tuple(x) for x in p.get("extra_loras") or []])])
    return {
        "character": cast.get("name", ""), "target": person.get("target_description", ""),
        "steps": q["steps"], "sampler": q["sampler"], "scheduler": "simple", "turbo": bool(q["lora"]), "quality": p.get("quality") or "final",
        "loras": loras,
        "model": "viggle_animate" if viggle_run else graph.UNET, "width": p.get("width") or project["settings"]["width"], "height": p.get("height") or project["settings"]["height"],
        "seed": p.get("seed") or project["settings"]["seed"], "frames_24": chunk.get("frames_24"), "padded_frames": chunk.get("padded_frames"),
        "method": p.get("method") or "lora", "raw_frames": _raw_frames(p, chunk), "lead_frames": p.get("lead_frames") or 0, "lead_used": p.get("lead_used") or 0, "trim_frames": p.get("trim_frames") or chunk.get("frames_24"),
        "source": "original footage" if p["order"] == 0 else f"output of the previous pass (person {p['order']}) of this chunk",
    }


def _scene_clip(project: dict[str, Any], scene: dict[str, Any]) -> Path:
    return store.project_dir(project) / "thumbs" / f"clip_{scene['start_frame_src']}_{scene['end_frame_src']}.mp4"


def ensure_scene_clips(project: dict[str, Any]) -> None:
    """Cuts every scene of the original into its own 24 fps clip (the UI plays these beside the swapped results; a stretch
    of one long file did not loop reliably). Existing clips are kept."""
    for scene in project["scenes"]:
        dest = _scene_clip(project, scene)
        if dest.exists() or not Path(project["source"]["path"]).exists():
            continue
        try:
            scenes.extract_segment(project["source"]["path"], str(dest), scene["start_frame_src"], scene["end_frame_src"],
                                   float(project["source"]["fps"]), 0, scene["frames_24"] - 1, None)
        except Exception:  # noqa: BLE001 - the page falls back to no original beside the result
            dest.unlink(missing_ok=True)


def _source_clip_of(p: dict[str, Any], run: dict[str, Any]) -> str | None:
    """The control clip a run was rendered from (the scene plus the footage that follows it), if it is still on disk."""
    out = str(run.get("output_path") or "")
    candidates = [out.replace("_viggle.mp4", "_viggle_clip.mp4")] if run.get("method") == "viggle" else []
    if run.get("raw_path"):
        candidates.append(str(Path(run["raw_path"]).parent / f"{p['id']}_src.mp4"))
    return next((c for c in candidates if c and c != out and Path(c).exists()), None)


def _history_view(p: dict[str, Any]) -> list[dict[str, Any]]:
    """Every run of this pass, oldest first, with media urls; the one in use is flagged. A pass finished before
    history existed gets one synthetic entry for its current result."""
    runs = [dict(h) for h in (p.get("history") or [])]
    if not runs:
        legacy = store.legacy_entry(p)
        runs = [legacy] if legacy else []
    for h in runs:
        h["output_url"] = media_url(h.get("output_path"))
        h["edited_frame_url"] = media_url(h.get("edited_frame"))
        h["raw_url"] = media_url(h.get("raw_path"))
        h["source_clip_url"] = media_url(_source_clip_of(p, h))
        h["active"] = bool(p.get("output_path")) and h.get("output_path") == p.get("output_path")
    return runs


def _dir_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.exists() else 0


def project_view(project: dict[str, Any]) -> dict[str, Any]:
    v = copy.deepcopy(project)
    base = store.project_dir(project)
    v["source_url"] = media_url(project["source"].get("path"))
    preview = base / "overlay_preview.png"
    if preview.exists() and (project["source"].get("overlay") or {}).get("status") not in (None, "off"):
        v["source"]["overlay_preview_url"] = media_url(str(preview)) + f"?v={int(preview.stat().st_mtime)}"
    for s in v["scenes"]:
        thumb = base / "thumbs" / f"f{s['start_frame_src']}.jpg"
        s["thumb_url"] = media_url(str(thumb)) if thumb.exists() else None
        clip = _scene_clip(project, s)
        s["clip_url"] = media_url(str(clip)) if clip.exists() else None
    for p in v["passes"]:
        p["stills"] = [{**s, "url": media_url(s.get("path"))} for s in p.get("stills") or []]
        p["output_url"] = media_url(p.get("output_path"))
        p["raw_url"] = media_url(p.get("raw_path"))
        p["params"] = _pass_params(v, p)
        p["history"] = _history_view(p)
    fp = (v.get("final") or {}).get("path")
    # the assembled film is rewritten under the same name every time: the version stamp keeps the browser from playing an older copy
    furl = media_url(fp)
    v["final_url"] = furl + f"?v={int(Path(fp).stat().st_mtime)}" if furl and fp and Path(fp).is_file() else furl
    v["size_bytes"] = _dir_size(base)
    return v


def _get(project_id: str) -> dict[str, Any]:
    try:
        return store.find(project_id)
    except store.NotFound:
        raise HTTPException(404, "swap project not found")


def _mutate(project_id: str, fn: Callable[[dict[str, Any]], Any]) -> dict[str, Any]:
    try:
        return store.update(project_id, fn)
    except store.NotFound:
        raise HTTPException(404, "swap project not found")


# ----------------------------------------------------------------- routes --

@router.get("/swap-characters")
def list_swap_characters():
    return _characters_provider()


@router.get("/swaps")
def list_swaps():
    return [project_view(p) for p in store.load_all()]


@router.post("/swaps")
def create_swap(title: str = Form(""), remove_overlay: bool = Form(False), file: UploadFile = File(...)):
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", file.filename or "source.mp4") or "source.mp4"
    project = store.new_project(title or Path(name).stem, {"path": ""})
    dest = store.project_dir(project) / "source" / name
    with open(dest, "wb") as fh:
        shutil.copyfileobj(file.file, fh)
    bars = None
    try:
        bars = letterbox.detect(str(dest))
        if bars:  # a picture band inside a taller file: work on the picture only, the uploaded file stays next to it
            dest = letterbox.crop(str(dest), dest.with_name(dest.stem + "_cropped.mp4"), bars)
    except Exception:  # noqa: BLE001 - cropping is a convenience; the uploaded file works as it is
        bars = None
    try:
        info = scenes.detect_cuts(str(dest))
    except Exception as exc:  # noqa: BLE001
        store.delete(project["id"])
        raise HTTPException(400, f"could not read that video: {exc}")
    if info["frames"] < 5:
        store.delete(project["id"])
        raise HTTPException(400, "that video has fewer than 5 frames")
    w, h = store.default_size(info["width"], info["height"])

    def apply(p: dict[str, Any]) -> None:
        p["source"] = {"path": str(dest), "width": info["width"], "height": info["height"], "fps": info["fps"],
                       "frames": info["frames"], "duration": round(info["frames"] / info["fps"], 2), "has_audio": info["has_audio"]}
        if bars:
            p["source"]["letterbox"] = {"crop": bars}
        p["settings"]["width"], p["settings"]["height"] = w, h

    created = _mutate(project["id"], apply)
    if remove_overlay:
        _start_overlay(project["id"])  # finds the logo and queues its removal; the page shows what it found
        created = _get(project["id"])
    return project_view(created)


@router.get("/swaps/{project_id}")
def get_swap(project_id: str):
    project = _get(project_id)
    if any(not _scene_clip(project, sc).exists() for sc in project["scenes"]):
        ensure_scene_clips(project)  # first open of a project made before scene clips existed
    return project_view(project)


@router.delete("/swaps/{project_id}")
def delete_swap(project_id: str):
    try:
        store.delete(project_id)
    except store.NotFound:
        raise HTTPException(404, "swap project not found")
    return {"ok": True}


class CloneBody(BaseModel):
    title: str | None = None  # default: "<title> (copy)"


@router.post("/swaps/{project_id}/clone")
def clone_swap(project_id: str, body: CloneBody):
    """A copy of a project to start another version from (typically to swap in other people): its own copy of the source video, the
    same settings, cast, cuts, people, manual masks and scene texts, but none of the renders (fresh passes, no assembled film)."""
    project = _get(project_id)
    _not_cleaning(project)  # the source video is being rewritten
    title = (body.title or "").strip() or f"{project['title']} (copy)"
    try:
        new = store.clone_project(project, title)
    except store.NotFound as exc:
        raise HTTPException(400, str(exc))
    _write_thumbs(new)
    ensure_scene_clips(new)
    return project_view(_get(new["id"]))


def _write_thumbs(project: dict[str, Any]) -> None:
    thumbs = store.project_dir(project) / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(project["source"]["path"])
    try:
        for s in project["scenes"]:
            cap.set(cv2.CAP_PROP_POS_FRAMES, s["start_frame_src"])
            ok, frame = cap.read()
            if ok:
                h, w = frame.shape[:2]
                frame = cv2.resize(frame, (240, max(2, round(240 * h / w))))
                cv2.imwrite(str(thumbs / f"f{s['start_frame_src']}.jpg"), frame)
    finally:
        cap.release()


@router.post("/swaps/{project_id}/detect-scenes")
def detect_scenes(project_id: str):
    project = _get(project_id)
    _not_cleaning(project)
    if any(p["status"] in ACTIVE for p in project["passes"]):
        raise HTTPException(409, "passes are queued or running; wait or cancel them first")
    info = scenes.detect_cuts(project["source"]["path"])
    built = scenes.build_scenes(info["cuts"], info["frames"], info["fps"], store.max_chunk(project))

    def apply(p: dict[str, Any]) -> None:
        store.set_scenes(p, built)

    updated = _mutate(project_id, apply)
    _write_thumbs(updated)
    ensure_scene_clips(updated)
    return project_view(updated)


class CutsBody(BaseModel):
    cuts: list[int]


@router.put("/swaps/{project_id}/cuts")
def set_cuts(project_id: str, body: CutsBody):
    """Split the source at exactly these frames (each cut is the first frame of a new scene). A scene whose frame range is
    unchanged keeps its people; everything planned or rendered is dropped, as with a fresh detection."""
    project = _get(project_id)
    if any(p["status"] in ACTIVE for p in project["passes"]):
        raise HTTPException(409, "passes are queued or running; wait or cancel them first")
    total = project["source"]["frames"]
    cuts = sorted(set(body.cuts))
    if any(not 0 < c < total for c in cuts):
        raise HTTPException(400, f"cuts must be frames between 1 and {total - 1}")
    built = scenes.build_scenes(cuts, total, project["source"]["fps"], store.max_chunk(project))
    kept = {(sc["start_frame_src"], sc["end_frame_src"]): sc for sc in project["scenes"]}
    for sc in built:
        old = kept.get((sc["start_frame_src"], sc["end_frame_src"]))
        if old:
            sc["people"], sc["background_text"] = old.get("people", []), old.get("background_text", "")

    def apply(p: dict[str, Any]) -> None:
        old_range = {sc["index"]: (sc["start_frame_src"], sc["end_frame_src"]) for sc in p["scenes"]}
        old_passes = p["passes"]
        store.set_scenes(p, built)
        # A scene whose frame range did not change keeps its passes, results and edited prompts (its index may shift);
        # the others are planned afresh when they have people.
        new_index = {(sc["start_frame_src"], sc["end_frame_src"]): sc["index"] for sc in p["scenes"]}
        kept = [{**pr, "scene_index": new_index[old_range[pr["scene_index"]]]} for pr in old_passes
                if old_range.get(pr["scene_index"]) in new_index and p["scenes"][new_index[old_range[pr["scene_index"]]]]["people"]]
        p["passes"] = kept
        kept_scenes = {pr["scene_index"] for pr in kept}
        store.replan_scenes(p, [sc["index"] for sc in p["scenes"] if sc["index"] not in kept_scenes])

    updated = _mutate(project_id, apply)
    _write_thumbs(updated)
    ensure_scene_clips(updated)
    return project_view(updated)


@router.get("/swaps/{project_id}/frame/{n}")
def source_frame(project_id: str, n: int):
    """One source frame as a JPEG, for placing cuts with frame precision."""
    project = _get(project_id)
    if not 0 <= n < project["source"]["frames"]:
        raise HTTPException(400, "frame out of range")
    cap = cv2.VideoCapture(project["source"]["path"])
    try:
        cap.set(cv2.CAP_PROP_POS_FRAMES, n)
        ok, frame = cap.read()
    finally:
        cap.release()
    if not ok:
        raise HTTPException(400, "could not read that frame")
    return Response(cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes(), media_type="image/jpeg",
                    headers={"Cache-Control": "max-age=3600"})


class ConfirmBody(BaseModel):
    confirmed: bool


@router.post("/swaps/{project_id}/scenes/confirm")
def confirm_scenes(project_id: str, body: ConfirmBody):
    """The cuts are final (the cast, scenes and run steps open) or open for editing again."""
    project = _get(project_id)
    if body.confirmed and not project["scenes"]:
        raise HTTPException(400, "split the video into scenes first")
    if not body.confirmed and any(p["status"] in ACTIVE for p in project["passes"]):
        raise HTTPException(409, "passes are queued or running; wait or cancel them first")

    def apply(p: dict[str, Any]) -> None:
        p["scenes_confirmed"] = body.confirmed

    return project_view(_mutate(project_id, apply))


class SceneMergeBody(BaseModel):
    index: int


@router.post("/swaps/{project_id}/scenes/merge")
def merge_scenes(project_id: str, body: SceneMergeBody):
    def apply(p: dict[str, Any]) -> None:
        sc = p["scenes"]
        if not 0 <= body.index < len(sc) - 1:
            raise HTTPException(400, "there is no next scene to merge with")
        a, b = sc[body.index], sc[body.index + 1]
        a["end_frame_src"] = b["end_frame_src"]
        a["frames_24"] = scenes.frames_at_24(a["end_frame_src"] - a["start_frame_src"] + 1, p["source"]["fps"])
        del sc[body.index + 1]
        for i, s in enumerate(sc):
            s["index"] = i
        store.rechunk(p)
        p["passes"] = []
        p["plan_notes"] = []

    merged = _mutate(project_id, apply)
    ensure_scene_clips(merged)
    return project_view(merged)


class PatchBody(BaseModel):
    title: str | None = None
    settings: dict[str, Any] | None = None
    cast: list[dict[str, Any]] | None = None
    scenes: list[dict[str, Any]] | None = None


def _crop_spec(c: Any, source: dict[str, Any]) -> dict[str, Any] | None:
    """"Render people larger": a box of the source frame (px) that is cut out, enlarged `zoom` times, swapped and pasted back."""
    if not c:
        return None
    follow = bool(c.get("follow"))
    try:
        x, y, w, h, zoom = (int(c.get(k, 0) if follow and k in ("x", "y") else c[k]) for k in ("x", "y", "w", "h", "zoom"))
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "a crop needs x, y, w, h (source pixels) and zoom")
    if follow:
        if w < 48 or h < 48 or w > source["width"] or h > source["height"] or not 2 <= zoom <= 8:
            raise HTTPException(400, "a following crop needs a window of at least 64x64 inside the frame and a zoom of 2 to 8")
        return {"follow": True, "x": 0, "y": 0, "w": w, "h": h, "zoom": zoom}
    if w < 64 or h < 64 or x < 0 or y < 0 or x + w > source["width"] or y + h > source["height"]:
        raise HTTPException(400, "the crop box must be at least 64x64 and inside the source frame")
    if not 2 <= zoom <= 4:
        raise HTTPException(400, "zoom must be 2, 3 or 4")
    return {"x": x, "y": y, "w": w, "h": h, "zoom": zoom}


def _overlay_spec(o: Any, source: dict[str, Any]) -> dict[str, Any] | None:
    """"Second pass on top": the people (cast ids) who are rendered in a pass of their own, enlarged on a following window, on top of the
    first pass's result. For people the first pass cannot reach (a sliver at the frame edge: a manual box is needed to find them, and a manual
    box cannot be used together with a crop in the same pass)."""
    if not o:
        return None
    ids = [str(c) for c in (o.get("cast_ids") or []) if c]
    crop = _crop_spec({**(o.get("crop") or {}), "follow": True}, source)
    if not ids or not crop:
        raise HTTPException(400, "a second pass needs the cast ids of the people in it and a following window (w, h, zoom)")
    return {"cast_ids": ids, "crop": crop}


def _track_spec(x: dict[str, Any]) -> dict[str, Any] | None:
    """A person's manual track (box on any frame of the source video, tracked by SAM 2.1 both ways; swap/track.py), validated."""
    t = x.get("track")
    if not t:
        return None
    try:
        frame, box = int(t["frame"]), [float(v) for v in t["box"]]
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "a manual track needs a source frame and a box [x1, y1, x2, y2] in source pixels")
    if len(box) != 4 or box[2] <= box[0] or box[3] <= box[1] or min(box) < 0:
        raise HTTPException(400, "the track box must be [x1, y1, x2, y2] with x2 > x1 and y2 > y1")
    spec: dict[str, Any] = {"frame": frame, "box": box}
    if t.get("model"):
        if t["model"] not in track.MODELS:
            raise HTTPException(400, f"unknown tracker model {t['model']!r}")
        spec["model"] = t["model"]
    if t.get("expand_px") is not None:
        spec["expand_px"] = max(0, min(256, int(t["expand_px"])))
    if t.get("until") is not None:  # source frame after which this mask is blank (the thing leaves the picture)
        until = int(t["until"])
        if until < frame:
            raise HTTPException(400, "the track's end frame must not be before its start frame")
        spec["until"] = until
    return spec


@router.patch("/swaps/{project_id}")
def patch_swap(project_id: str, body: PatchBody):
    def scene_key(s: dict[str, Any]) -> tuple:
        return (s.get("background_text") or "", json.dumps(s.get("crop"), sort_keys=True), json.dumps(s.get("overlay"), sort_keys=True), tuple((x["id"], x.get("cast_id"), x.get("target_description"), x["order"],
                                                       x.get("sam_text"), x.get("seed_text"), x.get("select"), x.get("index"), x.get("expand_px"),
                                                       json.dumps(x.get("track"), sort_keys=True)) for x in s.get("people") or []))

    def apply(p: dict[str, Any]) -> None:
        before = {s["index"]: scene_key(s) for s in p["scenes"]}
        old_cast = {c["id"]: c for c in p["cast"]}
        old_method = p["settings"].get("method")
        method_changed = False
        if body.title is not None:
            p["title"] = body.title
        if body.settings:
            for k in ("quality", "width", "height", "seed", "method", "ref_image_size", "turbo", "steps", "unet"):
                if k in body.settings:
                    if k == "ref_image_size" and body.settings[k] not in ("match", "max"):
                        raise HTTPException(400, f"unknown reference size {body.settings[k]!r}")
                    if k == "turbo" and not isinstance(body.settings[k], bool):
                        raise HTTPException(400, "turbo must be true or false")
                    if k == "unet" and body.settings[k] is not None and not (isinstance(body.settings[k], str) and body.settings[k].endswith(".safetensors")):
                        raise HTTPException(400, "unet must be a .safetensors file name from ComfyUI's diffusion_models folder (or null for the default)")
                    if k == "steps" and body.settings[k] is not None and not (isinstance(body.settings[k], int) and 1 <= body.settings[k] <= 60):
                        raise HTTPException(400, "steps must be a whole number from 1 to 60")
                    if k == "quality" and body.settings[k] not in graph.QUALITY:
                        raise HTTPException(400, f"unknown quality {body.settings[k]!r}")
                    if k == "method" and body.settings[k] not in METHODS:
                        raise HTTPException(400, f"unknown method {body.settings[k]!r}")
                    p["settings"][k] = body.settings[k]
            method_changed = "method" in body.settings and body.settings["method"] != old_method
            if "quality" in body.settings or "method" in body.settings:
                store.rechunk(p)
        if body.cast is not None:
            p["cast"] = [{"id": c.get("id") or store.uuid.uuid4().hex, "name": c.get("name", ""), "image_path": c.get("image_path", ""),
                          "appearance": c.get("appearance", ""), "outfit": c.get("outfit", ""), "body": c.get("body", ""),
                          "source_character_id": c.get("source_character_id")} for c in body.cast]
        changed_cast = {c["id"] for c in p["cast"] if old_cast.get(c["id"]) != c}
        # The page opens its steps in order (cuts, cast, scenes, run); the API keeps the same order so no client can get ahead of it.
        if body.scenes and not p.get("scenes_confirmed"):
            raise HTTPException(409, "confirm the cuts first: the scene settings open once the scenes are confirmed")
        if body.scenes and not p["cast"] and any(x.get("cast_id") for sc in body.scenes for x in sc.get("people") or []):
            raise HTTPException(409, "add the cast first: a scene can only use characters that are in the cast")
        for patch in body.scenes or []:
            match = next((s for s in p["scenes"] if s["index"] == patch.get("index")), None)
            if match is None:
                raise HTTPException(400, f"scene {patch.get('index')} does not exist")
            if "background_text" in patch:
                match["background_text"] = patch["background_text"] or ""
            if "removed" in patch:
                match["removed"] = bool(patch["removed"])
            if "crop" in patch:
                match["crop"] = _crop_spec(patch["crop"], p["source"])
            if "overlay" in patch:
                match["overlay"] = _overlay_spec(patch["overlay"], p["source"])
            if "people" in patch:
                for x in patch["people"] or []:
                    if (x.get("select") or "largest") not in masked.SELECTIONS:
                        raise HTTPException(400, f"unknown selection {x.get('select')!r}")
                match["people"] = [{"id": x.get("id") or store.uuid.uuid4().hex, "cast_id": x.get("cast_id"),
                                    "target_description": x.get("target_description", ""), "order": int(x.get("order", i)),
                                    "sam_text": x.get("sam_text", ""), "seed_text": (x.get("seed_text") or "").strip(), "select": x.get("select") or "largest",
                                    "index": int(x.get("index") or 0),
                                    "expand_px": (max(0, min(256, int(x["expand_px"]))) or None) if x.get("expand_px") not in (None, "") else None,
                                    "track": _track_spec(x)}
                                   for i, x in enumerate(patch["people"] or [])]
        # Planning follows the scene: only scenes that changed (or use a changed character) get fresh passes and prompts.
        touched = [s["index"] for s in p["scenes"]
                   if method_changed or scene_key(s) != before.get(s["index"]) or any(x.get("cast_id") in changed_cast for x in s.get("people") or [])]
        if touched:
            try:
                store.replan_scenes(p, touched)
            except store.Busy as exc:
                raise HTTPException(409, f"scene {exc} is queued or running; wait or cancel it first")

    return project_view(_mutate(project_id, apply))


@router.post("/swaps/{project_id}/plan")
def plan_swap(project_id: str):
    project = _get(project_id)
    _not_cleaning(project)
    if any(p["status"] in ACTIVE for p in project["passes"]):
        raise HTTPException(409, "passes are queued or running; wait or cancel them first")
    planned = store.build_plan(project)
    store.carry_history(project["passes"], planned["passes"])
    return project_view(_mutate(project_id, lambda p: p.update(passes=planned["passes"], plan_notes=planned["plan_notes"])))


class PassPatch(BaseModel):
    prompt: str


@router.patch("/swaps/{project_id}/passes/{pass_id}")
def patch_pass(project_id: str, pass_id: str, body: PassPatch):
    _get(project_id)
    try:
        return project_view(store.update_pass(project_id, pass_id, prompt=body.prompt))
    except store.NotFound:
        raise HTTPException(404, "pass not found")


def _submit(project_id: str, pass_id: str) -> None:
    if _job_store is None:
        raise HTTPException(503, "server still starting up")

    def on_queued(job_id: str) -> None:
        store.update_pass(project_id, pass_id, status="queued", job_id=job_id, error=None)

    def on_running() -> None:
        store.update_pass(project_id, pass_id, status="running")

    def on_done(status: str, output_path: Any = None, error: str | None = None, duration_seconds: float | None = None) -> None:
        try:
            current = next(p for p in store.find(project_id)["passes"] if p["id"] == pass_id)
        except (store.NotFound, StopIteration):
            return
        if status != "done" and current["status"] in ACTIVE:
            if error == "Cancelled by user":
                store.update_pass(project_id, pass_id, status="cancelled", error=None)
            else:
                store.update_pass(project_id, pass_id, status="failed", error=error or "failed")

    def on_cancel() -> None:
        store.update_pass(project_id, pass_id, status="cancelled", error=None)
        client = _client_factory()
        client.interrupt()
        client.free()

    r = runner.make_runner(project_id, pass_id, store_mod=store, client_factory=_client_factory, release_wangp=_release_wangp,
                           keep_loaded=getattr(_job_store, "next_is_callable", None))
    _job_store.submit_callable(r, store.project_dir(store.find(project_id)) / "passes" / f"{pass_id}.mp4", on_done,
                               on_queued=on_queued, on_running=on_running, on_cancel=on_cancel)


class Overrides(BaseModel):
    size: int | None = None  # shorter side in pixels for these passes only (e.g. 320)
    seed: int | None = None
    lead: int | None = None  # frames of real footage before the scene to start the render on (cut off afterwards)


def _apply_overrides(project_id: str, pass_ids: list[str], o: Overrides | None) -> None:
    if o is None or (o.size is None and o.seed is None and o.lead is None):
        return
    project = _get(project_id)
    fields: dict[str, Any] = {}
    if o.size:
        fields["width"], fields["height"] = store.size_for_short_side(project["source"]["width"], project["source"]["height"], o.size)
    if o.seed is not None:
        fields["seed"] = o.seed
    if o.lead is not None:
        fields["lead_frames"] = max(0, o.lead)
    for pid in pass_ids:
        store.update_pass(project_id, pid, **fields)


class RunBody(Overrides):
    quality: str
    scene_index: int | None = None


@router.post("/swaps/{project_id}/run")
def run_swap(project_id: str, body: RunBody):
    if body.quality not in graph.QUALITY:
        raise HTTPException(400, f"unknown quality {body.quality!r}")
    project = _get(project_id)
    _not_cleaning(project)
    if not project.get("scenes_confirmed"):
        raise HTTPException(409, "confirm the cuts first")
    if not project["passes"]:
        raise HTTPException(400, "there is no plan yet; build the plan first")
    full_switch = project["settings"]["quality"] != body.quality and body.scene_index is None
    # Scenes whose passes were planned at another quality (e.g. one scene previewed) are re-planned alone.
    stale_scenes = sorted({p["scene_index"] for p in project["passes"]
                           if (body.scene_index is None or p["scene_index"] == body.scene_index) and p["quality"] != body.quality})
    if body.scene_index is not None and project["settings"]["quality"] != body.quality and body.scene_index not in stale_scenes:
        stale_scenes = [body.scene_index]
    if full_switch or stale_scenes:
        targets = [p for p in project["passes"] if full_switch or p["scene_index"] in stale_scenes]
        if any(p["status"] in ACTIVE for p in targets):
            raise HTTPException(409, "passes are queued or running; wait or cancel them first")

        # Preview chunks are shorter than final ones, so another quality re-chunks and re-plans. Only the scenes that
        # need it are re-planned, so the other scenes keep their results and their quality.
        def switch(p: dict[str, Any]) -> None:
            trial = copy.deepcopy(p)
            trial["settings"]["quality"] = body.quality
            store.rechunk(trial)
            planned = store.build_plan(trial)
            if full_switch:
                p["settings"]["quality"] = body.quality
                p["scenes"] = trial["scenes"]
                store.carry_history(p["passes"], planned["passes"])
                p["passes"], p["plan_notes"] = planned["passes"], planned["plan_notes"]
                return
            for idx in stale_scenes:
                scene = next(s for s in p["scenes"] if s["index"] == idx)
                scene["chunks"] = next(s for s in trial["scenes"] if s["index"] == idx)["chunks"]
                fresh = [x for x in planned["passes"] if x["scene_index"] == idx]
                store.carry_history([x for x in p["passes"] if x["scene_index"] == idx], fresh)
                p["passes"] = [x for x in p["passes"] if x["scene_index"] != idx] + fresh
            p["passes"].sort(key=lambda x: (x["scene_index"], x["chunk_index"], x["order"]))

        project = _mutate(project_id, switch)
    scope = [p for p in project["passes"] if body.scene_index is None or p["scene_index"] == body.scene_index]
    blocked = [p for p in scope if p["status"] == "blocked"]
    if blocked:
        raise HTTPException(400, "blocked passes: " + "; ".join(f"scene {p['scene_index'] + 1}: {p['error']}" for p in blocked))
    todo = [p for p in scope if p["status"] in ("draft", "failed", "cancelled")]
    if not todo:
        raise HTTPException(400, "nothing to run in that scope")
    _apply_overrides(project_id, [p["id"] for p in todo], body)
    for p in todo:
        _submit(project_id, p["id"])
    return project_view(_get(project_id))


@router.get("/swaps-setup")
def swaps_setup():
    """Whether the masked method's ComfyUI pieces are installed (H3 Relay nodes, V1.5, Turbo 768p, SAM 3.1, base)."""
    from .. import comfy
    return masked.setup_status(comfy.COMFY_ROOT)


def _mask_overlay_video(clip: Path, base: list[Any], arrays: dict[int, Any], colors: list[tuple[int, int, int]], frames_n: int, dest: Path) -> str | None:
    """The scene's own clip with every person's mask tinted on every frame, so the page can switch the original video to it (a 24 fps
    mp4 at the clip's size, no audio). Returns its URL, or None if it could not be written (the five thumbnails are still there)."""
    import cv2
    import numpy as np

    try:
        cap = cv2.VideoCapture(str(clip))
        cw, ch = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        cap.release()
        proc = subprocess.Popen([scenes.ffmpeg_exe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{cw}x{ch}", "-r", "24", "-i", "-",
                                 "-c:v", "libx264", "-crf", "20", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(dest)],
                                stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            for k in range(min(frames_n, len(base))):
                img = base[k].copy()
                for i in sorted(arrays):
                    if k < len(arrays[i]):
                        m = arrays[i][k]
                        img[m] = (0.5 * img[m] + 0.5 * np.array(colors[i % len(colors)])).astype(np.uint8)
                if img.shape[1] != cw or img.shape[0] != ch:
                    img = cv2.resize(img, (cw, ch), interpolation=cv2.INTER_AREA)
                proc.stdin.write(img.tobytes())
        finally:
            proc.stdin.close()
            proc.stderr.read()
            proc.wait()
        return media_url(str(dest)) + f"?v={int(dest.stat().st_mtime)}" if proc.returncode == 0 and dest.exists() else None
    except Exception:  # noqa: BLE001 - an extra, never worth failing the check for
        return None


@router.post("/swaps/{project_id}/scenes/{scene_index}/mask-preview")
def mask_preview(project_id: str, scene_index: int):
    """Runs only the masking for this scene's people (~20 s, no generation) and returns overlay thumbnails plus warnings: a person
    not on the scene's first frame (start the scene at their first frame), lost mid-scene, or picked twice. People found by SAM 3.1's
    text go through ComfyUI; people with a manual track (box on any frame, swap/track.py) through the SAM 2.1 tracker."""
    import cv2
    import numpy as np

    project = _get(project_id)
    scene = next((s for s in project["scenes"] if s["index"] == scene_index), None)
    if scene is None:
        raise HTTPException(404, "scene not found")
    try:
        people = masked.pass_people(project, scene)
    except masked.MaskedError as exc:
        raise HTTPException(400, str(exc))
    if _job_store is not None and _job_store.snapshot():
        raise HTTPException(409, "the GPU queue is busy; preview masks when it is idle")
    out = store.project_dir(project) / "thumbs" / f"mask_s{scene_index}"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)
    clip = out / "scene.mp4"
    frames_n = masked.extract_scene_clip(project, scene, clip)
    sam_idx = [i for i, (p, _) in enumerate(people) if not masked.is_external(p)]
    ext_idx = [i for i, (p, _) in enumerate(people) if masked.is_external(p)]
    client = _client_factory()
    if _release_wangp is not None:
        _release_wangp()
    arrays: dict[int, Any] = {}  # person index -> bool masks [frames, h, w]
    frames: list[Path] = []
    client.job_started()
    try:
        if ext_idx:
            client.ensure_running()
            client.free()  # the tracker needs the GPU
            for i in ext_idx:
                spec = people[i][0]["track"]
                seed = track.clip_frame(spec["frame"], scene["start_frame_src"], float(project["source"]["fps"]), frames_n)
                try:
                    arrays[i] = track.track_masks(clip, seed, spec["box"], ref_size=(project["source"]["width"], project["source"]["height"]),
                                                  model=spec.get("model") or track.DEFAULT_MODEL)
                except track.TrackError as exc:
                    raise HTTPException(400, str(exc))
                if spec.get("until") is not None:
                    arrays[i] = track.cut_after(arrays[i], track.clip_frame(spec["until"], scene["start_frame_src"], float(project["source"]["fps"]), frames_n))
        if sam_idx:
            client.ensure_running()
            g = masked.build_mask_graph(video_name=client.upload(str(clip)),
                                        people=[{"sam_text": masked.sam_text(people[i][0]), "select": people[i][0].get("select") or "largest",
                                                 "index": people[i][0].get("index") or 0} for i in sam_idx],
                                        quality=project["settings"]["quality"], prefix=f"h3studio/maskprev_{project_id[:8]}_{scene_index}")
            history = client.wait(client.queue(g))
            status = history.get("status") or {}
            if status.get("status_str") != "success":
                messages = [m for m in status.get("messages") or [] if m and m[0] == "execution_error"]
                raise HTTPException(400, "SAM failed: " + (messages[0][1].get("exception_message", "") if messages else "unknown error"))

            def fetch(node: str, tag: str) -> list[Path]:
                files = []
                for i, f in enumerate(((history.get("outputs") or {}).get(node) or {}).get("images") or []):
                    dest = out / f"{tag}_{i:04d}.png"
                    dest.write_bytes(client.view(f["filename"], f.get("subfolder", ""), f.get("type", "output")))
                    files.append(dest)
                return files

            sam_files = [fetch(f"mask_save{'' if k == 0 else f'_p{k}'}", f"p{k}") for k in range(len(sam_idx))]
            frames = fetch("frames_save", "frame")
            for k, i in enumerate(sam_idx):
                arrays[i] = np.stack([cv2.imread(str(f), cv2.IMREAD_GRAYSCALE) > 127 for f in sam_files[k]])
            for files in sam_files:
                for x in files:
                    x.unlink(missing_ok=True)
    finally:
        client.free()
        client.job_finished()
    # the frames the overlays are drawn on: the prepared frames when SAM ran, else the scene clip itself
    if frames:
        base = [cv2.imread(str(f)) for f in frames]
        for f in frames:
            f.unlink(missing_ok=True)
    else:
        cap = cv2.VideoCapture(str(clip))
        base = []
        while True:
            ok, img = cap.read()
            if not ok:
                break
            base.append(img)
        cap.release()
    n = len(base)
    h, w = base[0].shape[:2]
    for i in ext_idx:  # same size and, with SAM's prepared frames, the same padded length
        m = track.pad_masks(arrays[i]) if frames else arrays[i]
        arrays[i] = np.stack([cv2.resize(x.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST).astype(bool) for x in m[:n]])
    names = [f"{c.get('name') or 'Person'} ({masked.sam_text(p)})" for p, c in people]
    report = masked.mask_report_arrays([arrays[i][:frames_n] for i in range(len(people))], names, external=set(ext_idx))
    colors = [(0, 200, 0), (0, 120, 255), (255, 80, 0), (200, 0, 200)]
    thumbs = []
    for k in sorted({0, n // 4, n // 2, (3 * n) // 4, n - 1}) if n else []:
        img = base[k].copy()
        for i in range(len(people)):
            if k < len(arrays[i]):
                m = arrays[i][k]
                img[m] = (0.55 * img[m] + 0.45 * np.array(colors[i % len(colors)])).astype(np.uint8)
        img = cv2.resize(img, (int(w * 240 / h), 240))
        dest = out / f"overlay_{k:04d}.jpg"
        cv2.imwrite(str(dest), img)
        thumbs.append({"frame": k, "url": media_url(str(dest))})
    cuts_hint = masked.suggest_cuts(report["lost_spans"], frames_n, scene["start_frame_src"], scene["end_frame_src"], float(project["source"]["fps"]))
    video_url = _mask_overlay_video(clip, base, arrays, colors, frames_n, out / "masks.mp4")
    result = {"scene_index": scene_index, "thumbs": thumbs, "frames": n, **report, "suggested_cuts": cuts_hint, "video_url": video_url,
              "people": [{"id": p["id"], "name": c.get("name"), "sam_text": masked.sam_text(p), "color": colors[i % len(colors)]}
                         for i, (p, c) in enumerate(people)]}
    _mutate(project_id, lambda pr: next(s for s in pr["scenes"] if s["index"] == scene_index).update(mask_preview=result))
    return result


@router.post("/swaps/{project_id}/scenes/{scene_index}/apply-split")
def apply_split(project_id: str, scene_index: int):
    """Cuts a scene at the frames its mask preview suggested (where a person disappears and comes back). Every part gets the same
    people and framing text as the scene had, so nothing has to be typed again; check each part with its own mask preview."""
    project = _get(project_id)
    scene = next((s for s in project["scenes"] if s["index"] == scene_index), None)
    if scene is None:
        raise HTTPException(404, "scene not found")
    cuts = (scene.get("mask_preview") or {}).get("suggested_cuts") or []
    if not cuts:
        raise HTTPException(400, "there is no suggested split for this scene; run Preview masks first")
    lo, hi = scene["start_frame_src"], scene["end_frame_src"]
    people, text = copy.deepcopy(scene.get("people") or []), scene.get("background_text") or ""
    existing = [s["start_frame_src"] for s in project["scenes"][1:]]
    set_cuts(project_id, CutsBody(cuts=sorted(set(existing) | set(cuts))))

    def copy_into_parts(p: dict[str, Any]) -> None:
        parts = [s for s in p["scenes"] if lo <= s["start_frame_src"] and s["end_frame_src"] <= hi]
        for s in parts:
            s["background_text"] = text
            s["people"] = [{**x, "id": store.uuid.uuid4().hex} for x in copy.deepcopy(people)]
        store.replan_scenes(p, [s["index"] for s in parts])

    return project_view(_mutate(project_id, copy_into_parts))


@router.post("/swaps/{project_id}/passes/{pass_id}/rerun")
def rerun_pass(project_id: str, pass_id: str, body: Overrides | None = None):
    project = _get(project_id)
    target = next((p for p in project["passes"] if p["id"] == pass_id), None)
    if target is None:
        raise HTTPException(404, "pass not found")
    chain = [p for p in project["passes"] if p["scene_index"] == target["scene_index"]
             and p["chunk_index"] == target["chunk_index"] and p["order"] >= target["order"]]
    if any(p["status"] in ACTIVE for p in chain):
        raise HTTPException(409, "that pass or a later one is already queued or running")

    def reset(pr: dict[str, Any]) -> None:
        for p in pr["passes"]:
            if p["id"] in {c["id"] for c in chain}:
                store.ensure_history(p)
                p.update(status="draft", job_id=None, output_path=None, raw_path=None, mean_luma=None, error=None, seconds=None)

    _mutate(project_id, reset)
    _apply_overrides(project_id, [p["id"] for p in chain], body)
    for p in sorted(chain, key=lambda x: x["order"]):
        _submit(project_id, p["id"])
    return project_view(_get(project_id))


@router.post("/swaps/{project_id}/passes/{pass_id}/cancel")
def cancel_pass(project_id: str, pass_id: str):
    project = _get(project_id)
    target = next((p for p in project["passes"] if p["id"] == pass_id), None)
    if target is None:
        raise HTTPException(404, "pass not found")
    if target["status"] == "queued":
        # Take it out of the job line too: marking the pass alone left the job in the queue, and it started later anyway.
        if _job_store is not None and target.get("job_id"):
            _job_store.cancel(target["job_id"])
        store.update_pass(project_id, pass_id, status="cancelled", job_id=None, error=None)
    elif target["status"] == "running":
        client = _client_factory()
        client.interrupt()
        client.free()
        store.update_pass(project_id, pass_id, status="cancelled", error=None)
    return project_view(_get(project_id))


@router.post("/swaps/{project_id}/open-folder")
def open_folder(project_id: str):
    """File Explorer on this PC, with the assembled film selected."""
    try:
        reveal.show_in_folder(_get(project_id)["final"].get("path"))
    except FileNotFoundError:
        raise HTTPException(404, "no assembled video yet")
    return {"ok": True}


@router.post("/swaps/{project_id}/assemble")
def assemble_swap(project_id: str):
    project = _get(project_id)
    base = store.project_dir(project)
    segments: list[list[str]] = []
    missing: list[str] = []
    temps: list[Path] = []
    # A scene taken out of the film must be at the end (the original soundtrack runs on from the start, so a gap would put it out of sync).
    flags = [bool(sc.get("removed")) for sc in project["scenes"]]
    if any(flags) and any(not f for f in flags[flags.index(True):]):
        raise HTTPException(400, "only the last scenes can be left out of the film (the soundtrack follows the original)")
    for scene in project["scenes"]:
        if scene.get("removed"):
            continue
        passes = [p for p in project["passes"] if p["scene_index"] == scene["index"]]
        files: list[str] = []
        for chunk in scene["chunks"]:
            mine = [p for p in passes if p["chunk_index"] == chunk["index"]]
            if not mine:
                tmp = base / "final" / f"orig_{scene['index']}_{chunk['index']}.mp4"
                scenes.extract_segment(project["source"]["path"], str(tmp), scene["start_frame_src"], scene["end_frame_src"],
                                       float(project["source"]["fps"]), chunk["start"], chunk["end"], None)
                temps.append(tmp)
                files.append(str(tmp))
                continue
            last = max(mine, key=lambda p: p["order"])
            if last["status"] != "done" or not last.get("output_path") or not Path(last["output_path"]).exists():
                missing.append(f"Scene {scene['index'] + 1} chunk {chunk['index'] + 1}")
            else:
                files.append(last["output_path"])
        segments.append(files)
    if missing:
        for t in temps:
            t.unlink(missing_ok=True)
        raise HTTPException(400, "not finished yet: " + ", ".join(missing))
    dest = base / "final" / f"{store._slug(project['title'])}.mp4"
    try:
        assemble.assemble_project(segments, project["source"]["path"], str(dest))
    except Exception as exc:  # noqa: BLE001
        _mutate(project_id, lambda p: p.update(final={"path": None, "status": "failed", "error": str(exc)}))
        raise HTTPException(500, f"assembly failed: {exc}")
    finally:
        for t in temps:
            t.unlink(missing_ok=True)
    return project_view(_mutate(project_id, lambda p: p.update(final={"path": str(dest), "status": "done", "error": None})))


class UseRunBody(BaseModel):
    run_id: str


@router.post("/swaps/{project_id}/passes/{pass_id}/use-run")
def use_run(project_id: str, pass_id: str, body: UseRunBody):
    """Makes an earlier run the pass's active result (the one the final video uses)."""
    project = _get(project_id)
    target = next((p for p in project["passes"] if p["id"] == pass_id), None)
    if target is None:
        raise HTTPException(404, "pass not found")
    run = next((h for h in (target.get("history") or []) if h["id"] == body.run_id), None)
    if run is None:
        raise HTTPException(404, "run not found")
    if any(p["status"] in ACTIVE for p in project["passes"] if p["scene_index"] == target["scene_index"]):
        raise HTTPException(409, "this scene has passes queued or running; wait or cancel them first")

    def apply(pr: dict[str, Any]) -> None:
        for p in pr["passes"]:
            if p["id"] == pass_id:
                p.update(status="done", error=None, output_path=run["output_path"], raw_path=run["raw_path"], mean_luma=run.get("mean_luma"),
                         lead_used=run.get("lead_used") or 0, raw_frames=run.get("raw_frames"), trim_frames=None,
                         seconds=run.get("seconds"), quality=run["quality"], width=run.get("width"), height=run.get("height"), seed=run.get("seed"))
            elif (p["scene_index"], p["chunk_index"]) == (target["scene_index"], target["chunk_index"]) and p["order"] > target["order"]:
                # a later pass was rendered on top of the previous active result; it has to be run again on this one
                p.update(status="draft", job_id=None, output_path=None, raw_path=None, mean_luma=None, error=None, seconds=None)

    return project_view(_mutate(project_id, apply))


@router.delete("/swaps/{project_id}/passes/{pass_id}/runs/{run_id}")
def delete_run(project_id: str, pass_id: str, run_id: str):
    project = _get(project_id)
    target = next((p for p in project["passes"] if p["id"] == pass_id), None)
    run = next((h for h in ((target or {}).get("history") or []) if h["id"] == run_id), None)
    if target is None or run is None:
        raise HTTPException(404, "run not found")
    if run["output_path"] == target.get("output_path"):
        raise HTTPException(409, "that run is the one in use; pick another run first")

    def apply(pr: dict[str, Any]) -> None:
        for p in pr["passes"]:
            if p["id"] == pass_id:
                p["history"] = [h for h in p["history"] if h["id"] != run_id]

    out = project_view(_mutate(project_id, apply))
    for key in ("output_path", "raw_path"):
        try:
            Path(run[key]).unlink(missing_ok=True)
        except (OSError, TypeError, KeyError):
            pass
    return out


class TrimBody(BaseModel):
    frames: int


@router.post("/swaps/{project_id}/passes/{pass_id}/trim")
def trim_pass(project_id: str, pass_id: str, body: TrimBody):
    """Re-cuts the active result to its first N frames, always from the full render, so the cut can grow back."""
    project = _get(project_id)
    target = next((p for p in project["passes"] if p["id"] == pass_id), None)
    if target is None:
        raise HTTPException(404, "pass not found")
    if target["status"] != "done" or not target.get("raw_path") or not Path(target["raw_path"]).exists():
        raise HTTPException(409, "this pass has no finished render to trim")
    cap = cv2.VideoCapture(str(target["raw_path"]))
    lead = int(target.get("lead_used") or 0)
    total = max(0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0) - lead)  # frames available from the scene's start
    cap.release()
    if not 1 <= body.frames <= max(1, total):
        raise HTTPException(400, f"keep between 1 and {total} frames")
    tmp = Path(str(target["output_path"]) + ".trim.mp4")
    try:
        scenes.cut_frames(str(target["raw_path"]), str(tmp), lead, body.frames)
    except RuntimeError as exc:
        tmp.unlink(missing_ok=True)
        raise HTTPException(500, f"trimming failed: {exc}")
    tmp.replace(target["output_path"])
    store.update_pass(project_id, pass_id, trim_frames=body.frames, raw_frames=total)
    return project_view(_get(project_id))


class ViggleBody(BaseModel):
    size: int = 640
    seed: int | None = None
    still_id: str | None = None  # one of the pass's edited stills (see /stills); wins over frame_path
    frame_path: str | None = None  # an edited frame made elsewhere; empty = Qwen edits the scene's first frame
    expression: str = ""  # what the face is doing in that frame (mouth open, gaze), told to the edit first
    clip_path: str | None = None  # a 124-frame control clip made elsewhere (e.g. several scenes joined)
    slice_start: int = 0  # where this scene starts inside that clip
    sample_step: float | None = None  # the clip is a slowed-down scene: sample the render every this many frames


@router.post("/swaps/{project_id}/passes/{pass_id}/viggle")
def viggle_pass(project_id: str, pass_id: str, body: ViggleBody):
    """Re-render a pass with Viggle-Animate: identity from one edited frame of the scene instead of a reference portrait."""
    project = _get(project_id)
    target = next((p for p in project["passes"] if p["id"] == pass_id), None)
    if target is None:
        raise HTTPException(404, "pass not found")
    if target["order"] != 0:
        raise HTTPException(400, "Viggle is only available for the first pass of a scene")
    if any(p["status"] in ACTIVE for p in project["passes"] if p["scene_index"] == target["scene_index"]):
        raise HTTPException(409, "this scene has passes queued or running; wait or cancel them first")
    if _job_store is None:
        raise HTTPException(503, "server still starting up")
    frame_path = body.frame_path
    if body.still_id:
        still = next((s for s in target.get("stills") or [] if s["id"] == body.still_id), None)
        if still is None:
            raise HTTPException(404, "still not found")
        frame_path = still["path"]
    store.update(project_id, lambda pr: [store.ensure_history(x) for x in pr["passes"] if x["id"] == pass_id])
    viggle.start(project_id, pass_id, store_mod=store, job_store=_job_store, release_wangp=_release_wangp, size=body.size, seed=body.seed,
                 frame_path=frame_path, expression=body.expression, clip_path=body.clip_path, slice_start=body.slice_start, sample_step=body.sample_step)
    return project_view(_get(project_id))


def _first_pass(project_id: str, pass_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    project = _get(project_id)
    target = next((p for p in project["passes"] if p["id"] == pass_id), None)
    if target is None:
        raise HTTPException(404, "pass not found")
    if target["order"] != 0:
        raise HTTPException(400, "stills are only available for the first pass of a scene")
    return project, target


@router.get("/swaps/{project_id}/passes/{pass_id}/still-prompt")
def still_prompt(project_id: str, pass_id: str, view: str = "front"):
    """The default instruction for editing the scene's first frame into the character (view: front or behind)."""
    project, target = _first_pass(project_id, pass_id)
    scene = next(s for s in project["scenes"] if s["index"] == target["scene_index"])
    person = next(x for x in scene["people"] if x["id"] == target["person_id"])
    cast = next((c for c in project["cast"] if c["id"] == person.get("cast_id")), None)
    if cast is None:
        raise HTTPException(400, "choose a character for this person first")
    return {"prompt": viggle.edit_prompt(person.get("target_description") or "the person", {**cast, "appearance": prompts.clean_look(cast.get("appearance") or "")},
                                         view="behind" if view == "behind" else "front")}


class StillsBody(BaseModel):
    prompt: str
    count: int = 4
    seed: int | None = None


@router.post("/swaps/{project_id}/passes/{pass_id}/stills")
def make_stills(project_id: str, pass_id: str, body: StillsBody):
    """Queue candidate stills for Viggle: Qwen edits the scene's first frame into the character, once per seed."""
    project, target = _first_pass(project_id, pass_id)
    if not body.prompt.strip():
        raise HTTPException(400, "the instruction is empty")
    if not 1 <= body.count <= viggle.STILLS_MAX:
        raise HTTPException(400, f"make between 1 and {viggle.STILLS_MAX} stills")
    if any(p["status"] in ACTIVE for p in project["passes"] if p["scene_index"] == target["scene_index"]):
        raise HTTPException(409, "this scene has passes queued or running; wait or cancel them first")
    if _job_store is None:
        raise HTTPException(503, "server still starting up")
    viggle.make_stills(project_id, pass_id, store_mod=store, job_store=_job_store, release_wangp=_release_wangp, prompt=body.prompt.strip(),
                       count=body.count, seed=body.seed, comfy_runner_factory=_still_runner_factory)
    return project_view(_get(project_id))


@router.delete("/swaps/{project_id}/passes/{pass_id}/stills/{still_id}")
def delete_still(project_id: str, pass_id: str, still_id: str):
    _, target = _first_pass(project_id, pass_id)
    still = next((s for s in target.get("stills") or [] if s["id"] == still_id), None)
    if still is None:
        raise HTTPException(404, "still not found")
    Path(still["path"]).unlink(missing_ok=True)
    store.update_pass(project_id, pass_id, stills=[s for s in target["stills"] if s["id"] != still_id])
    return project_view(_get(project_id))


@router.get("/swap-upscalers")
def swap_upscalers():
    """WanGP's spatial/temporal post-processors for video (FlashVSR, the H3 face refiner, ...), as WanGP reports them."""
    from postprocessing import catalog  # WanGP's own module; importable once the backend has initialised the session
    return catalog.call_processes(catalog.query_processes("video"))


class UpscaleBody(BaseModel):
    process_id: str = "flashvsr"
    multiplier: float = 2.0
    use_cast_photo: bool = True  # face refiner: refine the face toward the pass's cast photo (off = WanGP's generic restore)
    strength: float | None = None  # face refiner: 0-1, lower keeps more of the original face/expression (None = WanGP's default 0.75)
    prompt: str | None = None  # face refiner: None = built from the cast entry (see _refiner_prompt)


def _cast_photo(project: dict[str, Any], pass_: dict[str, Any]) -> str | None:
    """The photo of the cast member a pass puts in, if the file exists."""
    scene = next((s for s in project.get("scenes") or [] if s["index"] == pass_.get("scene_index")), None)
    person = next((x for x in (scene or {}).get("people") or [] if x["id"] == pass_.get("person_id")), None)
    cast = next((c for c in project.get("cast") or [] if c["id"] == (person or {}).get("cast_id")), None)
    path = (cast or {}).get("image_path")
    return path if path and Path(path).is_file() else None


def _refiner_prompt(project: dict[str, Any], pass_: dict[str, Any]) -> str:
    """The face refiner's prompt from the cast entry the pass puts in (so changing the character changes only the cast selection)."""
    scene = next((s for s in project.get("scenes") or [] if s["index"] == pass_.get("scene_index")), None)
    person = next((x for x in (scene or {}).get("people") or [] if x["id"] == pass_.get("person_id")), None)
    cast = next((c for c in project.get("cast") or [] if c["id"] == (person or {}).get("cast_id")), None)
    look = ", ".join(t.strip().rstrip(".") for t in ((cast or {}).get("appearance", ""), ) if t and t.strip())
    base = ("A stabilized close-up crop of the single tracked person already visible in the control video. Keep exactly the source's facial expression, "
            "gaze, mouth position, head pose and motion. Restore natural, sharp, temporally stable eyes, mouth, skin and fine facial detail. "
            "Only the face is refined; nothing new is added to the shot.")
    return f"{base} The person is {look}." if look else base


@router.post("/swaps/{project_id}/passes/{pass_id}/upscale")
def upscale_pass(project_id: str, pass_id: str, body: UpscaleBody):
    """Upscale/refine the result in use with a WanGP post-processor; the new clip is added to the history, not put in use."""
    project = _get(project_id)
    target = next((p for p in project["passes"] if p["id"] == pass_id), None)
    if target is None:
        raise HTTPException(404, "pass not found")
    if target["status"] != "done" or not target.get("output_path"):
        raise HTTPException(409, "this pass has no finished result to upscale")
    if _job_store is None:
        raise HTTPException(503, "server still starting up")
    references = None
    prompt = ""
    if body.process_id == upscale.FACE_REFINER:
        prompt = body.prompt if body.prompt is not None else _refiner_prompt(project, target)
        if body.use_cast_photo:
            photo = _cast_photo(project, target)
            references = [photo] if photo else None
    store.update(project_id, lambda pr: [store.ensure_history(x) for x in pr["passes"] if x["id"] == pass_id])
    upscale.start(project_id, pass_id, store_mod=store, job_store=_job_store, process_id=body.process_id, multiplier=body.multiplier,
                  reference_images=references, prompt=prompt, strength=body.strength if body.process_id == upscale.FACE_REFINER else None)
    return project_view(_get(project_id))


# ---- Burned-in overlay (watermark / logo) removal -------------------------------------------------------------------------------

OVERLAY_BUSY = ("queued", "running")


def _overlay(project: dict[str, Any]) -> dict[str, Any]:
    return project["source"].get("overlay") or {}


def _not_cleaning(project: dict[str, Any]) -> None:
    if _overlay(project).get("status") in OVERLAY_BUSY:
        raise HTTPException(409, "the logo is being removed from the source; wait for it to finish (scenes are cut from the cleaned video)")


def _set_overlay(project_id: str, **fields: Any) -> None:
    def apply(p: dict[str, Any]) -> None:
        p["source"].setdefault("overlay", {}).update(fields)

    store.update(project_id, apply)


def _refresh_source_media(project_id: str) -> None:
    """The source changed (cleaned or put back): the scene clips and thumbnails are cut again from it."""
    project = store.find(project_id)
    thumbs = store.project_dir(project) / "thumbs"
    for f in list(thumbs.glob("*")) if thumbs.exists() else []:
        if f.suffix in (".mp4", ".jpg"):
            f.unlink(missing_ok=True)
    if project["scenes"]:
        ensure_scene_clips(project)
        _write_thumbs(project)


def _start_overlay(project_id: str, method: str = "fast") -> None:
    """Looks for the overlay automatically and, when it finds one, removes it: "fast" = ffmpeg delogo (seconds, no GPU, done before this
    returns), "redraw" = the H3 render of the box (about 30 minutes for 18 s, a queued job)."""
    project = _get(project_id)
    if _job_store is None:
        raise HTTPException(503, "server still starting up")
    if _overlay(project).get("status") in OVERLAY_BUSY:
        raise HTTPException(409, "the logo is already being removed")
    if any(p["status"] in ACTIVE or p["status"] == "done" for p in project["passes"]):
        raise HTTPException(409, "scenes were already rendered from this source; remove the logo before rendering")
    original = project["source"].get("original_path") or project["source"]["path"]
    try:
        found = overlay.detect(original)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    base = store.project_dir(project)
    cap = cv2.VideoCapture(original)
    mid = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) // 2
    cap.release()
    overlay.draw(original, found["boxes"], base / "overlay_preview.png", frame=mid)
    if not found["boxes"]:
        _set_overlay(project_id, status="none", boxes=[], reason=found["reason"], error=None, job_id=None)
        return
    if method == "fast":
        _set_overlay(project_id, status="running", boxes=found["boxes"], reason="", error=None, job_id=None, method="fast")
        try:
            (base / "overlay").mkdir(parents=True, exist_ok=True)
            out = overlay_clean.fast_clean(original, found["boxes"], base / "overlay" / f"{Path(original).stem}_clean.mp4")
        except Exception as exc:  # noqa: BLE001
            _set_overlay(project_id, status="failed", error=str(exc))
            raise HTTPException(500, f"removing the logo failed: {exc}")

        def switch_fast(p: dict[str, Any]) -> None:
            p["source"]["original_path"] = original
            p["source"]["path"] = str(out)
            p["source"].setdefault("overlay", {}).update(status="done", error=None)

        store.update(project_id, switch_fast)
        _refresh_source_media(project_id)
        return
    _set_overlay(project_id, status="queued", boxes=found["boxes"], reason="", error=None, job_id=None, method="redraw")

    def on_queued(job_id: str) -> None:
        _set_overlay(project_id, status="queued", job_id=job_id)

    def on_running() -> None:
        _set_overlay(project_id, status="running")

    def on_done(status: str, output_path: Any = None, error: str | None = None, duration_seconds: float | None = None) -> None:
        try:
            current = _overlay(store.find(project_id))
        except store.NotFound:
            return
        if status != "done" and current.get("status") in OVERLAY_BUSY:
            cancelled = error == "Cancelled by user"
            _set_overlay(project_id, status="off" if cancelled else "failed", error=None if cancelled else (error or "failed"))

    def on_cancel() -> None:
        _set_overlay(project_id, status="off", error=None)
        client = _client_factory()
        client.interrupt()
        client.free()

    def run(_dest: Path) -> Path:
        _set_overlay(project_id, status="running", error=None)
        client = _client_factory()
        client.on_progress = lambda info: progress.set(project_id, info)  # the queue widget shows step x/y for this job (keyed by the project id)
        _release_wangp()
        client.job_started()
        try:
            client.ensure_running()
            out = overlay_clean.clean_source(original, found["boxes"], base / "overlay", client)
        except Exception as exc:  # noqa: BLE001
            if _overlay(store.find(project_id)).get("status") != "off":  # a user cancel interrupts ComfyUI and surfaces here
                _set_overlay(project_id, status="failed", error=str(exc))
            raise
        finally:
            progress.clear(project_id)
            try:
                client.free()
            finally:
                client.job_finished()

        def switch(p: dict[str, Any]) -> None:
            p["source"]["original_path"] = original
            p["source"]["path"] = str(out)
            p["source"].setdefault("overlay", {}).update(status="done", error=None)

        store.update(project_id, switch)
        _refresh_source_media(project_id)
        return out

    (base / "overlay").mkdir(parents=True, exist_ok=True)
    _job_store.submit_callable(run, base / "overlay" / "overlay_job.mp4", on_done, on_queued=on_queued, on_running=on_running, on_cancel=on_cancel)


class OverlayBody(BaseModel):
    enabled: bool
    method: str = "fast"  # "fast" (ffmpeg delogo, seconds) or "redraw" (the H3 render, ~30 min)


@router.post("/swaps/{project_id}/overlay")
def set_overlay(project_id: str, body: OverlayBody):
    """enabled: look for a burned-in logo and remove it (automatic). disabled: stop the removal, or put the original source back."""
    project = _get(project_id)
    state = _overlay(project)
    if body.enabled:
        if body.method not in ("fast", "redraw"):
            raise HTTPException(400, "method must be fast or redraw")
        _start_overlay(project_id, body.method)
        return project_view(_get(project_id))
    if state.get("status") in OVERLAY_BUSY:
        if _job_store is not None and state.get("job_id"):
            _job_store.cancel(state["job_id"])
        _set_overlay(project_id, status="off", error=None, job_id=None)
    elif state.get("status") == "done" and project["source"].get("original_path"):
        if any(p["status"] in ACTIVE or p["status"] == "done" for p in project["passes"]):
            raise HTTPException(409, "scenes were already rendered from the cleaned source")

        def back(p: dict[str, Any]) -> None:
            p["source"]["path"] = p["source"].pop("original_path")
            p["source"].setdefault("overlay", {}).update(status="off")

        store.update(project_id, back)
        _refresh_source_media(project_id)
    else:
        _set_overlay(project_id, status="off")
    return project_view(_get(project_id))


def old_sources(project: dict[str, Any]) -> list[str]:
    """The earlier copies of the film already used as a source (numbers the next copy)."""
    return [str(f) for f in (store.project_dir(project) / "source").glob("*_pass*.mp4")]


class ReplaceSourceBody(BaseModel):
    use_final: bool = False  # the project's own assembled film becomes the source (a second swap on top of the first)
    path: str | None = None  # or any video file on this PC


@router.post("/swaps/{project_id}/replace-source")
def replace_source(project_id: str, body: ReplaceSourceBody):
    """Swaps the video underneath the project for another one of the same length (typically the finished first swap, to swap a second
    person on top of it). The scenes, cast, texts and manual masks stay: every frame number is converted to the new video's frame rate
    and the boxes to its size. Passes are planned again; their earlier runs stay in each pass's history."""
    project = _get(project_id)
    _not_cleaning(project)
    if any(p["status"] in ACTIVE for p in project["passes"]):
        raise HTTPException(409, "passes are queued or running; wait or cancel them first")
    if body.use_final:
        new_path = project["final"].get("path") if project["final"].get("status") == "done" else None
        if not new_path:
            raise HTTPException(400, "assemble the final video first")
    else:
        new_path = body.path
    if not new_path or not Path(new_path).is_file():
        raise HTTPException(400, "that video file does not exist")
    if body.use_final:
        # The assembled film is rewritten by the next assembly, so the source must be its own copy (assembling onto the file it reads fails).
        copy_to = store.project_dir(project) / "source" / f"{Path(new_path).stem}_pass{len(old_sources(project)) + 1}.mp4"
        shutil.copy2(new_path, copy_to)
        new_path = str(copy_to)
    try:
        info = scenes.detect_cuts(str(new_path))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"could not read that video: {exc}")
    old = project["source"]
    old_len, new_len = old["frames"] / float(old["fps"]), info["frames"] / float(info["fps"])
    if abs(old_len - new_len) > 0.25:
        raise HTTPException(400, f"the new video is {new_len:.2f}s long and the source {old_len:.2f}s: the scenes would not line up")
    fps_ratio = info["fps"] / float(old["fps"])
    sx, sy = info["width"] / max(1, old["width"]), info["height"] / max(1, old["height"])

    def conv(f: int) -> int:
        return max(0, min(info["frames"] - 1, round(int(f) * fps_ratio)))

    cuts = sorted({conv(sc["start_frame_src"]) for sc in project["scenes"][1:]} - {0})
    built = scenes.build_scenes(cuts, info["frames"], info["fps"], store.max_chunk(project))
    if len(built) != len(project["scenes"]):
        raise HTTPException(400, "two scenes would collapse into one in the new video (they are too short)")
    for nb, ob in zip(built, project["scenes"]):
        nb["background_text"] = ob.get("background_text", "")
        nb["people"] = copy.deepcopy(ob.get("people") or [])
        if ob.get("removed"):
            nb["removed"] = True
        for person in nb["people"]:
            t = person.get("track")
            if t:
                t["frame"] = conv(t["frame"])
                if t.get("until") is not None:
                    t["until"] = conv(t["until"])
                b = t["box"]
                t["box"] = [b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy]

    def apply(p: dict[str, Any]) -> None:
        previous = {k: old.get(k) for k in ("path", "width", "height", "fps", "frames", "duration", "has_audio")}
        p["source"] = {**old, "path": str(new_path), "width": info["width"], "height": info["height"], "fps": info["fps"],
                       "frames": info["frames"], "duration": round(new_len, 2), "has_audio": info["has_audio"], "previous": previous}
        p["source"].pop("original_path", None)
        p["source"].pop("overlay", None)  # that was about the old file
        p["scenes"] = built
        old_passes = p["passes"]
        planned = store.build_plan(p)
        store.carry_history(old_passes, planned["passes"])
        p["passes"], p["plan_notes"] = planned["passes"], planned["plan_notes"]

    _mutate(project_id, apply)
    _refresh_source_media(project_id)
    return project_view(_get(project_id))
