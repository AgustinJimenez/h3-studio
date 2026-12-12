"""Edit one picked frame with Qwen image edit: new people from reference images, optionally one person at a time inside a mask.

Why masks: Qwen applied to a frame with two people to replace mixed up which reference goes to whom and rewrote the pose (tested on the
Techno Viking clip). With a mask per person each edit is its own job: Qwen sees the whole frame and ONE person's references, and only
the pixels inside that person's mask are taken from its answer, so everything else stays exactly as in the video."""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np

from . import segment

TAKES_MAX = 6
KEEP = "Keep everything else exactly as in image 1: the background, the other people, the lighting, the camera angle and the pose of every body, photorealistic."


def person_prompt(label: str, ref_count: int, looks: str = "") -> str:
    """The default instruction for one person: image 1 is the frame crop where that person is painted as a flat gray silhouette (it gives
    the pose, the direction he faces and the size), images 2.. are that person's references."""
    refs = "image 2" if ref_count <= 1 else "images 2" + "".join(f", {i}" for i in range(3, ref_count + 1))
    looks = f": {looks.strip().rstrip('.')}" if looks.strip() else ""
    return (f"Replace the flat gray silhouette in image 1 ({label}) with the person from {refs}, wearing the outfit shown there{looks}. "
            f"His body fills exactly the gray shape, in the same pose, facing the same direction and at the same size. {KEEP}")


def frame_prompt(prompt: str, ref_count: int) -> str:
    """The user's own text when there is one, else a generic single-person replacement."""
    return prompt.strip() or person_prompt("the person", ref_count)


CROP_MARGIN = 0.45
CROP_LONG_SIDE = 1024


def crop_box(mask: np.ndarray, width: int, height: int, margin: float = CROP_MARGIN) -> tuple[int, int, int, int]:
    """The mask's bounding box grown by `margin` on every side (at least 256 px each way), kept inside the frame."""
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return 0, 0, width, height
    bx0, bx1, by0, by1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    w, h = max(256, int((bx1 - bx0) * (1 + 2 * margin))), max(256, int((by1 - by0) * (1 + 2 * margin)))
    cx, cy = (bx0 + bx1) // 2, (by0 + by1) // 2
    x0, y0 = max(0, cx - w // 2), max(0, cy - h // 2)
    x1, y1 = min(width, x0 + w), min(height, y0 + h)
    x0, y0 = max(0, x1 - w), max(0, y1 - h)
    return x0, y0, x1, y1


GROW_FRACTION = 0.025


def silhouette(mask: np.ndarray, fraction: float) -> np.ndarray:
    """The mask grown by `fraction` of its crop's long side."""
    k = max(3, int(max(mask.shape[:2]) * fraction) | 1)
    return cv2.dilate(mask.astype(np.uint8), np.ones((k, k), np.uint8)).astype(bool)


def upscale_for_edit(crop: np.ndarray) -> np.ndarray:
    """A small crop is enlarged so its long side is about CROP_LONG_SIDE; Qwen draws faces better on a bigger person."""
    long_side = max(crop.shape[:2])
    if long_side >= CROP_LONG_SIDE:
        return crop
    k = CROP_LONG_SIDE / long_side
    return cv2.resize(crop, (int(round(crop.shape[1] * k / 8) * 8), int(round(crop.shape[0] * k / 8) * 8)), interpolation=cv2.INTER_CUBIC)


def _read(path: str) -> np.ndarray:
    return cv2.imdecode(np.fromfile(str(path), np.uint8), 1)


def _write(path: str, img: np.ndarray) -> None:
    cv2.imencode(".png", img)[1].tofile(str(path))


def start(project_id: str, frame_id: str, *, store_mod: Any, job_store: Any, release_wangp: Callable[[], None], count: int = 1, seed: int | None = None,
          client_factory: Callable[[], Any] | None = None, qwen_factory: Callable[..., Callable[[Path], Path]] | None = None,
          painter: str = "qwen", session: Any = None,
          box_masks: Callable[..., list[np.ndarray]] | None = None, text_masks: Callable[..., list[np.ndarray]] | None = None) -> None:
    """Queue one job that makes `count` takes of the frame. Each take is added to the frame as soon as it exists."""
    project = store_mod.find(project_id)
    frame = store_mod.get_frame(project, frame_id)
    base_seed = int(seed if seed is not None else project["settings"]["seed"])
    seeds = [base_seed + i * 101 for i in range(max(1, min(TAKES_MAX, int(count))))]
    out_dir = Path(store_mod.project_dir(project)) / "frames"
    refs_by_id = {r["id"]: r for r in project["refs"]}
    box_masks = box_masks or segment.masks_from_boxes
    text_masks = text_masks or segment.masks_from_text

    def make_qwen(params: dict[str, Any], keep_loaded: bool) -> Callable[[Path], Path]:
        if painter == "ideogram":
            from . import ideogram_painter
            return ideogram_painter.make_runner(params, session)
        if qwen_factory:
            return qwen_factory(params, release_wangp)
        from .. import comfy
        return comfy.make_runner(params, release_wangp, keep_loaded=lambda: keep_loaded)

    def ref_paths(ids: list[str]) -> list[str]:
        return [refs_by_id[i]["path"] for i in ids if i in refs_by_id]

    def run(_dest: Path) -> Path:
        fresh = store_mod.get_frame(store_mod.find(project_id), frame_id)
        store_mod.update_frame(project_id, frame_id, status="running", error=None)
        image = Path(fresh["image_path"])
        people = [p for p in fresh.get("people") or []]
        masks: list[np.ndarray] = []
        if people:
            release_wangp()
            boxed = [i for i, p in enumerate(people) if p.get("box")]
            texted = [i for i, p in enumerate(people) if not p.get("box")]
            masks = [None] * len(people)  # type: ignore[list-item]
            if boxed:
                for i, m in zip(boxed, box_masks(image, [people[i]["box"] for i in boxed])):
                    masks[i] = m
            if texted:
                client = (client_factory or __import__("backend.swap.runner", fromlist=["ComfyClient"]).ComfyClient)()
                for i, m in zip(texted, text_masks(client, image, [people[i] for i in texted], frame_id[:8])):
                    masks[i] = m
            overlay = out_dir / f"{frame_id}_masks.jpg"
            segment.overlay(image, masks, overlay)
            store_mod.update_frame(project_id, frame_id, mask_preview=str(overlay))
        total_steps = len(seeds) * max(1, len(people))
        step = 0
        last: Path = image
        for s in seeds:
            current = image
            if not people:
                step += 1
                params = {"prompt": frame_prompt(fresh.get("prompt") or "", len(ref_paths(fresh.get("ref_ids") or []))), "seed": s,
                          "output_prefix": f"h3studio/remake_{frame_id[:8]}", "source_paths": [str(image)] + ref_paths(fresh.get("ref_ids") or [])}
                made = make_qwen(params, step < total_steps)(out_dir / f"{frame_id}_{s}_qwen")
                current = Path(made)
            else:
                for i, person in enumerate(people):
                    step += 1
                    refs = ref_paths(person.get("ref_ids") or fresh.get("ref_ids") or [])
                    cast = next((c for c in project.get("cast") or [] if c.get("id") == person.get("cast_id")), None)
                    prompt = (person.get("prompt") or "").strip() or person_prompt(person.get("label") or "the person", len(refs), (cast or {}).get("description") or "")
                    base_img = _read(str(current))
                    # Qwen gets a close crop around this person (the rest of the crowd is cut away and the person is larger),
                    # and only the pixels inside the person's mask are taken back from its answer.
                    x0, y0, x1, y1 = crop_box(masks[i], base_img.shape[1], base_img.shape[0])
                    crop = base_img[y0:y1, x0:x1]
                    # the person (a little grown, so a bare shoulder or a sleeve at the edge is covered too) is painted flat gray
                    grown = silhouette(masks[i][y0:y1, x0:x1], GROW_FRACTION)
                    painted = crop.copy()
                    painted[grown] = (128, 128, 128)
                    crop_path = out_dir / f"{frame_id}_{s}_p{i}_crop.png"
                    _write(str(crop_path), upscale_for_edit(painted))
                    params = {"prompt": prompt, "seed": s, "output_prefix": f"h3studio/remake_{frame_id[:8]}_p{i}",
                              "source_paths": [str(crop_path)] + refs}
                    made = make_qwen(params, step < total_steps)(out_dir / f"{frame_id}_{s}_p{i}_qwen")
                    edit = cv2.resize(_read(str(made)), (crop.shape[1], crop.shape[0]), interpolation=cv2.INTER_LANCZOS4)
                    merged = base_img.copy()
                    merged[y0:y1, x0:x1] = segment.composite(crop, edit, grown, grow=9)
                    current = out_dir / f"{frame_id}_{s}_after{i}.png"
                    _write(str(current), merged)
            take_id = uuid.uuid4().hex[:8]
            final = out_dir / f"{frame_id}_take_{take_id}.png"
            _write(str(final), _read(str(current)))
            entry = {"id": take_id, "path": str(final), "seed": s, "created_at": time.time()}

            def add(p: dict[str, Any]) -> None:
                f = store_mod.get_frame(p, frame_id)
                f["takes"] = list(f.get("takes") or []) + [entry]
                f.setdefault("chosen", None)
                if not f.get("chosen"):
                    f["chosen"] = take_id
            store_mod.mutate(project_id, add)
            last = final
        return last

    def on_done(status: str, output_path: Any = None, error: str | None = None, duration_seconds: float | None = None) -> None:
        store_mod.update_frame(project_id, frame_id, status="done" if status == "done" else "failed", job_id=None,
                               error=None if status == "done" else (error or "editing the frame failed"))

    def queued(job_id: str) -> None:
        store_mod.update_frame(project_id, frame_id, status="queued", job_id=job_id, error=None)

    job_store.submit_callable(run, out_dir / "unused.png", on_done, on_queued=queued)
