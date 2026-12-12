"""ComfyUI as an alternative Qwen-Image 2.1 provider for character images.

Why: WanGP's native Qwen 2.1 integration produced broken (crusty) edits and was
2-4x slower in a controlled A/B on 2026-09-23 — same source/prompt/seed, with
and without the LoRA — while ComfyUI's GGUF path was clean at both CFG 1 and 4.

The graph mirrors what was proven by hand: UnetLoaderGGUF (+ optional
LoraLoaderModelOnly) -> TextEncodeQwenImage21 (edit sources wired as
`images.image_N`, which also yields the edit latent) -> KSampler -> VAEDecode.
Everything runs through the JobStore's single slot (submit_callable), and the
WanGP model is released first / ComfyUI's memory freed after, so the two never
hold the 23GB card at the same time.
"""

from __future__ import annotations

import json
import mimetypes
import os
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

import psutil

COMFY_URL = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
COMFY_ROOT = Path(os.environ.get("COMFYUI_ROOT", r"E:\repo\ComfyUI_windows_portable\ComfyUI"))
# Portable install used to auto-start ComfyUI headless when a job needs it.
COMFY_PORTABLE = Path(os.environ.get("COMFYUI_PORTABLE", str(COMFY_ROOT.parent)))
COMFY_PYTHON = COMFY_PORTABLE / "python_embeded" / "python.exe"
# Only a ComfyUI that h3-studio started itself is ever shut down for idling.
IDLE_SHUTDOWN_S = float(os.environ.get("COMFYUI_IDLE_MINUTES", "15")) * 60
STARTUP_TIMEOUT_S = 240
# Keep VRAM free for the decode: an H3 still with 3 reference images hung in its decode twice on 2026-10-12 (VRAM full at
# 22/23 GB with the 20B model still resident; Windows then spills into shared memory and crawls at 100% GPU / ~130 W
# instead of failing). ComfyUI's own default reserve is smaller. 3 GB was not enough for masked swaps (H3 + Turbo + swap
# LoRA + SAM): three stalls at step 0-1 on 2026-10-30, one on a fresh instance twice in a row; with 5 GB the same scene ran.
# --disable-assets: ComfyUI's assets system (switched on by --windows-standalone-build) scans models/input/output (68k files here, ~400 s of CPU)
# after every start and stalls the HTTP server meanwhile, so renders sat queued and requests timed out (2026-11-03).
COMFY_EXTRA_ARGS = os.environ.get("COMFYUI_EXTRA_ARGS", "--reserve-vram 5 --disable-assets").split()
LOG_PATH = Path(__file__).resolve().parent / "data" / "comfyui_autostart.log"
PID_PATH = Path(__file__).resolve().parent / "data" / "comfyui_autostart.pid"

UNET_NAME = "Qwen-Image-2.1-Q4_K_M-HQv3.gguf"
CLIP_NAME = "qwen3vl_8b_w4a8.safetensors"
VAE_NAME = "qwen_image_2.1_vae_bf16.safetensors"
# ComfyUI's Qwen 2.1 template values; CFG 4 / 40 steps looked the same in the
# A/B but took ~2x longer.
DEFAULT_STEPS = 25
DEFAULT_CFG = 1.0

# H3 stills (provider "h3still"): MiniMax H3 Ref2VA rendering ONE frame through the Fizgig H3 Still nodes
# (custom_nodes/ComfyUI-Fizgig-H3-Still: a true 1-latent-frame latent + a decode that doesn't band a lone frame).
# Same model files as the swap graph. Tested 2026-10-12 at 1920x1088 with two <Picture N> refs: 63 s warm (92 s cold)
# for 20 er_sde steps, against 388 s for the shortest 1080p clip; 8 steps with the Acc LoRA only saved 15 s.
H3_STILL_NODE_DIR = COMFY_ROOT / "custom_nodes" / "ComfyUI-Fizgig-H3-Still"
H3_UNET_NAME = "minimax_h3_ref2va_pruned_fp8_scaled.safetensors"
H3_CLIP_NAME = "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
H3_VAE_NAME = "minimax_h3_video_vae_fp16.safetensors"
H3_STILL_STEPS = 20
H3_STILL_SAMPLER = "er_sde"
# The node author finds stills best from ~2-3 MP up; smaller ones come out weaker.
H3_STILL_MIN_PIXELS = 1_900_000
H3_STILL_MAX_PIXELS = 4_500_000
H3_STILL_TIMEOUT_S = 600


class ComfyError(RuntimeError):
    pass


def _get(path: str, timeout: float = 10) -> Any:
    with urllib.request.urlopen(f"{COMFY_URL}{path}", timeout=timeout) as r:
        return json.loads(r.read())


def _post_json(path: str, body: dict[str, Any], timeout: float = 30) -> Any:
    req = urllib.request.Request(f"{COMFY_URL}{path}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raise ComfyError(f"ComfyUI {path} -> HTTP {exc.code}: {exc.read().decode(errors='replace')[:1500]}") from exc


def is_available() -> bool:
    try:
        _get("/system_stats", timeout=2)
        return True
    except Exception:
        return False


def _port_open() -> bool:
    """True if something is listening on ComfyUI's port -- i.e. it's running
    but momentarily not answering HTTP (e.g. mid /free)."""
    parsed = urllib.parse.urlparse(COMFY_URL)
    try:
        with socket.create_connection((parsed.hostname or "127.0.0.1", parsed.port or 80), timeout=1):
            return True
    except OSError:
        return False


def can_autostart() -> bool:
    return COMFY_PYTHON.is_file() and (COMFY_ROOT / "main.py").is_file()


class _Manager:
    """Starts ComfyUI headless on demand and stops it after IDLE_SHUTDOWN_S
    without jobs -- but only an instance it started itself; a ComfyUI the user
    launched by hand is used as-is and never touched.

    Ownership survives backend restarts: the auto-started process id is kept
    in PID_PATH and re-adopted on startup (adopt()), so a force-killed
    backend doesn't leave an orphaned ComfyUI that nothing ever idles out."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: psutil.Process | None = None
        self._busy = 0
        self._last_used = time.time()
        self._watcher: threading.Thread | None = None

    def _alive(self) -> bool:
        try:
            return self._proc is not None and self._proc.is_running() and self._proc.status() != psutil.STATUS_ZOMBIE
        except psutil.Error:
            return False

    def owns_running_instance(self) -> bool:
        with self._lock:
            return self._alive()

    def adopt(self) -> None:
        """Called at backend startup: take back ownership of a ComfyUI this
        app auto-started before a restart. The command line is checked so a
        reused pid can never make us kill an unrelated process."""
        with self._lock:
            try:
                pid = int(PID_PATH.read_text().strip())
                proc = psutil.Process(pid)
                cmdline = " ".join(proc.cmdline())
            except (OSError, ValueError, psutil.Error):
                PID_PATH.unlink(missing_ok=True)
                return
            if "main.py" not in cmdline or "--disable-auto-launch" not in cmdline or str(COMFY_ROOT) not in cmdline:
                PID_PATH.unlink(missing_ok=True)
                return
            self._proc = proc
            self._last_used = time.time()
            self._start_watcher()

    def ensure_running(self) -> None:
        deadline = time.time() + STARTUP_TIMEOUT_S
        # Already up, or up but briefly unresponsive (mid /free): wait for it.
        while not is_available():
            with self._lock:
                if not self._alive() and not _port_open():
                    self._start()
                if not self._alive():
                    raise ComfyError(f"ComfyUI exited while starting -- see {LOG_PATH}")
            if time.time() > deadline:
                raise ComfyError(f"ComfyUI did not come up at {COMFY_URL} within {STARTUP_TIMEOUT_S}s -- see {LOG_PATH}")
            time.sleep(2)

    def _start(self) -> None:
        if not can_autostart():
            raise ComfyError(f"ComfyUI is not running at {COMFY_URL} and no portable install was found at {COMFY_PORTABLE} to start it.")
        port = urllib.parse.urlparse(COMFY_URL).port or 8188
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        log = open(LOG_PATH, "ab")
        self._proc = psutil.Popen(
            [str(COMFY_PYTHON), "-s", str(COMFY_ROOT / "main.py"), "--windows-standalone-build", "--disable-auto-launch", "--port", str(port),
             *COMFY_EXTRA_ARGS],
            cwd=str(COMFY_PORTABLE), stdout=log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        PID_PATH.write_text(str(self._proc.pid))
        self._last_used = time.time()
        self._start_watcher()

    def _start_watcher(self) -> None:
        if self._watcher is None or not self._watcher.is_alive():
            self._watcher = threading.Thread(target=self._idle_loop, daemon=True, name="comfyui-idle")
            self._watcher.start()

    def job_started(self) -> None:
        with self._lock:
            self._busy += 1
            self._last_used = time.time()

    def job_finished(self) -> None:
        with self._lock:
            self._busy = max(0, self._busy - 1)
            self._last_used = time.time()

    def _idle_loop(self) -> None:
        while True:
            time.sleep(30)
            with self._lock:
                if not self._alive():
                    self._proc = None
                    PID_PATH.unlink(missing_ok=True)
                    return
                if self._busy == 0 and time.time() - self._last_used > IDLE_SHUTDOWN_S:
                    self.stop()
                    return

    def restart(self) -> bool:
        """Stops a stuck ComfyUI this app started and brings up a fresh one. False (nothing touched) for one started by hand."""
        with self._lock:
            if not self._alive():
                return False
            self.stop()
        self.ensure_running()
        return True

    def stop(self) -> None:
        with self._lock:
            if self._alive():
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=20)
                except psutil.TimeoutExpired:
                    self._proc.kill()
                except psutil.Error:
                    pass
            self._proc = None
            PID_PATH.unlink(missing_ok=True)


manager = _Manager()


def gpu_looks_stuck() -> bool:
    """One nvidia-smi sample of the stall seen with H3 in ComfyUI: the GPU pinned at ~100% while drawing little power
    (~125 W, against 350-430 W for real sampling) -- it is thrashing memory, not computing. False when unsure."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu,power.draw", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        util, power = (float(x) for x in out.stdout.splitlines()[0].split(","))
    except Exception:  # noqa: BLE001
        return False
    return util >= 95 and power < 180


def list_loras() -> list[str]:
    """LoRA files ComfyUI can load. Read from disk so the dropdown works even
    while ComfyUI is stopped (a generation then fails with a clear message)."""
    folder = COMFY_ROOT / "models" / "loras"
    if not folder.is_dir():
        return []
    names = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*.safetensors"))
    # The folder mixes LoRAs for every model ComfyUI runs; only Qwen ones apply
    # here (character LoRAs are named <name>_qwen21_e<N>). Fall back to all.
    qwen = [n for n in names if "qwen" in n.lower()]
    return qwen or names


def _upload_image(path: str) -> str:
    """Uploads a local file to ComfyUI's input folder, returns the name to use in LoadImage."""
    src = Path(path)
    boundary = uuid.uuid4().hex
    name = f"h3studio_{uuid.uuid4().hex[:8]}{src.suffix.lower()}"
    content_type = mimetypes.guess_type(src.name)[0] or "application/octet-stream"
    body = b"".join([
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\nContent-Type: {content_type}\r\n\r\n".encode(),
        src.read_bytes(),
        f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n--{boundary}--\r\n".encode(),
    ])
    req = urllib.request.Request(f"{COMFY_URL}/upload/image", data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        info = json.loads(r.read())
    return f"{info['subfolder']}/{info['name']}" if info.get("subfolder") else info["name"]


def build_graph(params: dict[str, Any], uploaded_sources: list[str]) -> dict[str, Any]:
    g: dict[str, Any] = {
        "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": UNET_NAME}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": CLIP_NAME, "type": "qwen_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": VAE_NAME}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": params["output_prefix"]}},
    }
    encode: dict[str, Any] = {"clip": ["2", 0], "prompt": params["prompt"], "negative_prompt": "", "resolution": 1024}
    if uploaded_sources:
        encode["vae"] = ["3", 0]
        for i, name in enumerate(uploaded_sources, start=1):
            g[f"src{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
            encode[f"images.image_{i}"] = [f"src{i}", 0]
        latent = ["5", 2]  # TextEncodeQwenImage21 emits the edit latent when given images
    if not uploaded_sources or params.get("aspect") == "wide":
        # Text-to-image, or an edit forced to 16:9 (storyboard frames for H3
        # clips): an empty latent at the chosen size; the sources still
        # condition it through the text encoder.
        g["6"] = {"class_type": "EmptyLatentImage", "inputs": {"width": params["width"], "height": params["height"], "batch_size": 1}}
        latent = ["6", 0]
    g["5"] = {"class_type": "TextEncodeQwenImage21", "inputs": encode}

    model: list[Any] = ["1", 0]
    if params.get("lora"):
        g["10"] = {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["1", 0], "lora_name": params["lora"], "strength_model": float(params.get("lora_multiplier", 1.0))}}
        model = ["10", 0]
    g["7"] = {"class_type": "KSampler", "inputs": {
        "model": model, "positive": ["5", 0], "negative": ["5", 1], "latent_image": latent,
        "seed": int(params["seed"]), "steps": int(params.get("steps", DEFAULT_STEPS)), "cfg": float(params.get("cfg", DEFAULT_CFG)),
        "sampler_name": "euler", "scheduler": "simple", "denoise": 1,
    }}
    return g


def h3_still_available() -> bool:
    return H3_STILL_NODE_DIR.is_dir()


def h3_still_size(resolution: str) -> tuple[int, int]:
    """A still size with the shape of `resolution` ("WxH", e.g. a clip's 1280x704) and at least ~2 MP: the smallest
    scale that keeps both sides multiples of 32 when there is one (1280x704 -> 1920x1056), else the nearest rounding."""
    w, h = (int(v) for v in resolution.lower().split("x"))
    for scale in (1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4):
        sw, sh = w * scale, h * scale
        if sw * sh < H3_STILL_MIN_PIXELS:
            continue
        if sw * sh > H3_STILL_MAX_PIXELS:
            break
        if sw == int(sw) and sh == int(sh) and int(sw) % 32 == 0 and int(sh) % 32 == 0:
            return int(sw), int(sh)
    scale = max(1.0, (H3_STILL_MIN_PIXELS / (w * h)) ** 0.5)
    return max(32, round(w * scale / 32) * 32), max(32, round(h * scale / 32) * 32)


def build_h3_still_graph(params: dict[str, Any], uploaded_sources: list[str]) -> dict[str, Any]:
    """MiniMax H3 Reference to Video for the conditioning (uploaded_sources are <Picture 1>, <Picture 2>... in the
    prompt), but sampled on a one-frame Fizgig latent and decoded with the Fizgig still decode."""
    w, h = int(params["width"]), int(params["height"])
    cond: dict[str, Any] = {"clip": ["2", 0], "vae": ["3", 0], "prompt": params["prompt"], "width": w, "height": h,
                            "length": 124, "ref_image_size": "match"}
    g: dict[str, Any] = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": H3_UNET_NAME, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": H3_CLIP_NAME, "type": "minimax", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": H3_VAE_NAME}},
        "4": {"class_type": "MiniMaxH3ReferenceToVideo", "inputs": cond},
        "5": {"class_type": "FizgigH3StillLatent", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "6": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(params["seed"])}},
        "7": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": params.get("sampler") or H3_STILL_SAMPLER}},
        "8": {"class_type": "BasicScheduler", "inputs": {"model": ["1", 0], "scheduler": "simple",
                                                          "steps": int(params.get("steps") or H3_STILL_STEPS), "denoise": 1.0}},
        "9": {"class_type": "BasicGuider", "inputs": {"model": ["1", 0], "conditioning": ["4", 0]}},
        "10": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["6", 0], "guider": ["9", 0], "sampler": ["7", 0],
                                                                 "sigmas": ["8", 0], "latent_image": ["5", 0]}},
        "11": {"class_type": "FizgigH3StillDecode", "inputs": {"samples": ["10", 0], "vae": ["3", 0]}},
        "12": {"class_type": "SaveImage", "inputs": {"images": ["11", 0], "filename_prefix": params["output_prefix"]}},
    }
    for i, name in enumerate(uploaded_sources):
        g[f"src{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        cond[f"ref_images.ref_image_{i}"] = [f"src{i}", 0]
    return g


HYPERFLOW_NODE_DIR = COMFY_ROOT / "custom_nodes" / "ComfyUI-HyperFlow-Flash"
HYPERFLOW_UNET_NAME = "minimax_h3_ref2va_hyperflow_flash_14b-Q4_K_M.gguf"
HYPERFLOW_FL2VA_UNET_NAME = "minimax_h3_fl2va_hyperflow_flash_14b-Q4_K_M.gguf"  # first / last frame clips (no reference images)
HYPERFLOW_AUDIO_VAE_NAME = "minimax_h3_audio_vae_fp32.safetensors"
HYPERFLOW_STEPS = 6  # HyperFlowSigmas offers 4, 6 or 8; CFG is always 1
HYPERFLOW_TIMEOUT_S = 1500


def hyperflow_available(frames: bool = False) -> bool:
    """The node pack and the checkpoint: the Ref2VA one, or with frames=True the FL2VA one (clips that open or end on an image)."""
    models = COMFY_ROOT / "models"
    name = HYPERFLOW_FL2VA_UNET_NAME if frames else HYPERFLOW_UNET_NAME
    return HYPERFLOW_NODE_DIR.is_dir() and any((models / d / name).is_file() for d in ("unet", "diffusion_models"))


def _fit_image(path: str, width: int, height: int) -> str:
    """A copy of the image at exactly width x height (centre-cropped to the clip's shape first), so a first / last frame of any
    size or shape fills the clip without stretching."""
    import cv2
    import numpy as np
    import tempfile
    img = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ComfyError(f"could not read the frame image {path}")
    h, w = img.shape[:2]
    target = width / height
    if w / h > target:
        nw = int(round(h * target)); x0 = (w - nw) // 2; img = img[:, x0:x0 + nw]
    else:
        nh = int(round(w / target)); y0 = (h - nh) // 2; img = img[y0:y0 + nh]
    interp = cv2.INTER_LANCZOS4 if width > img.shape[1] else cv2.INTER_AREA
    img = cv2.resize(img, (width, height), interpolation=interp)
    out = Path(tempfile.gettempdir()) / f"h3studio_frame_{uuid.uuid4().hex[:8]}.png"
    cv2.imencode(".png", img)[1].tofile(str(out))
    return str(out)


def build_hyperflow_graph(params: dict[str, Any], uploaded_sources: list[str]) -> dict[str, Any]:
    """A clip with HyperFlow H3 Flash (14B, Video Rebirth's distilled MiniMax H3, GGUF): the same Ref2VA conditioning as H3
    (uploaded_sources are <Picture 1>, <Picture 2>... in the prompt), 6 steps at CFG 1, video and sound out in one mp4.
    Mirrors the node pack's own example_workflows/api/hyperflow_ref2v_api.json."""
    frames = params.get("frames")  # ["first"] or ["first", "last"]: a clip that opens (and ends) on an image
    cond: dict[str, Any] = {"clip": ["2", 0], "vae": ["3", 0], "audio_vae": ["4", 0], "prompt": params["prompt"],
                            "width": int(params["width"]), "height": int(params["height"]), "length": int(params["length"]),
                            "ref_image_size": "match"}
    if frames:
        # Opens on an image: the FL2VA checkpoint and the image-to-video node, which takes no reference images or voices
        # (the identity comes from the frames themselves); node pack templates hyperflow_i2v / hyperflow_flf2v.
        cond = {"clip": ["2", 0], "vae": ["3", 0], "prompt": params["prompt"], "width": int(params["width"]),
                "height": int(params["height"]), "length": int(params["length"]), "first_frame": ["src0", 0]}
        if "last" in frames:
            cond["last_frame"] = ["src1", 0]
    g: dict[str, Any] = {
        "1": {"class_type": "HyperFlowGGUFLoader", "inputs": {"unet_name": HYPERFLOW_FL2VA_UNET_NAME if frames else HYPERFLOW_UNET_NAME}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": H3_CLIP_NAME, "type": "minimax", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": H3_VAE_NAME}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": HYPERFLOW_AUDIO_VAE_NAME}},
        "5": {"class_type": "MiniMaxH3ImageToVideo" if frames else "MiniMaxH3ReferenceToVideo", "inputs": cond},
        "6": {"class_type": "HyperFlowSigmas", "inputs": {"model": ["1", 0], "steps": int(params.get("steps") or HYPERFLOW_STEPS)}},
        "7": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "8": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(params["seed"])}},
        "9": {"class_type": "BasicGuider", "inputs": {"model": ["1", 0], "conditioning": ["5", 0]}},
        "10": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["8", 0], "guider": ["9", 0], "sampler": ["7", 0],
                                                                 "sigmas": ["6", 0], "latent_image": ["5", 1]}},
        "11": {"class_type": "VAEDecode", "inputs": {"samples": ["10", 0], "vae": ["3", 0]}},
        "12": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["10", 0], "vae": ["4", 0]}},
        "13": {"class_type": "CreateVideo", "inputs": {"images": ["11", 0], "audio": ["12", 0], "fps": 24}},
        "14": {"class_type": "SaveVideo", "inputs": {"video": ["13", 0], "filename_prefix": params["output_prefix"], "format": "mp4"}},
    }
    for i, name in enumerate(uploaded_sources):
        g[f"src{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        if not frames:
            cond[f"ref_images.ref_image_{i}"] = [f"src{i}", 0]
    for i, name in enumerate([] if frames else params.get("uploaded_audio") or []):  # <Audio 1>, <Audio 2>...: the voices
        g[f"aud{i}"] = {"class_type": "LoadAudio", "inputs": {"audio": name}}
        cond[f"ref_audios.ref_audio_{i}"] = [f"aud{i}", 0]
    return g


PIKA_LORA_NAME = "pika_h3_flex_ref2va_comfy_bf16.safetensors"
PIKA_SIGMAS = "1.0, 0.972973, 0.923077, 0.8, 0.571429, 0.333333, 0.0"  # 6 steps, from the Comfy-Org template video_pika_h3_flex_ref2va


def pika_available() -> bool:
    models = COMFY_ROOT / "models"
    return (models / "loras" / PIKA_LORA_NAME).is_file() and any((models / d / H3_UNET_NAME).is_file() for d in ("diffusion_models", "unet"))


def build_pika_graph(params: dict[str, Any], uploaded_sources: list[str]) -> dict[str, Any]:
    """A clip with Pika H3 Flex (a rank-128 LoRA on the pruned H3 Ref2VA checkpoint): the same reference conditioning as H3
    (uploaded_sources are <Picture 1>, <Picture 2>... in the prompt), 6 steps with the template's own sigmas, lcm, CFG 1."""
    cond: dict[str, Any] = {"clip": ["3", 0], "vae": ["4", 0], "audio_vae": ["5", 0], "prompt": params["prompt"],
                            "width": int(params["width"]), "height": int(params["height"]), "length": int(params["length"]),
                            "ref_image_size": "match"}
    g: dict[str, Any] = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": H3_UNET_NAME, "weight_dtype": "default"}},
        "2": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["1", 0], "lora_name": PIKA_LORA_NAME, "strength_model": 1.0}},
        "3": {"class_type": "CLIPLoader", "inputs": {"clip_name": H3_CLIP_NAME, "type": "minimax", "device": "default"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": H3_VAE_NAME}},
        "5": {"class_type": "VAELoader", "inputs": {"vae_name": HYPERFLOW_AUDIO_VAE_NAME}},
        "6": {"class_type": "MiniMaxH3ReferenceToVideo", "inputs": cond},
        "7": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(params["seed"])}},
        "8": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "lcm"}},
        "9": {"class_type": "ManualSigmas", "inputs": {"sigmas": PIKA_SIGMAS}},
        "10": {"class_type": "BasicGuider", "inputs": {"model": ["2", 0], "conditioning": ["6", 0]}},
        "11": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["7", 0], "guider": ["10", 0], "sampler": ["8", 0],
                                                                 "sigmas": ["9", 0], "latent_image": ["6", 1]}},
        "12": {"class_type": "LTXVSeparateAVLatent", "inputs": {"av_latent": ["11", 0]}},
        "13": {"class_type": "VAEDecode", "inputs": {"samples": ["12", 0], "vae": ["4", 0]}},
        "14": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["12", 1], "vae": ["5", 0]}},
        "15": {"class_type": "CreateVideo", "inputs": {"images": ["13", 0], "audio": ["14", 0], "fps": 24}},
        "16": {"class_type": "SaveVideo", "inputs": {"video": ["15", 0], "filename_prefix": params["output_prefix"], "format": "mp4"}},
    }
    for i, name in enumerate(uploaded_sources):
        g[f"src{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
        cond[f"ref_images.ref_image_{i}"] = [f"src{i}", 0]
    for i, name in enumerate(params.get("uploaded_audio") or []):
        g[f"aud{i}"] = {"class_type": "LoadAudio", "inputs": {"audio": name}}
        cond[f"ref_audios.ref_audio_{i}"] = [f"aud{i}", 0]
    return g


_HYPERFLOW_STAGES = {"1": "Loading model", "2": "Loading text encoder", "3": "Loading VAE", "4": "Loading VAE", "5": "Encoding prompt",
                     "6": "Preparing", "10": "Sampling", "11": "Decoding video", "12": "Decoding audio", "13": "Building video", "14": "Saving"}


_PIKA_STAGES = {"1": "Loading model", "2": "Loading LoRA", "3": "Loading text encoder", "4": "Loading VAE", "5": "Loading VAE", "6": "Encoding prompt",
                "9": "Preparing", "11": "Sampling", "12": "Decoding video", "13": "Decoding video", "14": "Decoding audio", "15": "Building video", "16": "Saving"}


def hyperflow_progress(msg: dict[str, Any], prompt_id: str, stages: dict[str, str] | None = None) -> dict[str, Any] | None:
    """A ComfyUI websocket message of the HyperFlow graph -> {stage, value, max, fraction} (the shape the queue widget shows)."""
    data = msg.get("data") or {}
    if data.get("prompt_id") != prompt_id:
        return None
    stage = (stages or _HYPERFLOW_STAGES).get(str(data.get("node")), "Working")
    if msg.get("type") == "progress" and data.get("max"):
        value, mx = int(data.get("value", 0)), int(data["max"])
        return {"stage": stage, "value": value, "max": mx, "fraction": value / mx}
    if msg.get("type") == "executing" and data.get("node") is not None:
        return {"stage": stage, "value": None, "max": None, "fraction": None}
    return None


def _listen_progress(prompt_id: str, client_id: str, key: str, stop: threading.Event, stages: dict[str, str] | None = None) -> None:
    """Feeds ComfyUI's websocket progress for one prompt to the queue widget (swap.progress, keyed by `key`) until `stop`.
    A nicety: without the websocket client library the render just runs without it."""
    from .swap import progress
    try:
        import websocket  # websocket-client
        ws = websocket.create_connection(COMFY_URL.replace("http", "ws", 1) + f"/ws?clientId={client_id}", timeout=5)
    except Exception:  # noqa: BLE001
        return
    try:
        while not stop.is_set():
            try:
                raw = ws.recv()
            except Exception as exc:  # noqa: BLE001
                if type(exc).__name__ == "WebSocketTimeoutException":
                    continue
                return
            if not isinstance(raw, str):
                continue
            try:
                info = hyperflow_progress(json.loads(raw), prompt_id, stages)
            except ValueError:
                continue
            if info:
                progress.set(key, info)
    finally:
        try:
            ws.close()
        except Exception:  # noqa: BLE001
            pass


def _cancel_prompt(prompt_id: str) -> None:
    """Removes a prompt from ComfyUI's queue, or interrupts it if it is the one running."""
    try:
        _post_json("/queue", {"delete": [prompt_id]}, timeout=15)
        queue = _get("/queue", timeout=15)
        if any(item[1] == prompt_id for item in queue.get("queue_running") or []):
            _post_json("/interrupt", {}, timeout=15)
    except Exception:
        pass


def make_runner(params: dict[str, Any], release_wangp: Callable[[], None], timeout_s: float = 1800,
                keep_loaded: Callable[[], bool] | None = None, progress_key: str | None = None) -> Callable[[Path], Path]:
    """Returns a JobStore.submit_callable runner that generates one image and
    writes it to dest_path (suffix taken from ComfyUI's output file)."""

    is_still = params.get("provider") == "h3still"
    is_pika = params.get("provider") == "pika"
    is_hyperflow = params.get("provider") in ("hyperflow", "pika")  # clips rendered by a ComfyUI video graph (one mp4 out)
    # A still takes ~1-2 min; one that runs for 10 is stuck (seen 2026-10-12: the decode hung at 100% GPU / ~130 W with
    # VRAM full, ComfyUI stopped answering, and its queued prompts blocked every job after it).
    limit_s = min(timeout_s, H3_STILL_TIMEOUT_S) if is_still else (HYPERFLOW_TIMEOUT_S if is_hyperflow else timeout_s)

    def run(dest_path: Path) -> Path:
        release_wangp()  # free WanGP's VRAM before ComfyUI (re)starts / loads its model
        manager.job_started()
        try:
            manager.ensure_running()
            sources = params.get("source_paths") or []
            if is_hyperflow and params.get("frames"):
                sources = [_fit_image(p, int(params["width"]), int(params["height"])) for p in sources]
            uploaded = [_upload_image(p) for p in sources]
            if is_hyperflow:
                with_audio = {**params, "uploaded_audio": [_upload_image(p) for p in params.get("audio_paths") or []]}
                graph = build_pika_graph(with_audio, uploaded) if is_pika else build_hyperflow_graph(with_audio, uploaded)
            else:
                graph = build_h3_still_graph(params, uploaded) if is_still else build_graph(params, uploaded)
            client_id = uuid.uuid4().hex
            prompt_id = _post_json("/prompt", {"prompt": graph, "client_id": client_id})["prompt_id"]
            stop_listening = threading.Event()
            if is_hyperflow and progress_key:
                threading.Thread(target=_listen_progress, args=(prompt_id, client_id, progress_key, stop_listening, _PIKA_STAGES if is_pika else None), daemon=True,
                                 name=f"comfy-progress-{prompt_id[:6]}").start()
            deadline = time.time() + limit_s
            try:
                while True:
                    try:
                        history = _get(f"/history/{prompt_id}")
                    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
                        # ComfyUI stops answering for a while when it is busy (unloading models, a heavy decode): keep waiting.
                        history = {}
                    if prompt_id in history:
                        entry = history[prompt_id]
                        break
                    if time.time() > deadline:
                        raise ComfyError(f"ComfyUI took longer than {int(limit_s)} s -- stopped it (a stuck decode shows as 100% GPU at low power)")
                    time.sleep(1.5)
            except BaseException:
                _cancel_prompt(prompt_id)  # never leave it queued or running inside ComfyUI after giving up on it
                raise
            status = entry.get("status") or {}
            if status.get("status_str") != "success":
                messages = [m for m in status.get("messages") or [] if m and m[0] == "execution_error"]
                detail = messages[0][1].get("exception_message") if messages else status.get("status_str")
                raise ComfyError(f"ComfyUI execution failed: {detail}")
            kinds = ("images", "videos") if is_hyperflow else ("images",)
            images = [img for out in entry.get("outputs", {}).values() for kind in kinds for img in out.get(kind, [])]
            if not images:
                raise ComfyError("ComfyUI finished but produced no " + ("video" if is_hyperflow else "image"))
            img = images[0]
            query = urllib.parse.urlencode({"filename": img["filename"], "subfolder": img.get("subfolder", ""), "type": img.get("type", "output")})
            with urllib.request.urlopen(f"{COMFY_URL}/view?{query}", timeout=60) as r:
                data = r.read()
            if not dest_path.suffix:
                dest_path = dest_path.with_suffix(Path(img["filename"]).suffix or ".png")
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            dest_path.write_bytes(data)
            return dest_path
        finally:
            if is_hyperflow and progress_key:
                try:
                    stop_listening.set()
                    from .swap import progress
                    progress.clear(progress_key)
                except NameError:
                    pass
            # Give the VRAM back so the next H3 clip doesn't crawl -- unless the next job is ComfyUI again (a batch of stills):
            # unloading and reloading the 20B model + text encoder cost ~30 s per still.
            if not (keep_loaded and keep_loaded()):
                try:
                    _post_json("/free", {"unload_models": True, "free_memory": True}, timeout=30)
                except Exception:
                    pass
            manager.job_finished()

    return run
