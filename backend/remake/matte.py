"""Soft alpha for one person: MatAnyone (WanGP's copy, v2 weights) refines a hard person mask into a matte with fine edges (hair, sleeves).

It runs in its own process so the GPU memory is released when it ends, the same way segment.py runs SAM 2.1. A single image is matted by
repeating it as warm-up frames, which is how MatAnyone itself refines its first frame."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

REPO = Path(__file__).resolve().parents[2]
WARMUP = 10
VERSION_FILES = {"v2": "matanyone2.safetensors", "v1": "matanyone.safetensors"}


class MatteError(RuntimeError):
    pass


def _wangp_root() -> Path:
    return Path(os.environ.get("WANGP_ROOT", r"E:\repo\wan2.1gp"))


def _find_mask_dir() -> Path:
    """The folder with config.json and the weights: WanGP's ckpts/mask under its own root or any checkpoint path in its config."""
    roots = [_wangp_root() / "ckpts"]
    cfg = _wangp_root() / "wgp_config.json"
    if cfg.is_file():
        try:
            roots += [(_wangp_root() / p) for p in json.loads(cfg.read_text(encoding="utf-8")).get("checkpoints_paths", [])]
        except Exception:
            pass
    for root in roots:
        if (root / "mask" / "config.json").is_file():
            return root / "mask"
    raise MatteError("MatAnyone weights not found (ckpts/mask/config.json)")


def alpha_for_image(image: Path, mask: np.ndarray, version: str = "v2", timeout: float = 600) -> np.ndarray:
    """Float32 alpha in [0, 1], same size as the image, from a bool mask of one person."""
    with tempfile.TemporaryDirectory() as tmp:
        mask_path, out = Path(tmp) / "mask.png", Path(tmp) / "alpha.png"
        cv2.imencode(".png", mask.astype(np.uint8) * 255)[1].tofile(str(mask_path))
        env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO), str(_wangp_root())])}
        r = subprocess.run([sys.executable, "-m", "backend.remake.matte", str(image), str(mask_path), str(out), version], cwd=str(REPO), env=env,
                           capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0 or not out.is_file():
            raise MatteError(f"the matting failed: {(r.stderr or r.stdout)[-600:]}")
        alpha = cv2.imdecode(np.fromfile(str(out), np.uint8), cv2.IMREAD_GRAYSCALE)
    return alpha.astype(np.float32) / 255.0


def _main(image: str, mask_path: str, out: str, version: str) -> None:
    import json as _json
    import torch
    from omegaconf import OmegaConf
    from mmgp import offload
    from preprocessing.matanyone.matanyone.model.matanyone import MatAnyone
    from preprocessing.matanyone.matanyone.inference.inference_core import InferenceCore
    from preprocessing.matanyone.matanyone_wrapper import matanyone

    mask_dir = _find_mask_dir()
    weights = mask_dir / VERSION_FILES[version]
    cfg = _json.loads((mask_dir / "config.json").read_text(encoding="utf-8-sig"))
    model = MatAnyone(OmegaConf.create(cfg["cfg"]), single_object=cfg.get("single_object", True)).eval()
    offload.load_model_data(model, str(weights), writable_tensors=False, default_dtype=None)
    model = model.cuda()
    img = cv2.cvtColor(cv2.imdecode(np.fromfile(image, np.uint8), 1), cv2.COLOR_BGR2RGB)
    m = cv2.imdecode(np.fromfile(mask_path, np.uint8), cv2.IMREAD_GRAYSCALE)
    processor = InferenceCore(model, cfg=model.cfg)
    _, phas = matanyone(processor, [img], m.astype(np.float32), n_warmup=WARMUP)
    pha = np.squeeze(phas[-1])
    cv2.imencode(".png", pha)[1].tofile(out)
    del processor, model
    torch.cuda.empty_cache()


if __name__ == "__main__":
    _main(*sys.argv[1:5])
