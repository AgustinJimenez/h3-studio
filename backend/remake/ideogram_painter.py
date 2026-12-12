"""Ideogram 4.6 Dev as the Remake frame painter (alternative to the Qwen edit in edit.py).

It runs inside one JobStore callable slot, so it never fights another generation for the GPU: the WanGP session is idle
from the JobStore's point of view while a callable runs, which lets us submit the WanGP task ourselves and wait for it."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

from .. import prompt


def make_runner(params: dict[str, Any], session: Any) -> Callable[[Path], Path]:
    """params: {prompt, seed, source_paths (the frame to edit first, then references), output_prefix}."""
    def run(dest: Path) -> Path:
        sources = [str(p) for p in params.get("source_paths") or [] if p]
        image = {"id": "x", "prompt": params["prompt"], "seed": int(params.get("seed", -1)), "source_paths": sources, "aspect": "square"}
        settings = prompt.build_character_image_ideogram_settings({"id": "remake"}, {"id": params.get("output_prefix", "frame").replace("/", "_")}, image)
        job = session.submit_task(settings)
        for _ in job.events.iter(timeout=0.2):
            pass
        result = job.result(timeout=0)
        if not (result.success and result.generated_files):
            raise RuntimeError("; ".join(e.message for e in result.errors) or "Ideogram generation failed")
        src = Path(result.generated_files[0])
        out = Path(dest).with_suffix(src.suffix)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(out))
        return out
    return run
