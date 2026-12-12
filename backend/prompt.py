"""Assembles a MiniMax H3 Ref2VA six-section prompt string from a video's
characters + base_prompt plus one clip's shot-specific detailed_description,
and merges a video's template_settings + a clip's own fields into a full
WanGP settings dict ready for shared.api's session.submit_task().

subject_definitions and retention_analysis are NOT free text — they're
always derived from the video's characters list, so identity/wardrobe/
reference wiring stays consistent instead of being retyped by hand per
video. Reference field names (image_refs, video_guide[2], audio_guide[2])
and the video_prompt_type/audio_prompt_type letters that activate them come
from models/minimax_h3/minimax_h3_handler.py's reference_mode block —
confirmed from source, not guessed:
  - image_refs: list[str], activated by "I" (or "KI") in video_prompt_type.
  - video_guide / video_guide2: single paths, activated by "V-" (one) or
    "V+-" (two) in video_prompt_type. Max 2 total.
  - audio_guide / audio_guide2: single paths, activated by "A" (one) or
    "AB" (two) in audio_prompt_type. Max 2 total.
"""

from __future__ import annotations

import random
import re
from pathlib import Path
from typing import Any

SECTION_ORDER = [
    "subject_definitions",
    "summary",
    "retention_analysis",
    "detailed_description",
    "overall_soundscape",
    "non_diegetic_music",
]

DEFAULT_BASE_PROMPT = {
    "summary": "",
    "overall_soundscape": "",
    "non_diegetic_music": "",
}

# Known-good defaults, taken from the proven mansion-entrance debug settings
# (prompts_reference/mansion_entrance/settings_full_model_debug320p.json).
# A video's template_settings overrides whatever it specifies on top of this.
# IN-PROGRESS EXPERIMENT (2026-09-13): defaulted to the 8-step PDD pruned
# checkpoint instead of the standard 20-step Ref2VA to test speed vs.
# quality trade-off (~39% faster on a single test: 206s vs 338s at 540p,
# same character/prompt, no visible quality regression). Not yet validated
# across multiple characters/scenes/resolutions -- if quality issues show up
# in broader use, revert model_type/model_filename/num_inference_steps/
# guidance_phases to the minimax_h3_ref2va values (see git history for this
# file, or defaults/minimax_h3_ref2va.json's int8_convrot URL).
DEFAULT_TEMPLATE_SETTINGS = {
    "model_type": "minimax_h3_ref2va_pruned_pdd",
    "model_filename": "https://huggingface.co/DeepBeepMeep/MiniMax-H3/resolve/main/MiniMax-H3-Ref2VA-pruned_rank8_int8_convrot.safetensors",
    "resolution": "1280x704",
    "num_inference_steps": 8,
    "guidance_phases": 1,
    "flow_shift": 12.0,
    "sample_solver": "euler",
    "skip_steps_cache_type": "first_block",
    "skip_steps_multiplier": 0.08,
    "skip_steps_start_step_perc": 25,
    "override_profile": 5,
    "override_attention": "sol",
    "video_prompt_type": "",
    "audio_prompt_type": "VV",
    # shared.api's task validation is stricter than the `wgp.py --process`
    # CLI path: it hard-rejects overlap 0 ("Windows Frames Overlap must be
    # at least 1") even for a single-window clip where overlap is a no-op.
    "sliding_window_overlap": 1,
    "sliding_window_color_correction_strength": 0,
    "sliding_window_overlap_noise": 0,
    "sliding_window_discard_last_frames": 0,
    "sliding_window_trim_first_frames": 0,
    "image_refs_relative_size": 100,
    "remove_background_images_ref": 1,
    "activated_loras": [],
    "loras_multipliers": "",
}

DEFAULT_VIDEO_LENGTH = 362  # ~15s @ 24fps, the single-sliding-window ceiling

# Applied to every generation's detailed_description, not just characters with
# a stylized (cartoon) reference — all subjects here are meant to render as
# real photorealistic people, so this is baseline quality language, not a
# one-off fix. From prompts_reference/h3_quality_presets.md's cinematic_realistic
# block.
CINEMATIC_REALISM_PRESET = (
    "Photorealistic, cinematic color grading, natural film grain, realistic "
    "skin texture and lighting, no over-smoothing or plastic look, no cartoon "
    "or illustrated rendering anywhere in the shot."
)

_UPSCALE_STATUS = {"status": "none", "job_id": None, "output_path": None, "error": None}

DEFAULT_CHARACTER = {
    # "person" (default) or "environment": a location/set tracked as its own
    # <Subject N> ("<Subject 2> is the living-room environment in <Picture 3>,
    # featuring ..."), per MiniMax's Ref2VA guide -- keeps every shot in the
    # same room. Environments are left out of the people-cardinality directive.
    "kind": "person",
    "name": "",
    "identity_description": "",
    "wardrobe_notes": "",
    "retention": "fully_preserved",
    "references": [],
    # Reference-video "studio": any number of small generated videos from
    # this character's raw refs (a neutral turnaround, an angry close-up, a
    # specific pose...), each independently upscalable and frame-pickable.
    "reference_videos": [],
    # Which entry in reference_videos[] (if any) substitutes for this
    # character's raw references in real clip/other-reference-video
    # generations — at most one at a time, replaces the old boolean
    # use_reference_video (which only made sense with a single video).
    "active_reference_video_id": None,
    # Character image generator (Qwen-Image 2.1 + an optional character LoRA):
    # stills generated from text or by editing existing images, any of which
    # can then be promoted into references[] via "use as reference".
    # provider: "comfyui" (default — WanGP's native Qwen 2.1 edits came out
    # broken in an A/B, see comfy.py) or "wangp".
    "image_gen": {"provider": "comfyui", "lora": "", "lora_multiplier": 1.0, "trigger": ""},
    "generated_images": [],
}

# Qwen-Image 2.1 through WanGP's own native integration (models/qwen21) —
# the same JobStore/session as H3, so switching models is just a model reload.
CHARACTER_IMAGE_MODEL_TYPE = "qwen_image_21_7B"
CHARACTER_IMAGE_MODEL_FILENAME = "https://huggingface.co/DeepBeepMeep/Qwen_image_2/resolve/main/qwen_image_21_7B_int8_convrot.safetensors"
# "wide" (16:9) matches the H3 clip frame, for storyboard first frames; it
# also applies to edits (the other aspects follow the edit source's size).
CHARACTER_IMAGE_ASPECTS = {"square": "1024x1024", "portrait": "896x1152", "landscape": "1152x896", "wide": "1344x768"}
# The same aspects for H3 stills (provider "h3still", comfy.build_h3_still_graph), at ~2-3 MP where H3 stills look best.
H3_STILL_ASPECTS = {"square": "1536x1536", "portrait": "1344x1728", "landscape": "1728x1344", "wide": "2048x1152"}
# Ideogram 4.6 Dev through WanGP (provider "ideogram", added 2026-12-12): text to image, or an edit of the FIRST source image
# (video_prompt_type "KI": image 1 is edited and sets the output shape, Snapback copies its untouched pixels back).
IDEOGRAM_MODEL_TYPE = "ideogram4_6"
IDEOGRAM_MODEL_FILENAME = "https://huggingface.co/DeepBeepMeep/Ideogram4/resolve/main/Ideogram4_6_Transformer_int8_convrot.safetensors"
IDEOGRAM_ASPECTS = {"square": "1024x1024", "portrait": "896x1152", "landscape": "1152x896", "wide": "1344x768"}

# Template for one entry appended to a character's reference_videos[] list.
# Four separate inputs, joined into one detailed_description at generation
# time — each reusable independently of the others:
#   - style_prompt: rendering style (photorealistic vs. cartoon/illustrated,
#     color grading, film grain...) — defaults to CINEMATIC_REALISM_PRESET,
#     but editable per entry (e.g. deliberately go cartoonish for a
#     stylized character instead of always forcing photorealism).
#   - environment_prompt: background/lighting/setting.
#   - character_prompt: the character's static aspect/demeanor in this
#     capture (expression, stance, how they hold themselves) — no timing,
#     no shot structure, so it can be reused across different actions.
#   - action_prompt: the shot structure itself (framing, camera cuts/
#     timing, [Shot N] blocks, dialogue) — the thing that actually changes
#     most often between reference-video generations.
DEFAULT_REFERENCE_VIDEO = {
    "id": "",
    "name": "",
    "style_prompt": CINEMATIC_REALISM_PRESET,
    "environment_prompt": "",
    "character_prompt": "",
    "action_prompt": "",
    "seed": -1,
    "video_length": 174,
    "status": "none",
    "job_id": None,
    "output_path": None,
    "error": None,
    "upscale": dict(_UPSCALE_STATUS),
}


class TooManyReferences(ValueError):
    pass


class UnknownPromptTags(ValueError):
    pass


_TAG_TOKEN_RE = re.compile(r"\[\[([a-zA-Z0-9_-]+)\]\]")


def expand_prompt_tags(text: str, tags_by_key: dict[str, str]) -> str:
    """Expands `[[key]]` tokens into their stored prompt-tag body text — a
    lightweight reusable-snippet system so repeated boilerplate (e.g. the
    "Neutral Latin American Spanish dubbing accent, no regional accent, no
    voseo, use tú" wording that recurs across many clips' dialogue
    instructions) can be edited once instead of retyped verbatim everywhere.
    Called on the fully-composed prompt string right before a generation is
    submitted (see main.py), not per-section, so a tag works no matter which
    free-text field it was typed into. Raises UnknownPromptTags (→ HTTP 400)
    listing any token that doesn't match a real tag, rather than silently
    sending the literal "[[key]]" text to the model."""
    unknown = sorted({key for key in _TAG_TOKEN_RE.findall(text) if key not in tags_by_key})
    if unknown:
        raise UnknownPromptTags(f"Unknown prompt tag(s): {', '.join(unknown)}")
    return _TAG_TOKEN_RE.sub(lambda m: tags_by_key[m.group(1)], text)


def find_reference_video(character: dict[str, Any], reference_video_id: str) -> dict[str, Any] | None:
    for rv in character.get("reference_videos") or []:
        if rv["id"] == reference_video_id:
            return rv
    return None


def effective_path(ref: dict[str, Any]) -> str:
    """A reference's (or reference-video's) upscale output if it finished,
    otherwise its own path/output_path — upscaling never mutates the
    original file, it just becomes preferred once done."""
    upscale = ref.get("upscale") or {}
    if upscale.get("status") == "done" and upscale.get("output_path"):
        return upscale["output_path"]
    return ref.get("path") or ref.get("output_path") or ""


def effective_references(character: dict[str, Any]) -> list[dict[str, Any]]:
    """A character's references, except when active_reference_video_id
    points at a completed entry in reference_videos[] — then that single
    video substitutes for the character's raw references entirely (one
    video slot instead of N raw image/video/audio refs)."""
    active_id = character.get("active_reference_video_id")
    if active_id:
        rv = find_reference_video(character, active_id)
        if rv is not None and rv.get("status") == "done" and rv.get("output_path"):
            return [{"type": "video", "path": effective_path(rv)}]
    return character.get("references") or []


def without_video_references(character: dict[str, Any]) -> dict[str, Any]:
    """The character as one clip may see it when that clip leaves the video references out: its pictures and audio stay."""
    return {**character, "references": [r for r in character.get("references") or [] if r.get("type") != "video"], "active_reference_video_id": None}


def without_audio_references(character: dict[str, Any]) -> dict[str, Any]:
    """The character as one clip may see it when that clip leaves the voices out: its pictures and videos stay (a clip
    with a voice but no line to say makes H3 invent speech)."""
    return {**character, "references": [r for r in character.get("references") or [] if r.get("type") != "audio"]}


SHOT_REFERENCES_KIND = "shot_refs"  # a clip's own reference images, composed after every character


def shot_references_entry(clip: dict[str, Any]) -> dict[str, Any] | None:
    """A clip's own reference images (a prop, a layout, a lighting look...) as a roster entry placed after every
    character, so the characters' <Picture N> numbers stay the same with or without them. It gets no <Subject N>
    and no place in the people count; each image is cited with its note."""
    refs = [r for r in clip.get("shot_references") or [] if (r.get("path") or "").strip()]
    if not refs:
        return None
    return {"kind": SHOT_REFERENCES_KIND, "name": "this shot", "retention": "attribute_transfer",
            "references": [{"type": shot_reference_type(r), "path": r["path"].strip(),
                            "note": (r.get("note") or "").strip() or "a visual reference for this shot"} for r in refs]}


VIDEO_SUFFIXES = (".mp4", ".mov", ".webm", ".mkv", ".avi")


def shot_reference_type(ref: dict[str, Any]) -> str:
    """"video" for a clip used as a movement/camera reference (cited as <Video N>), otherwise "image"."""
    if ref.get("type") in ("image", "video"):
        return ref["type"]
    return "video" if (ref.get("path") or "").strip().lower().endswith(VIDEO_SUFFIXES) else "image"


def _is_subject(character: dict[str, Any]) -> bool:
    return character.get("kind") != SHOT_REFERENCES_KIND


def compose_references(characters: list[dict[str, Any]]) -> dict[str, Any]:
    """Flatten every character's references into the WanGP settings fields,
    numbering <Picture N>/<Video N>/<Audio N> within each type as we go (the
    same running-index scheme compose_subject_definitions uses)."""
    image_refs: list[str] = []
    video_refs: list[str] = []
    audio_refs: list[str] = []
    any_depth_transfer = False
    for character in characters:
        for ref in effective_references(character):
            path = effective_path(ref).strip()
            if not path:
                continue
            ref_type = ref.get("type")
            if ref_type == "image":
                image_refs.append(path)
            elif ref_type == "video":
                video_refs.append(path)
                if ref.get("depth_transfer"):
                    any_depth_transfer = True
            elif ref_type == "audio":
                audio_refs.append(path)

    if len(video_refs) > 2:
        raise TooManyReferences(f"H3 Ref2VA supports at most 2 video references total, got {len(video_refs)}")
    if len(audio_refs) > 2:
        raise TooManyReferences(f"H3 Ref2VA supports at most 2 audio references total, got {len(audio_refs)}")

    if not video_refs:
        video_prompt_type_extra = ""
    elif any_depth_transfer:
        # Experimental (2026-08-19): "DV" runs the video through WanGP's
        # DepthAnything preprocessing before feeding it in as a Control Video —
        # pure geometry/motion, no RGB/identity/appearance survives extraction.
        # Simplification: this is an all-or-nothing switch for the whole video
        # reference set, not per-reference — mixing one raw "V-" ref and one
        # depth ref across the 2 available slots isn't supported yet.
        video_prompt_type_extra = "DV"
    else:
        video_prompt_type_extra = "V-" if len(video_refs) == 1 else "V+-"
    audio_prompt_type_extra = "" if not audio_refs else ("A" if len(audio_refs) == 1 else "AB")

    return {
        "image_refs": image_refs,
        "video_guide": video_refs[0] if video_refs else None,
        "video_guide2": video_refs[1] if len(video_refs) > 1 else None,
        "audio_guide": audio_refs[0] if audio_refs else None,
        "audio_guide2": audio_refs[1] if len(audio_refs) > 1 else None,
        "video_prompt_type_extra": video_prompt_type_extra,
        "audio_prompt_type_extra": audio_prompt_type_extra,
    }


def _labeled_references(character: dict[str, Any], img_i: int, vid_i: int, aud_i: int):
    """Yield (label, note, ref) for each of a character's references, and
    return the updated running counters. A shared helper so
    compose_subject_definitions and compose_retention_analysis number
    <Picture N>/<Video N>/<Audio N> identically without sharing state —
    both call this with the same running counters in the same character
    order, so the numbers line up across both composed sections."""
    labeled = []
    for ref in effective_references(character):
        if not effective_path(ref).strip():
            continue
        ref_type = ref.get("type")
        note = (ref.get("note") or "").strip()
        if ref_type == "image":
            img_i += 1
            labeled.append((f"<Picture {img_i}>", note, ref))
        elif ref_type == "video":
            vid_i += 1
            labeled.append((f"<Video {vid_i}>", note, ref))
        elif ref_type == "audio":
            aud_i += 1
            labeled.append((f"<Audio {aud_i}>", note, ref))
    return labeled, img_i, vid_i, aud_i


def compose_model_tags(characters: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The full list of H3 model-level reference tags (<Subject N>/<Picture
    N>/<Video N>/<Audio N>) actually available for THIS video's current
    character roster, each with a human-readable description of what/who it
    points at — for a frontend "available tags" reference panel, since a
    human can't be expected to recompute this numbering by hand (it's
    global across the whole roster, not per-character — see the
    "never hardcode reference numbers" note in AGENTS.md). Reuses
    _labeled_references so the numbers are guaranteed to match exactly what
    compose_subject_definitions/compose_retention_analysis actually emit,
    rather than a second, potentially-drifting implementation."""
    tags: list[dict[str, str]] = []
    img_i = vid_i = aud_i = 0
    for index, character in enumerate(characters):
        name = character.get("name") or f"Character {index + 1}"
        tags.append({"tag": f"<Subject {index + 1}>", "description": f"{name} — character reference"})
        labeled, img_i, vid_i, aud_i = _labeled_references(character, img_i, vid_i, aud_i)
        for label, note, ref in labeled:
            kind = {"<Picture": "image", "<Video": "video", "<Audio": "audio"}[next(k for k in ("<Picture", "<Video", "<Audio") if label.startswith(k))]
            filename = Path(effective_path(ref)).name
            role = f" ({note})" if note else ""
            tags.append({"tag": label, "description": f"{name} — {kind} reference{role}: {filename}"})
    return tags


def compose_subject_definitions(characters: list[dict[str, Any]], picture_offset: int = 0) -> str:
    """Per MiniMax's own H3 prompt-writing guide, a reference that supplies
    only clothing/style (not identity) should not get a standalone callout —
    it's cited inline in the <Subject N> definition itself, e.g. "...whose
    identity comes from <Picture 1> and whose wardrobe comes from
    <Picture 2>." That's what a reference's `note` drives below.

    picture_offset: how many start/end anchor images WanGP puts BEFORE the
    reference images (models/minimax_h3 handler notes: "with a start image and
    one reference image, the start image is <Picture 1> and the reference image
    is <Picture 2>") -- reference pictures are numbered after them."""
    lines = []
    img_i, vid_i, aud_i = picture_offset, 0, 0
    subject_n = 0
    for character in characters:
        if not _is_subject(character):
            labeled, img_i, vid_i, aud_i = _labeled_references(character, img_i, vid_i, aud_i)
            lines += [f"{label} is a reference {'video' if label.startswith('<Video') else 'image'} for this shot only: {note}."
                      for label, note, _ in labeled]
            continue
        subject_n += 1
        name = character.get("name") or f"Character {subject_n}"
        # Trailing period stripped: the identity text is spliced mid-sentence
        # (", preserving <identity>, and whose ... comes from ..."), so a
        # description ending in "." used to produce "build.." / "build., and".
        identity = (character.get("identity_description") or "").strip().rstrip(".").rstrip()
        wardrobe = (character.get("wardrobe_notes") or "").strip()

        labeled, img_i, vid_i, aud_i = _labeled_references(character, img_i, vid_i, aud_i)
        identity_labels = [label for label, note, _ in labeled if not note]
        noted = [(label, note) for label, note, _ in labeled if note]
        labels_str = " and ".join(identity_labels) if identity_labels else "the reference material below"

        if character.get("kind") == "environment":
            sentence = f"<Subject {subject_n}> is the {name} environment in {labels_str}"
            sentence += f", featuring {identity}" if identity else ""
        else:
            sentence = f"<Subject {subject_n}> is {name}, whose identity comes from {labels_str}"
            sentence += f", preserving {identity}" if identity else ""
        for label, note in noted:
            sentence += f", and whose {note} comes from {label}"
        sentence += "."
        if wardrobe:
            sentence += f" {wardrobe}"
        lines.append(sentence)
    return "\n".join(lines)


def compose_retention_analysis(characters: list[dict[str, Any]], picture_offset: int = 0) -> str:
    """Uses MiniMax's own controlled vocabulary (confirmed from their H3
    prompt-writing guide): fully_preserved / partially_preserved /
    attribute_transfer / weak_reference. A noted reference (wardrobe/style
    only, not identity) is an attribute_transfer, folded into the subject's
    own line rather than given a separate weak_reference entry."""
    lines = []
    img_i, vid_i, aud_i = picture_offset, 0, 0
    subject_n = 0
    for character in characters:
        if not _is_subject(character):
            labeled, img_i, vid_i, aud_i = _labeled_references(character, img_i, vid_i, aud_i)
            lines += [f"{label} (shot reference): attribute_transfer - {note}." for label, note, _ in labeled]
            continue
        subject_n += 1
        retention = character.get("retention") or "fully_preserved"
        identity = (character.get("identity_description") or "").strip().rstrip(".").rstrip()
        detail = f" - {identity}" if identity else ""
        line = f"<Subject {subject_n}> (appears throughout): {retention}{detail}."

        labeled, img_i, vid_i, aud_i = _labeled_references(character, img_i, vid_i, aud_i)
        noted = [(label, note) for label, note, _ in labeled if note]
        if noted:
            transfers = "; ".join(f"attribute_transfer ({note}) from {label}" for label, note in noted)
            line += f" {transfers}."
        lines.append(line)
    return "\n".join(lines)


def compose_cardinality_directive(characters: list[dict[str, Any]]) -> str:
    """Auto-generated anti-duplication directive, built from whoever is
    actually in the video's character roster — not hand-retyped per clip.
    Real bug this exists to prevent (2026-08-18, Breaking-Bad-style scene,
    2 characters): cross-attention cloned Santamaria into two identical
    copies in frame despite a milder one-line "no duplicates" mention in
    the shot text; the fix that actually worked was this much more
    explicit, per-subject, repeated formula (matches the "Multi-Subject
    Cardinality" guidance elsewhere in this file, now made structural
    instead of something to remember to type by hand every time)."""
    names = [character.get("name") or f"Character {i + 1}" for i, character in enumerate(characters or [])
             if character.get("kind", "person") in ("person", "", None)]
    if not names:
        return ""
    if len(names) == 1:
        return (
            f"Strict single-instance cardinality: EXACTLY ONE {names[0]} exists in this scene, one person "
            f"total. There is NO duplicate {names[0]}, NO second {names[0]}, NO mirror image or double, NO "
            "cloning, NO twins, NO background extras, NO crowd. If in doubt, render fewer people, never more."
        )
    counts = " and ".join(f"EXACTLY ONE {name}" for name in names)
    no_dupes = " ".join(f"NO duplicate {name}, NO second {name}, NO mirror image or double of {name}," for name in names)
    return (
        f"Strict single-instance cardinality: {counts} exist in this scene, {len(names)} people total, no more. "
        f"{no_dupes} NO cloning of any subject, NO twins, NO background extras, NO crowd. If in doubt, render "
        "fewer people, never more."
    )


def _norm(path: str | None) -> str:
    return (path or "").strip().replace("\\", "/").lower()


def clip_frames(clip: dict[str, Any], bridge_end_frame_path: str | None = None) -> tuple[str | None, str | None]:
    """The clip's first and last frame files. The bridge frame (the next clip's first frame) wins over a chosen last frame."""
    start = (clip.get("start_frame_path") or "").strip() or None
    end = bridge_end_frame_path or ((clip.get("end_frame_path") or "").strip() or None)
    return start, end


def clip_roster(video: dict[str, Any], clip: dict[str, Any], bridge_end_frame_path: str | None = None) -> list[dict[str, Any]]:
    """The characters (and the shot-references entry) one clip is composed from. Each file is sent to H3 once, in one
    role, in priority order first/last frame > shot reference > character reference: a character's photo used as this
    clip's first frame, or added to it as a shot reference, is left out of that character's references for this clip
    only (other clips keep it)."""
    characters = active_characters_for_clip(video, clip)
    if clip.get("video_references_enabled") is False:
        characters = [without_video_references(c) for c in characters]
    if clip.get("audio_references_enabled") is False:
        characters = [without_audio_references(c) for c in characters]
    start, end = clip_frames(clip, bridge_end_frame_path)
    frames = {_norm(p) for p in (start, end) if p}
    shot = shot_references_entry(clip)
    if shot:
        shot = {**shot, "references": [r for r in shot["references"] if _norm(r.get("path")) not in frames]}
        if not shot["references"]:
            shot = None
    taken = frames | {_norm(r.get("path")) for r in (shot or {}).get("references") or []}
    if taken:
        characters = [{**c, "references": [r for r in c.get("references") or [] if _norm(effective_path(r)) not in taken]}
                      if not c.get("active_reference_video_id") else c for c in characters]
    return [*characters, *([shot] if shot else [])]


def clip_reference_list(video: dict[str, Any], clip: dict[str, Any]) -> dict[str, Any]:
    """Every reference one clip sends to H3, in the order and with the tags generation gives them, for the clip editor's
    References panel: the first frame (and the bridge's last frame) as <Picture 1..k>, then each character's and place's
    references (renumbered after the anchors, as build_prompt_string does), then the clip's own shot references, then
    the control video. "Frame from a clip" and the bridge frame are taken at generation time, so they have no file yet.
    Uses _labeled_references, the same numbering compose_subject_definitions emits."""
    roster = clip_roster(video, clip)
    shot_ids = {(r.get("path") or "").strip(): r.get("id") for r in clip.get("shot_references") or []}
    items: list[dict[str, Any]] = []

    def add(tag, ref_type, path, owner, owner_kind, role, character_id=None, ref_id=None, subject=None):
        items.append({"tag": tag, "type": ref_type, "path": path, "owner": owner, "owner_kind": owner_kind, "role": role,
                      "character_id": character_id, "ref_id": ref_id, "subject": subject})

    img_i = vid_i = aud_i = 0
    start = (clip.get("start_frame_path") or "").strip()
    if start:
        img_i += 1
        add(f"<Picture {img_i}>", "image", start, "first frame", "first_frame", "the shot opens exactly on this image")
    if clip.get("bridge_to_next"):
        img_i += 1
        add(f"<Picture {img_i}>", "image", None, "next clip's first frame", "bridge", "the shot ends on it (taken at generation)")
    elif (clip.get("end_frame_path") or "").strip():
        img_i += 1
        add(f"<Picture {img_i}>", "image", clip["end_frame_path"].strip(), "last frame", "last_frame", "the shot ends exactly on this image")
    subject_i = 0
    for character in roster:
        is_shot = character.get("kind") == SHOT_REFERENCES_KIND
        is_place = character.get("kind") == "environment"
        if not is_shot:
            subject_i += 1
        labeled, img_i, vid_i, aud_i = _labeled_references(character, img_i, vid_i, aud_i)
        for label, note, ref in labeled:
            path = effective_path(ref)
            kind = {"<P": "image", "<V": "video", "<A": "audio"}[label[:2]]
            default_role = "a visual reference for this shot" if is_shot else (
                "the place" if is_place else {"image": "identity", "video": "video reference", "audio": "voice"}[kind])
            add(label, kind, path, character.get("name") or ("this shot" if is_shot else "(unnamed)"),
                "shot" if is_shot else ("place" if is_place else "person"), note or default_role,
                character_id=None if is_shot else character.get("id"),
                ref_id=shot_ids.get(path.strip()) if is_shot else ref.get("id"),
                subject=None if is_shot else f"<Subject {subject_i}>")
    frame_ref = clip.get("frame_reference") or (
        {"clip_id": None, "at": "end"} if clip.get("previous_end_reference") else None)
    if frame_ref:
        img_i += 1
        add(f"<Picture {img_i}>", "image", None, "frame from a clip", "frame_reference",
            (frame_ref.get("note") or "").strip() or "the same place (taken from that clip at generation)")
    control = (clip.get("control_video_path") or "").strip()
    if control and clip.get("control_video_enabled", True):
        vid_i += 1
        add(f"<Video {vid_i}>", "video", control, "control video", "control", "depth guide: camera, layout and motion")

    counts = {t: sum(1 for i in items if i["type"] == t) for t in ("image", "video", "audio")}
    warnings = []
    if counts["video"] > 2:
        warnings.append(f"{counts['video']} videos: H3 takes at most 2")
    if counts["audio"] > 2:
        warnings.append(f"{counts['audio']} audio files: H3 takes at most 2")
    if counts["audio"] > counts["image"] + counts["video"]:
        warnings.append("more audio than image/video references: H3 needs at least as many visual references as audio ones")
    if control and counts["video"] > 1:
        warnings.append("a control video can't be combined with video references")
    return {"items": items, "counts": counts, "limits": {"video": 2, "audio": 2}, "warnings": warnings}


def active_characters_for_clip(video: dict[str, Any], clip: dict[str, Any]) -> list[dict[str, Any]]:
    """The character roster to actually compose this clip's prompt from.

    `clip["active_character_ids"]` lets a clip use only a subset of the
    video's full character list -- None/absent means "all of them" (the
    original, still-default behavior). Without this, a video with a
    character who only appears in some clips would have
    compose_retention_analysis auto-claim they "appear throughout" on every
    other clip too, which isn't just misleading text -- it's a real
    hallucination risk (the model gets told to render someone who was never
    meant to be in that shot). Filtering here, before the composition
    functions ever see the roster, means <Subject N>/<Picture N>/etc. get
    renumbered against just this clip's own subset too, not the full video's
    ids, since compose_subject_definitions/compose_retention_analysis/
    compose_references all number positionally from whatever list they're
    given."""
    characters = video.get("characters") or []
    active_ids = clip.get("active_character_ids")
    if active_ids is None:
        return characters
    active_id_set = set(active_ids)
    return [c for c in characters if c.get("id") in active_id_set]


_PICTURE_TAG_RE = re.compile(r"<Picture (\d+)>")


def _shift_picture_tags(text: str, offset: int) -> str:
    """User-written <Picture N> tags follow the video's model_tags numbering
    (references only); with anchor images in front they must move up too."""
    if not offset or not text:
        return text
    return _PICTURE_TAG_RE.sub(lambda m: f"<Picture {int(m.group(1)) + offset}>", text)


CONTROL_VIDEO_DEFINITION = (
    "<Video 1> is a grey, untextured 3D previs of [Shot 1] used as a depth guide: it defines only the camera viewpoint, "
    "the camera movement and the placement and motion of the room's furniture and people; it provides no materials, colors or lighting."
)
CONTROL_VIDEO_RETENTION = (
    "<Video 1> (camera movement and blocking structure): weak_reference - only the camera path, viewpoint, layout and motion are "
    "followed; its grey untextured appearance is not used."
)


def build_prompt_string(base_prompt: dict[str, str], characters: list[dict[str, Any]], shot_prompt: str,
                        anchors: list[str] | tuple[str, ...] = (), control_video: bool = False) -> str:
    """anchors: timeline anchor images in WanGP's order ("first" for
    image_start, "last" for image_end). They take <Picture 1..k>; the official
    Ref2VA guide gives a first/last frame its own standalone line."""
    offset = len(anchors)
    sections = {k: _shift_picture_tags(v, offset) for k, v in {**DEFAULT_BASE_PROMPT, **(base_prompt or {})}.items()}
    anchor_lines = [
        f"<Picture {i}> is the {kind} frame of [Shot 1]: the shot {'opens exactly on' if kind == 'first' else 'ends exactly on'} this image, "
        "with the same composition, layout, furniture and lighting."
        for i, kind in enumerate(anchors, start=1)
    ]
    sections["subject_definitions"] = "\n".join(anchor_lines + [compose_subject_definitions(characters or [], offset)]
                                                  + ([CONTROL_VIDEO_DEFINITION] if control_video else []))
    sections["retention_analysis"] = "\n".join([compose_retention_analysis(characters or [], offset)]
                                                 + ([CONTROL_VIDEO_RETENTION] if control_video else []))
    shot_prompt = _shift_picture_tags(shot_prompt, offset)
    cardinality = compose_cardinality_directive(characters or [])
    sections["detailed_description"] = "\n".join(p for p in (CINEMATIC_REALISM_PRESET, cardinality, shot_prompt or "") if p)
    return "\n".join(f"{key}:\n{sections.get(key, '')}" for key in SECTION_ORDER)


def _finalize_settings(
    template: dict[str, Any],
    characters: list[dict[str, Any]],
    prompt: str,
    seed: int,
    video_length: int,
    output_filename: str,
) -> dict[str, Any]:
    refs = compose_references(characters)

    video_prompt_type = template.get("video_prompt_type", "") or ""
    if refs["image_refs"] and "I" not in video_prompt_type:
        video_prompt_type += "I"
    video_prompt_type += refs["video_prompt_type_extra"]
    audio_prompt_type = (template.get("audio_prompt_type", "") or "") + refs["audio_prompt_type_extra"]

    settings = {
        **template,
        "prompt": prompt,
        "seed": int(seed),
        "video_length": video_length,
        "sliding_window_size": video_length,
        "batch_size": 1,
        "repeat_generation": 1,
        "multi_prompts_gen_type": "FG",
        "output_filename": output_filename,
        "image_refs": refs["image_refs"],
        "video_prompt_type": video_prompt_type,
        "audio_prompt_type": audio_prompt_type,
    }
    for key in ("video_guide", "video_guide2", "audio_guide", "audio_guide2"):
        if refs[key]:
            settings[key] = refs[key]
    # WanGP's background removal strips EVERY reference image to its foreground
    # (wgp.py resize_and_remove_background; only a "K" first image is spared),
    # which reduced environment/set references to cut-out furniture -- the room
    # was then re-invented per shot. Keep backgrounds when an environment is in.
    # Shot reference images (layouts, lighting, props in context) need their backgrounds for the same reason.
    if any(c.get("kind") in ("environment", SHOT_REFERENCES_KIND) for c in characters):
        settings["remove_background_images_ref"] = 0
    return settings


H3_PHASE_2_NOISE_LEVEL_START = 0.9035  # models/minimax_h3/constants.py's default for the second phase

# Per-clip model choice, applied over the video's template (the fast 8-step checkpoint for quick tests of one clip).
MODEL_PRESETS = {
    "pdd8": {k: DEFAULT_TEMPLATE_SETTINGS[k] for k in ("model_type", "model_filename", "num_inference_steps", "guidance_phases")},
    # Veda sparse attention (WanGP v18) comparison: the standard pruned model, its Veda variant, and an experimental
    # PDD + Veda finetune (wan2gp finetunes/minimax_h3_ref2va_pruned_pdd_veda.json, local, not an official variant).
    "pruned20": {"model_type": "minimax_h3_ref2va_pruned", "model_filename": DEFAULT_TEMPLATE_SETTINGS["model_filename"],
                 "num_inference_steps": 20, "guidance_phases": 1},
    "veda20": {"model_type": "minimax_h3_ref2va_pruned_veda", "model_filename": DEFAULT_TEMPLATE_SETTINGS["model_filename"],
               "num_inference_steps": 20, "guidance_phases": 1, "override_attention": "veda"},
    "pdd8veda": {"model_type": "minimax_h3_ref2va_pruned_pdd_veda", "model_filename": DEFAULT_TEMPLATE_SETTINGS["model_filename"],
                 "num_inference_steps": 8, "guidance_phases": 1, "override_attention": "veda"},
    # HyperFlow H3 Flash 14B runs in ComfyUI, not WanGP (see COMFY_MODEL_PRESETS): the WanGP keys here are only what the settings
    # builder needs to compose the prompt and references, they are never sent to WanGP.
    "hyperflow": {k: DEFAULT_TEMPLATE_SETTINGS[k] for k in ("model_type", "model_filename", "num_inference_steps", "guidance_phases")},
    "pika": {k: DEFAULT_TEMPLATE_SETTINGS[k] for k in ("model_type", "model_filename", "num_inference_steps", "guidance_phases")},
}

# Model presets that render through ComfyUI instead of WanGP (generate_clip branches on this).
COMFY_MODEL_PRESETS = {"hyperflow": "hyperflow", "pika": "pika"}


class UnsupportedForEngine(ValueError):
    pass


def plain_clip_prompt(video: dict[str, Any], clip: dict[str, Any], shot_text: str) -> str:
    """The prompt of a clip that opens on an image (HyperFlow's image-to-video node has no <Subject>/<Picture> labels): the
    shot as prose with each <Subject N> replaced by that character's name, behind the photorealism baseline, then the video's
    sound and music."""
    people = [c for c in clip_roster(video, clip) if c.get("kind") != SHOT_REFERENCES_KIND]
    text = shot_text
    for i, c in enumerate(people, start=1):
        text = text.replace(f"<Subject {i}>", (c.get("name") or "").strip() or f"person {i}")
    base = video.get("base_prompt") or {}
    parts = [CINEMATIC_REALISM_PRESET, text.strip()]
    if (base.get("overall_soundscape") or "").strip():
        parts.append("Sound: " + base["overall_soundscape"].strip())
    if (base.get("non_diegetic_music") or "").strip():
        parts.append("Music: " + base["non_diegetic_music"].strip())
    return " ".join(parts)


def build_hyperflow_params(video: dict[str, Any], clip: dict[str, Any], settings: dict[str, Any], shot_text: str | None = None,
                           provider: str = "hyperflow") -> dict[str, Any]:
    """What comfy.build_hyperflow_graph needs for a clip, from the settings build_generation_settings composed (so the
    prompt and the <Picture N> / <Audio N> order are exactly the app's own). First version: prompt, image references and
    voices only; what needs WanGP's own machinery is refused with a clear message instead of being silently dropped."""
    unsupported = [label for label, present in (
        ("continuing a clip", clip.get("continue_from_previous")),
        ("a bridge to the next clip", clip.get("bridge_to_next")),
        ("video references / a control video", settings.get("video_guide") or settings.get("video_guide2")),
    ) if present]
    if unsupported:
        raise UnsupportedForEngine("HyperFlow (ComfyUI) does not support " + ", ".join(unsupported) + " yet: pick a WanGP model for this clip")
    width, height = (int(v) for v in str(settings["resolution"]).lower().split("x"))
    first = (clip.get("start_frame_path") or "").strip()
    if provider == "pika" and (first or (clip.get("end_frame_path") or "").strip()):
        raise UnsupportedForEngine("Pika (ComfyUI) does not support a first or last frame yet: pick HyperFlow or a WanGP model for this clip")
    last = (clip.get("end_frame_path") or "").strip()
    if last and not first:
        raise UnsupportedForEngine("HyperFlow (ComfyUI) needs a first frame when the clip has a last frame")
    if first:
        # Opens (and maybe ends) on an image: the FL2VA checkpoint, which takes the frames and the prose prompt only
        # (no reference images or voices: the frames carry the identity).
        return {
            "provider": "hyperflow",
            "frames": ["first", "last"] if last else ["first"],
            "prompt": plain_clip_prompt(video, clip, shot_text if shot_text is not None else (clip.get("shot_prompt") or "")),
            "seed": int(settings["seed"]) if int(settings["seed"]) >= 0 else random.randint(0, 2**31 - 1),
            "width": width,
            "height": height,
            "length": int(settings["video_length"]),
            "source_paths": [first] + ([last] if last else []),
            "audio_paths": [],
            "output_prefix": f"h3studio/{video['id']}_clip_{clip['id']}_hyperflow",
        }
    return {
        "provider": provider,
        "prompt": settings["prompt"],
        "seed": int(settings["seed"]) if int(settings["seed"]) >= 0 else random.randint(0, 2**31 - 1),
        "width": width,
        "height": height,
        "length": int(settings["video_length"]),
        "source_paths": list(settings.get("image_refs") or []),
        "audio_paths": [p for p in (settings.get("audio_guide"), settings.get("audio_guide2")) if p],
        "output_prefix": f"h3studio/{video['id']}_clip_{clip['id']}_hyperflow",
    }


def _add_clip_loras(settings: dict[str, Any], clip: dict[str, Any]) -> None:
    """The clip's own LoRAs (clip.loras = [{name, multiplier}]) after any the template already activates; WanGP takes
    them as a file-name list plus one space-separated multiplier per LoRA, in the same order."""
    extra = [lora for lora in clip.get("loras") or [] if (lora.get("name") or "").strip()]
    if not extra:
        return
    names = list(settings.get("activated_loras") or [])
    multipliers = (settings.get("loras_multipliers") or "").split()
    multipliers += ["1"] * (len(names) - len(multipliers))
    for lora in extra:
        if lora["name"] in names:
            continue
        names.append(lora["name"].strip())
        multipliers.append(f"{float(lora.get('multiplier', 1.0)):g}")
    settings["activated_loras"] = names
    settings["loras_multipliers"] = " ".join(multipliers)


def build_generation_settings(
    video: dict[str, Any],
    clip: dict[str, Any],
    previous_clip: dict[str, Any] | None = None,
    bridge_end_frame_path: str | None = None,
) -> dict[str, Any]:
    """previous_clip: the preceding clip (by order), passed in only when
    clip['continue_from_previous'] is set AND that preceding clip has a
    completed output — see main.py's generate_clip. When present, this
    isn't independent-clips-then-concat; it's real video continuation
    (H3's image_prompt_type "V" / video_source, confirmed from
    models/minimax_h3/minimax_h3_handler.py's image_prompt_types_allowed
    including "V" and wgp.py's own "Continue Video" UI option) — the model
    is given the tail of the previous clip's actual rendered output as
    context and generates new frames that literally continue from it,
    rather than starting fresh from just a shared character/scene
    description like every other clip in this app does.

    bridge_end_frame_path: when set (clip['bridge_to_next'] — see main.py),
    a still frame extracted from the NEXT clip's own first frame, passed as
    H3's image_end / "E" (end-frame conditioning, confirmed from wgp.py:
    `image_end` field, `end_frames_always_enabled` is True for H3 so "E"
    combines freely with "V"). This is what lets you edit/regenerate a
    middle clip and have it land back on the *existing*, untouched next
    clip's opening frame — instead of the next clip becoming a stale,
    visually-discontinuous dead end that also needs regenerating."""
    template = {**DEFAULT_TEMPLATE_SETTINGS, **(video.get("template_settings") or {})}
    template.update(MODEL_PRESETS.get(clip.get("model_preset") or "", {}))
    if clip.get("resolution_override"):
        template["resolution"] = clip["resolution_override"]
    if clip.get("two_phase") and not clip.get("model_preset"):
        # H3's latent upscaler: a draft at half the size, its latent upscaled 2x, then refined at the full size
        # (the PDD checkpoint locks guidance_phases to 1, so the preset wins).
        template.update({"guidance_phases": 2, "switch_threshold": H3_PHASE_2_NOISE_LEVEL_START})
    characters = clip_roster(video, clip, bridge_end_frame_path)
    # Storyboard first frame (image_start / "S"): the clip opens exactly on
    # this image -- a Qwen still made as an edit of the set image, so every
    # cut starts in the same room. WanGP orders anchors start, then end.
    start_frame_path, end_frame_path = clip_frames(clip, bridge_end_frame_path)
    anchors = [kind for kind, path in (("first", start_frame_path), ("last", end_frame_path)) if path]
    # Per-clip depth control video (e.g. a Blender grey-box previs of THIS shot): H3's
    # "Transfer Depth Map From Control Video" (DV) -- WanGP runs its depth estimator on
    # it and locks layout + camera move frame by frame. The control video also sets the
    # output size, and its length should match video_length.
    # control_video_enabled (default on) lets a clip keep its control video attached but generate without it.
    control_video_path = (clip.get("control_video_path") or "").strip() or None
    if not clip.get("control_video_enabled", True):
        control_video_path = None
    prompt = build_prompt_string(video.get("base_prompt") or {}, characters, clip.get("shot_prompt") or "", anchors,
                                 control_video=bool(control_video_path))
    video_length = int(clip.get("video_length") or DEFAULT_VIDEO_LENGTH)
    output_filename = f"{video['id']}_{clip['order']:03d}_{clip['id']}"
    settings = _finalize_settings(template, characters, prompt, clip.get("seed", -1), video_length, output_filename)
    _add_clip_loras(settings, clip)

    if control_video_path:
        if settings.get("video_guide"):
            raise TooManyReferences("A per-clip control video can't be combined with character video references yet "
                                    "(H3 takes one video guide in depth mode) -- remove the video reference or the control video.")
        settings["video_guide"] = control_video_path
        vpt = (settings.get("video_prompt_type") or "").replace("DV", "")
        settings["video_prompt_type"] = vpt + "DV"

    if start_frame_path:
        image_prompt_type = settings.get("image_prompt_type", "") or ""
        if "S" not in image_prompt_type:
            image_prompt_type += "S"
        settings["image_prompt_type"] = image_prompt_type
        settings["image_start"] = [start_frame_path]

    if clip.get("continue_from_previous") and previous_clip and previous_clip.get("output_path"):
        image_prompt_type = settings.get("image_prompt_type", "") or ""
        if "V" not in image_prompt_type:
            image_prompt_type += "V"
        settings["image_prompt_type"] = image_prompt_type
        settings["video_source"] = previous_clip["output_path"]
        keep_frames = clip.get("continuation_keep_frames")
        if keep_frames:
            settings["keep_frames_video_source"] = str(int(keep_frames))

    if end_frame_path:
        image_prompt_type = settings.get("image_prompt_type", "") or ""
        if "E" not in image_prompt_type:
            image_prompt_type += "E"
        settings["image_prompt_type"] = image_prompt_type
        settings["image_end"] = [end_frame_path]

    return settings


def build_upscale_settings(media_path: str, output_filename: str, scale: float = 1.5) -> dict[str, Any]:
    """Settings for a standalone FlashVSR spatial-upscale postprocessing pass
    over an already-generated video OR a single still image — wgp.py's
    edit_postprocessing mode auto-detects which from the file extension
    (has_image_file_extension/has_video_file_extension), same settings shape
    either way. Used both for upscaling a reference video before pulling
    frames from it, and for upscaling one already-picked frame directly."""
    from shared.api import build_media_postprocessing_settings

    return build_media_postprocessing_settings(
        media_path,
        spatial_upsampling=f"flashvsr{scale:g}",
        output_filename=output_filename,
    )


def build_reference_video_settings(video: dict[str, Any], character: dict[str, Any], reference_video: dict[str, Any]) -> dict[str, Any]:
    """Settings for one entry in a character's reference-video 'studio': a
    single-subject generation from just that character's raw refs (a
    turnaround, a specific pose/emotion, ...), meant to be scrubbed for
    frame captures and/or reused later as one video reference."""
    template = {**DEFAULT_TEMPLATE_SETTINGS, **(video.get("template_settings") or {})}
    # Always generate from the character's own RAW references, never from
    # any reference_videos entry (that would be self-referential).
    solo = [{**character, "active_reference_video_id": None}]
    style = (reference_video.get("style_prompt") or CINEMATIC_REALISM_PRESET).strip()
    environment = (reference_video.get("environment_prompt") or "").strip()
    character_aspect = (reference_video.get("character_prompt") or "").strip()
    action = (reference_video.get("action_prompt") or "").strip()
    detailed_description = "\n".join(p for p in (style, environment, character_aspect, action) if p)
    sections = {
        "subject_definitions": compose_subject_definitions(solo),
        "summary": "[reference generation] A clean, isolated reference capture of the subject for reuse as a future generation reference.",
        "retention_analysis": compose_retention_analysis(solo),
        "detailed_description": detailed_description,
        "overall_soundscape": "Quiet, neutral studio ambience.",
        "non_diegetic_music": "None.",
    }
    prompt = "\n".join(f"{key}:\n{sections.get(key, '')}" for key in SECTION_ORDER)
    video_length = int(reference_video.get("video_length") or DEFAULT_VIDEO_LENGTH)
    output_filename = f"{video['id']}_char_{character['id']}_ref_{reference_video['id']}"
    return _finalize_settings(template, solo, prompt, reference_video.get("seed", -1), video_length, output_filename)


def _character_image_prompt(character: dict[str, Any], image: dict[str, Any]) -> str:
    trigger = ((character.get("image_gen") or {}).get("trigger") or "").strip()
    text = (image.get("prompt") or "").strip()
    return f"{trigger}, {text}" if trigger and text else (trigger or text)


def build_character_image_comfy_params(video: dict[str, Any], character: dict[str, Any], image: dict[str, Any]) -> dict[str, Any]:
    """Provider-neutral parameters for comfy.build_graph (also stored as the
    image's last_generation_settings). In edit mode the output size follows
    the first source image, so width/height only apply to text-to-image."""
    image_gen = character.get("image_gen") or {}
    width, height = (int(v) for v in CHARACTER_IMAGE_ASPECTS.get(image.get("aspect") or "square", CHARACTER_IMAGE_ASPECTS["square"]).split("x"))
    return {
        "provider": "comfyui",
        "prompt": _character_image_prompt(character, image),
        "seed": int(image.get("seed", 0)),
        "width": width,
        "height": height,
        "source_paths": [p for p in (image.get("source_paths") or []) if p][:10],
        "lora": (image_gen.get("lora") or "").strip(),
        "lora_multiplier": float(image_gen.get("lora_multiplier", 1.0)),
        "output_prefix": f"h3studio/{video['id']}_char_{character['id']}_img_{image['id']}",
        "aspect": image.get("aspect") or "square",
    }


def build_character_image_h3still_params(video: dict[str, Any], character: dict[str, Any], image: dict[str, Any]) -> dict[str, Any]:
    """An H3 still from the image generator: the prompt as typed (no Qwen trigger word), the chosen source images as
    <Picture 1>, <Picture 2>... (H3 reference images, not edit sources: the output always has the Aspect's size)."""
    width, height = (int(v) for v in H3_STILL_ASPECTS.get(image.get("aspect") or "square", H3_STILL_ASPECTS["square"]).split("x"))
    return {
        "provider": "h3still",
        "prompt": (image.get("prompt") or "").strip(),
        "seed": int(image.get("seed", 0)),
        "width": width,
        "height": height,
        "source_paths": [p for p in (image.get("source_paths") or []) if p][:10],
        "output_prefix": f"h3studio/{video['id']}_char_{character['id']}_img_{image['id']}",
        "aspect": image.get("aspect") or "square",
    }


def build_character_image_ideogram_settings(video: dict[str, Any], character: dict[str, Any], image: dict[str, Any]) -> dict[str, Any]:
    """Ideogram 4.6 Dev still. With source images the FIRST is edited (it sets the output size, the prompt is an edit
    instruction) and the rest are extra references; with none it is plain text to image at the aspect's size. No trigger
    word or LoRA (the character's Qwen ones do not apply). 12 steps, no guidance."""
    sources = [p for p in (image.get("source_paths") or []) if p][:10]
    return {
        "model_type": IDEOGRAM_MODEL_TYPE,
        "model_filename": IDEOGRAM_MODEL_FILENAME,
        "image_mode": 1,
        "prompt": (image.get("prompt") or "").strip(),
        "negative_prompt": " ",
        "seed": int(image.get("seed", -1)),
        "resolution": IDEOGRAM_ASPECTS.get(image.get("aspect") or "square", IDEOGRAM_ASPECTS["square"]),
        "num_inference_steps": 12,
        "guidance_scale": 0,
        "batch_size": 1,
        "repeat_generation": 1,
        "video_prompt_type": "KI" if sources else "",
        "image_refs": sources,
        "remove_background_images_ref": 1 if sources else 0,  # cut the people out of the references (never the main image): a reference's own scenery was pasted over the frame
        "custom_settings": {"ideogram_mu": 1.25, "ideogram_std": 2.25, "ideogram_alpha": 0.25, "ideogram_snapback": "1"},
        "activated_loras": [],
        "loras_multipliers": "",
        "output_filename": f"{video['id']}_char_{character['id']}_img_{image['id']}",
    }


def build_clip_still_params(video: dict[str, Any], clip: dict[str, Any], still: dict[str, Any], width: int, height: int) -> dict[str, Any]:
    """An H3 still of a clip: the clip's own composed prompt and image references, rendered as one frame (a first frame
    to open the clip on, or a cheap look at what the prompt gives). The clip's first frame, continuation, bridge and
    control video are left out: a still has no timeline. Video and audio references are dropped too (images only)."""
    still_clip = {**clip, "start_frame_path": None, "continue_from_previous": False, "bridge_to_next": False,
                  "control_video_enabled": False}
    settings = build_generation_settings(video, still_clip)
    return {
        "provider": "h3still",
        "prompt": settings["prompt"],
        "seed": int(still["seed"]),
        "width": width,
        "height": height,
        "source_paths": list(settings.get("image_refs") or []),
        "output_prefix": f"h3studio/{video['id']}_clip_{clip['id']}_still_{still['id']}",
        "clip_resolution": settings.get("resolution"),
    }


def build_character_image_settings(video: dict[str, Any], character: dict[str, Any], image: dict[str, Any]) -> dict[str, Any]:
    """Settings for one still from a character's image generator: Qwen-Image
    2.1 text-to-image, or an edit when the entry has source_paths (Qwen 2.1
    takes up to 10 ordered reference images, activated by "I" in
    video_prompt_type — models/qwen21/qwen21_handler.py's image_ref_choices).
    The character's trigger word is prepended so prompts can stay short."""
    image_gen = character.get("image_gen") or {}
    prompt = _character_image_prompt(character, image)
    lora = (image_gen.get("lora") or "").strip()
    sources = [p for p in (image.get("source_paths") or []) if p][:10]
    return {
        "model_type": CHARACTER_IMAGE_MODEL_TYPE,
        "model_filename": CHARACTER_IMAGE_MODEL_FILENAME,
        "image_mode": 1,
        "prompt": prompt,
        "negative_prompt": " ",
        "seed": int(image.get("seed", -1)),
        "resolution": CHARACTER_IMAGE_ASPECTS.get(image.get("aspect") or "square", CHARACTER_IMAGE_ASPECTS["square"]),
        "num_inference_steps": 40,
        "guidance_scale": 4.0,
        "batch_size": 1,
        "repeat_generation": 1,
        "video_prompt_type": "I" if sources else "",
        "image_refs": sources,
        "remove_background_images_ref": 0,
        "activated_loras": [lora] if lora else [],
        "loras_multipliers": f"{float(image_gen.get('lora_multiplier', 1.0)):g}" if lora else "",
        "output_filename": f"{video['id']}_char_{character['id']}_img_{image['id']}",
    }
