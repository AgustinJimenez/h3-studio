"""Masked swap: akatz Character Swap V1.5 through H3 Relay 2.0, every replaced person of a scene in ONE render.

SAM 3.1 finds each chosen person (a short description + largest/leftmost/rightmost/index) on the scene's first frame
and tracks them; only the union of their masks is regenerated, so everyone else and the background are copied from the
source. Each person's photo is <Picture N> and one prompt says who becomes whom. Found 2026-10-29 (see AGENTS.md
"Character swap: current best"): stacking one pass per person re-encodes earlier swaps and grades each person
differently, and without masks the LoRA swaps whoever is most prominent.

relay_graph.json is akatz-ai's "H3-Character-Swap-Relay-V2" API prompt (akatz-ai/MiniMax-H3-Character-Swap-LoRA,
examples/); this module only fills its inputs and duplicates its SAM chain per person.
"""

from __future__ import annotations

import copy
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from . import graph, prompts, scenes

SWAP_LORA = "h3_character_swap_v1.5_akatz.safetensors"
TURBO_LORA = "minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors"
SAM_MODEL = "sam3.1_multiplex_fp16.safetensors"
RELAY_NODE_DIR = "h3-relay"
RESOLUTION = {"preview": "480", "final": "768"}
SELECTIONS = ("largest", "leftmost", "rightmost", "index")
SAVE_NODE = "save"
# The SAM part of the template, duplicated once per extra person (suffix _p1, _p2...).
SAM_CHAIN = ("subject", "first_frame", "detect", "select", "track", "mask", "recover", "expand_mask")
_TEMPLATE = Path(__file__).with_name("relay_graph.json")

PROMPT_TAIL = ("Keep each reference character's face, hair and clothing. Follow the source performance's pose, gaze, expression "
               "and movement. Preserve the scene and the other people.")


class MaskedError(RuntimeError):
    pass


def template() -> dict[str, Any]:
    g = json.loads(_TEMPLATE.read_text(encoding="utf-8"))
    g.pop("mask_preview", None)
    return g


def _suffix(i: int) -> str:
    return "" if i == 0 else f"_p{i}"


def is_external(person: dict[str, Any]) -> bool:
    """A person whose mask comes from a manual track (a box on any frame, SAM 2.1; swap/track.py) instead of SAM 3.1's first-frame
    text detection. In a scene's people it has `track`; in the entries handed to build_graph it has `mask_video` (the uploaded masks)."""
    return bool(person.get("mask_video") or person.get("track"))


EXTERNAL_EXPAND_PX = 32  # the Relay expand node's 64 px redraws a lot of background around a thin arm; a manual mask needs less


def _add_external(g: dict[str, Any], j: int, person: dict[str, Any]) -> str:
    """The masks of an external person: the uploaded black/white mask video, scaled to the prepared canvas, binarised and grown.
    GrowMask (not the Relay expand node) because that node refuses any frame without the person, and an arm that enters late
    or leaves early has such frames by design."""
    p = f"ext{j}_"
    g[p + "video"] = {"class_type": "LoadVideo", "inputs": {"file": person["mask_video"]}}
    g[p + "frames"] = {"class_type": "GetVideoComponents", "inputs": {"video": [p + "video", 0]}}
    g[p + "size"] = {"class_type": "GetImageSize", "inputs": {"image": ["prepare", 0]}}
    g[p + "scaled"] = {"class_type": "ImageScale", "inputs": {"image": [p + "frames", 0], "upscale_method": "nearest-exact",
                                                              "width": [p + "size", 0], "height": [p + "size", 1], "crop": "disabled"}}
    g[p + "mask"] = {"class_type": "ImageToMask", "inputs": {"image": [p + "scaled", 0], "channel": "red"}}
    g[p + "bin"] = {"class_type": "ThresholdMask", "inputs": {"mask": [p + "mask", 0], "value": 0.5}}
    g[p + "grow"] = {"class_type": "GrowMask", "inputs": {"mask": [p + "bin", 0], "expand": int(person.get("expand_px") or EXTERNAL_EXPAND_PX),
                                                          "tapered_corners": True}}
    return p + "grow"


def _add_people(g: dict[str, Any], people: list[dict[str, Any]]) -> str:
    """One SAM chain per SAM person (the template's for the first) and one mask-video chain per external person; returns the node
    holding the merged generation mask. <Picture N> order is the order of `people`, whatever kind each person is."""
    sam = [p for p in people if not p.get("mask_video")]
    ext = [p for p in people if p.get("mask_video")]
    base_expand = g["expand_mask"]["inputs"]["expansion_px"] if "expand_mask" in g else 64
    for k, person in enumerate(sam):
        sfx = _suffix(k)
        if k:
            for name in SAM_CHAIN:
                node = copy.deepcopy(g[name])
                for key, value in node["inputs"].items():
                    if isinstance(value, list) and value and value[0] in SAM_CHAIN:
                        node["inputs"][key] = [value[0] + sfx, value[1]]
                g[name + sfx] = node
        g["subject" + sfx]["inputs"]["text"] = sam_text(person)
        select = person.get("select") or "largest"
        if select not in SELECTIONS:
            raise MaskedError(f"unknown selection {select!r}")
        g["select" + sfx]["inputs"]["selection"] = select
        g["select" + sfx]["inputs"]["index"] = int(person.get("index") or 0)
        # How far beyond the tracked silhouette the model may redraw: a new character wider than the original (a hat brim,
        # more hair) is cut at this edge. The template's 64 px redraws little background; more lets the new outline grow.
        # (Each later chain is copied from the first one, so set the margin explicitly, never inherit it.)
        g["expand_mask" + sfx]["inputs"]["expansion_px"] = (
            max(0, min(256, int(person["expand_px"]))) if person.get("expand_px") else base_expand)
    sources = ["expand_mask" + _suffix(k) for k in range(len(sam))]
    if not sam:  # nothing for SAM to find: its whole chain (and checkpoint) is dropped from the graph
        for name in SAM_CHAIN + ("sam",):
            g.pop(name, None)
    sources += [_add_external(g, j, person) for j, person in enumerate(ext)]
    merged = sources[0]
    for n, source in enumerate(sources[1:], start=1):
        name = f"mask_union_{n}"
        g[name] = {"class_type": "MaskComposite", "inputs": {"destination": [merged, 0], "source": [source, 0], "x": 0, "y": 0, "operation": "add"}}
        merged = name
    return merged


def build_graph(*, video_name: str, people: list[dict[str, Any]], prompt: str, quality: str, seed: int, prefix: str,
                unet: str = graph.UNET, ref_image_size: str = "match", turbo: bool = True,
                steps: int | None = None) -> dict[str, Any]:
    """people: [{image_name, sam_text, select, index}] in <Picture N> order. ref_image_size: "match" shrinks each reference to the
    render's pixel area, "max" keeps up to a 2048 px short edge (best identity from a character sheet, several times slower)."""
    if not people:
        raise MaskedError("a masked pass needs at least one person")
    g = template()
    g["model"]["inputs"]["unet_name"] = unet
    g["turbo"]["inputs"]["lora_name"] = TURBO_LORA
    g["adapter"]["inputs"]["lora_name"] = SWAP_LORA
    if not turbo:  # swap LoRA alone: the 8-step Turbo LoRA leaves the chain, so the sampler needs more steps (12 unless given)
        g["adapter"]["inputs"]["model"] = list(g["turbo"]["inputs"]["model"])
        del g["turbo"]
        g["schedule"]["inputs"]["steps"] = 12
    if steps:
        g["schedule"]["inputs"]["steps"] = int(steps)
    g["sam"]["inputs"]["ckpt_name"] = SAM_MODEL
    g["source"]["inputs"]["file"] = video_name
    g["prepare"]["inputs"]["resolution"] = RESOLUTION.get(quality, RESOLUTION["final"])
    g["plan"]["inputs"]["seed"] = int(seed)
    merged = _add_people(g, people)
    if merged != "expand_mask":
        for name, node in g.items():
            if name.startswith("mask_union_"):
                continue
            for key, value in node["inputs"].items():
                if value == ["expand_mask", 0]:
                    node["inputs"][key] = [merged, 0]
    rc = g["reference_conditioning"]["inputs"]
    rc["prompt"] = prompt
    rc["ref_image_size"] = ref_image_size if ref_image_size in ("match", "max") else "match"
    for i, person in enumerate(people):
        ref = "reference" if i == 0 else f"reference_p{i}"
        g[ref] = {"class_type": "LoadImage", "inputs": {"image": person["image_name"]}}
        rc[f"ref_images.ref_image_{i}"] = [ref, 0]
    g[SAVE_NODE]["inputs"]["filename_prefix"] = prefix
    return g


def build_mask_graph(*, video_name: str, people: list[dict[str, Any]], quality: str, prefix: str) -> dict[str, Any]:
    """SAM only, no generation (~20 s): each person's tracked mask saved as an image sequence, plus the prepared frames."""
    full = template()
    full["sam"]["inputs"]["ckpt_name"] = SAM_MODEL
    full["source"]["inputs"]["file"] = video_name
    full["prepare"]["inputs"]["resolution"] = RESOLUTION.get(quality, RESOLUTION["final"])
    _add_people(full, people)
    keep = {"source", "prepare", "sam"} | {name + _suffix(i) for i in range(len(people)) for name in ("subject", "first_frame", "detect", "select", "track", "mask")}
    g = {k: v for k, v in full.items() if k in keep}
    for i in range(len(people)):
        sfx = _suffix(i)
        g[f"mask_img{sfx}"] = {"class_type": "MaskToImage", "inputs": {"mask": ["mask" + sfx, 0]}}
        g[f"mask_save{sfx}"] = {"class_type": "SaveImage", "inputs": {"images": [f"mask_img{sfx}", 0], "filename_prefix": f"{prefix}_p{i}"}}
    g["frames_save"] = {"class_type": "SaveImage", "inputs": {"images": ["prepare", 0], "filename_prefix": f"{prefix}_frame"}}
    return g


def sam_text(person: dict[str, Any]) -> str:
    """What SAM looks for: the person's own description, else the older target_description, else "person"."""
    return (person.get("sam_text") or person.get("target_description") or "person").strip()


# Cast cards come from the clip editor's characters, written for generating new clips: they can carry voice notes, a
# "<Name>'s exact facial identity:" lead-in and "He never speaks." A swap copies the source's mouth movement and keeps its
# audio, so none of that belongs in the description (a "never speaks" would fight a talking source).
_SPEECH = re.compile(r"[^.;]*\b(?:never speaks?|does not speak|doesn't speak|no (?:dialogue|speech|talking)|silent|mute)\b[^.;]*[.;]?", re.I)
_LEAD_IN = re.compile(r"^[^:]{0,40}\b(?:exact )?(?:facial )?identity\s*:\s*", re.I)


def _clean(text: str) -> str:
    t = prompts.clean_look(text or "")
    t = _SPEECH.sub("", t)
    t = _LEAD_IN.sub("", t.strip())
    return re.sub(r"\s+", " ", t).strip().rstrip(".;, ")


def describe(cast: dict[str, Any]) -> str:
    """Head-to-toe description from the cast card (an ordinary photo plus this worked; a bare prompt did not)."""
    parts = [_clean(str(cast.get(k) or "")) for k in ("appearance", "body", "outfit")]
    parts = [p for p in parts if p]
    return ", ".join([parts[0]] + [p[:1].lower() + p[1:] for p in parts[1:]]) if parts else ""


def _background(text: str) -> str:
    # In a close-up the mask covers most of the frame, and without this the reference photo's own background and framing
    # come through (a park behind a man crying in a dark room).
    text = (text or "").strip().rstrip(".")
    lead = "The framing, camera distance and background stay exactly as in <Video 1>"
    return f"{lead}: {text}." if text else f"{lead}."


def build_prompt(entries: list[tuple[dict[str, Any], dict[str, Any]]], background: str = "") -> str:
    """entries: [(scene person, cast entry)] in <Picture N> order; background: the scene's own background, in words."""
    if not entries:
        raise MaskedError("no people to replace")
    if len(entries) == 1:
        person, cast = entries[0]
        who = sam_text(person) if (person.get("sam_text") or person.get("target_description")) else ""
        lead = f"Replace the selected person in <Video 1>{f', {who},' if who else ''} with the character in <Picture 1>"
        detail = describe(cast)
        return f"{lead}{': ' + detail if detail else ''}. {PROMPT_TAIL} {_background(background)}"
    lines = [f"Replace the {len(entries)} selected people in <Video 1>."]
    for i, (person, cast) in enumerate(entries, start=1):
        who = sam_text(person) if (person.get("sam_text") or person.get("target_description")) else f"selected person {i}"
        detail = describe(cast)
        lines.append(f"The {who} becomes the character in <Picture {i}>{': ' + detail if detail else ''}.")
    return " ".join(lines + [PROMPT_TAIL, _background(background)])


def setup_status(comfy_root: Path) -> dict[str, Any]:
    """Which pieces of the masked recipe are installed in ComfyUI (by file), with what is missing."""
    models = comfy_root / "models"
    checks = {
        "H3 Relay nodes (custom_nodes/h3-relay, github.com/akatz-ai/h3-relay)": (comfy_root / "custom_nodes" / RELAY_NODE_DIR / "__init__.py").is_file(),
        f"Swap LoRA loras/{SWAP_LORA} (akatz-ai/MiniMax-H3-Character-Swap-LoRA, h3_character_swap_v1.5.safetensors)": (models / "loras" / SWAP_LORA).is_file(),
        f"Turbo LoRA loras/{TURBO_LORA} (lightx2v/Minimax-h3-Turbo)": (models / "loras" / TURBO_LORA).is_file(),
        f"SAM checkpoints/{SAM_MODEL} (Comfy-Org/sam3.1)": (models / "checkpoints" / SAM_MODEL).is_file(),
        f"Base model diffusion_models/{graph.UNET}": (models / "diffusion_models" / graph.UNET).is_file(),
    }
    missing = [name for name, ok in checks.items() if not ok]
    return {"ready": not missing, "missing": missing}


def mask_report(mask_files: list[list[Path]], names: list[str]) -> dict[str, Any]:
    """Per-person coverage from saved mask frames: warnings for a person missing on the first frame (they enter late:
    start the scene at their first frame), lost mid-scene, or two people sharing most of one mask."""
    import cv2
    import numpy as np

    return mask_report_arrays([np.stack([(cv2.imread(str(f), cv2.IMREAD_GRAYSCALE) > 127) for f in files]) for files in mask_files], names)


def mask_report_arrays(masks: list[Any], names: list[str], external: Any = ()) -> dict[str, Any]:
    """The same report from masks already in memory: bool arrays [frames, h, w], one per person, all the same size. `external` = the
    indexes of people with a manual track: they may enter late or leave early (their mask is allowed to be empty on other frames), so
    they get a note with the frames they cover instead of the first-frame and lost-frame warnings."""
    import numpy as np

    warnings: list[str] = []
    notes: list[str] = []
    first_seen: list[int | None] = []
    lost_spans: list[list[list[int]]] = []  # per person: [first, last] frame ranges (inclusive) where SAM did not find them
    for idx, (name, frames) in enumerate(zip(names, masks)):
        areas = [int(m.sum()) for m in frames]
        present = [a > 4 for a in areas]
        first = next((i for i, p in enumerate(present) if p), None)
        first_seen.append(first)
        lost_spans.append([] if first is None or idx in external else _spans([not p for p in present]))
        if first is None:
            warnings.append(f"{name}: the tracker found nothing. Check the box and the frame it is on." if idx in external
                            else f"{name}: SAM did not find this person. Describe them differently (what they wear, hair, where they stand).")
            continue
        if idx in external:
            notes.append(f"{name}: manual mask on frames {first}-{max(i for i, p in enumerate(present) if p)} of {len(present)}")
            continue
        if first > 0:
            warnings.append(f"{name}: not found on the first frame (first seen at frame {first}). Start the scene at frame {first} or describe them differently.")
        lost = [i for i, p in enumerate(present) if not p and i > first]
        if lost:
            warnings.append(f"{name}: lost at {len(lost)} frame(s) from frame {lost[0]}; the render will refuse this. Split the scene there.")
    for a in range(len(masks)):
        for b in range(a + 1, len(masks)):
            overlap = [(x & y).sum() / max(1, min(x.sum(), y.sum())) for x, y in zip(masks[a], masks[b]) if x.any() and y.any()]
            if overlap and float(np.mean(overlap)) > 0.6:
                warnings.append(f"{names[a]} and {names[b]} select mostly the same person. Change one description or selection.")
    return {"warnings": warnings, "first_seen": first_seen, "notes": notes, "lost_spans": lost_spans}


def _spans(flags: list[bool]) -> list[list[int]]:
    """Runs of True as [first, last] index pairs."""
    out: list[list[int]] = []
    for i, f in enumerate(flags):
        if f and (not out or out[-1][1] != i - 1):
            out.append([i, i])
        elif f:
            out[-1][1] = i
    return out


MIN_LOST_RUN = 6  # a gap shorter than this is flicker, not a reason to cut the scene
MIN_PART = 5  # no part of a split scene may be shorter than this many source frames


def suggest_cuts(lost_spans: list[list[list[int]]], frames_n: int, start_src: int, end_src: int, src_fps: float) -> list[int]:
    """Source frames (each the first frame of a new part) that cut a scene where a person disappears and where they are back, so each
    part either has the person on every frame or nobody (the nobody parts can keep the original footage). Frames are 24 fps scene-local
    in `lost_spans` and become source frames here."""
    raw: set[int] = set()
    for spans in lost_spans:
        for a, b in spans:
            if b - a + 1 < MIN_LOST_RUN:
                continue
            for idx in (a, b + 1):
                if 0 < idx < frames_n:
                    raw.add(start_src + round(idx * src_fps / 24.0))
    cuts: list[int] = []
    for c in sorted(raw):
        if c - start_src < MIN_PART or end_src + 1 - c < MIN_PART:
            continue
        if cuts and c - cuts[-1] < MIN_PART:
            continue
        cuts.append(c)
    return cuts


def extract_scene_clip(project: dict[str, Any], scene: dict[str, Any], dest: Path) -> int:
    """The whole scene at 24 fps, with the source's sound for that span when there is any (Relay uses it for lip
    timing); returns the frame count."""
    silent = dest.with_name(dest.stem + "_silent.mp4")
    scenes.extract_segment(project["source"]["path"], str(silent), scene["start_frame_src"], scene["end_frame_src"],
                           float(project["source"]["fps"]), 0, scene["frames_24"] - 1, None)
    start = scene["start_frame_src"] / float(project["source"]["fps"])
    duration = scene["frames_24"] / scenes.FPS
    r = subprocess.run([scenes.ffmpeg_exe(), "-v", "error", "-y", "-i", str(silent), "-ss", f"{start:.4f}", "-t", f"{duration:.4f}",
                        "-i", project["source"]["path"], "-map", "0:v", "-map", "1:a?", "-c:v", "copy", "-c:a", "aac", str(dest)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        silent.replace(dest)
    else:
        silent.unlink(missing_ok=True)
    return scene["frames_24"]


def pass_people(project: dict[str, Any], scene: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    cast = {c["id"]: c for c in project["cast"]}
    out = []
    for person in sorted(scene.get("people") or [], key=lambda x: x["order"]):
        entry = cast.get(person.get("cast_id"))
        if entry is None:
            raise MaskedError("a person in this scene has no character chosen")
        if not entry.get("image_path"):
            raise MaskedError(f"{entry.get('name') or 'a character'} has no photo")
        out.append((person, entry))
    return out
