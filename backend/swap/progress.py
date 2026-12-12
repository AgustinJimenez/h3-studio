"""Live progress of swap passes, fed by ComfyUI's websocket and shown in the floating queue list.

In memory only: a restart forgets it, and a finished pass clears its entry."""

from __future__ import annotations

import re
import threading
from typing import Any

_LOCK = threading.Lock()
_STATE: dict[str, dict[str, Any]] = {}

_STAGES = {
    "1": "Loading model", "2": "Loading text encoder", "3": "Loading LoRA", "3b": "Loading turbo LoRA", "4": "Loading VAE",
    "5": "Loading VAE", "9": "Reading video", "10": "Reading video", "img0": "Reading reference", "12": "Encoding prompt",
    "13": "Preparing", "14": "Preparing", "15": "Preparing", "16": "Preparing", "17": "Sampling", "18": "Decoding video",
    "20": "Building video", "21": "Saving",
    # masked method (H3 Relay graph, swap/masked.py); per-person SAM nodes carry a _pN suffix
    "model": "Loading model", "text": "Loading text encoder", "text_memory": "Loading text encoder", "turbo": "Loading turbo LoRA",
    "adapter": "Loading LoRA", "video_vae": "Loading VAE", "audio_vae": "Loading VAE", "source": "Reading video",
    "prepare": "Preparing video", "sam": "Loading SAM", "subject": "Finding people", "detect": "Finding people",
    "select": "Finding people", "track": "Tracking people", "mask": "Tracking people", "recover": "Tracking people",
    "expand_mask": "Building masks", "reference_conditioning": "Encoding prompt", "sample": "Sampling (the first step also loads the model)",
    "decode": "Decoding video", "append": "Joining windows", "finish": "Joining windows", "video": "Building video", "save": "Saving",
}


_RELAY_LOOP = {"plan": "Planning windows", "start": "Preparing window", "window": "Preparing window", "history": "Preparing window",
               "encode_source": "Encoding the source", "edit_mask": "Preparing window", "guide": "Preparing window",
               "sampling_memory": "Preparing window", "noise": "Preparing window", "guider": "Preparing window",
               "schedule": "Preparing window", "sampler": "Preparing window", "separate": "Decoding video", "end": "Joining windows"}


def _stage(node: Any, default: str) -> str:
    """Stage label for a node id. ComfyUI renames nodes it expands inside Relay's window loop (the original id is one
    part of the new one), so every part of the id is tried, last first."""
    name = str(node)
    if name.startswith("mask_union"):
        return "Building masks"
    parts = [x for x in re.split(r"[^A-Za-z0-9_]+", name) if x and not x.isdigit()]  # numbers are the LoRA graph's own ids
    for part in [name] + list(reversed(parts)):
        for key in (part, part.rsplit("_p", 1)[0]):
            if key in _STAGES:
                return _STAGES[key]
            if key in _RELAY_LOOP:
                return _RELAY_LOOP[key]
    return default


def from_message(msg: dict[str, Any], prompt_id: str) -> dict[str, Any] | None:
    """A ComfyUI websocket message -> {stage, value, max, fraction}, or None when it is not ours or not progress."""
    data = msg.get("data") or {}
    if data.get("prompt_id") != prompt_id:
        return None
    node = data.get("node")
    if msg.get("type") == "progress" and data.get("max"):
        value, mx = int(data.get("value", 0)), int(data["max"])
        stage = _stage(node, "Sampling")
        return {"stage": "Sampling" if stage.startswith("Sampling") else stage, "value": value, "max": mx, "fraction": value / mx}
    if msg.get("type") == "executing" and node is not None:
        return {"stage": _stage(node, "Working"), "value": None, "max": None, "fraction": None}
    return None


def set(pass_id: str, info: dict[str, Any]) -> None:  # noqa: A001 - mirrors get/clear
    with _LOCK:
        _STATE[pass_id] = info


def get(pass_id: str) -> dict[str, Any] | None:
    with _LOCK:
        return _STATE.get(pass_id)


def clear(pass_id: str) -> None:
    with _LOCK:
        _STATE.pop(pass_id, None)
