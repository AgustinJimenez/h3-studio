"""Runs one swap pass (one person, one chunk of one scene) through ComfyUI as a queued job."""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import graph, masked, progress, scenes, track

BLACK_LUMA = 20.0  # video-range black is 16; real footage is far above 20
POLL_S = 1.5
TIMEOUT_S = 3 * 3600
# A render that sends no progress for this long while the GPU shows the stall pattern (comfy.gpu_looks_stuck) for
# STALL_CONFIRM_S is stuck: seen twice, 10-24 min on one step that normally takes ~10 s. A cold model load can be
# quiet for ~9 min, hence the margin.
STALL_QUIET_S = 12 * 60
STALL_CONFIRM_S = 120


class PassError(RuntimeError):
    pass


class Stalled(PassError):
    pass


class ComfyClient:
    """The slice of ComfyUI the runner needs, over backend.comfy. Tests replace it with a fake."""

    def __init__(self, timeout_s: float = TIMEOUT_S) -> None:
        from .. import comfy
        self._c = comfy
        self._timeout_s = timeout_s
        self._client_id = uuid.uuid4().hex
        self._listening = threading.Event()
        self._last_activity = time.time()
        self.on_progress: Callable[[dict[str, Any]], None] | None = None

    def ensure_running(self) -> None:
        self._c.manager.ensure_running()

    def job_started(self) -> None:
        self._c.manager.job_started()

    def job_finished(self) -> None:
        self._c.manager.job_finished()

    def restart(self) -> bool:
        return self._c.manager.restart()

    def gpu_looks_stuck(self) -> bool:
        return self._c.gpu_looks_stuck()

    def upload(self, path: str) -> str:
        return self._c._upload_image(str(path))

    def queue(self, g: dict[str, Any]) -> str:
        prompt_id = self._c._post_json("/prompt", {"prompt": g, "client_id": self._client_id})["prompt_id"]
        self._last_activity = time.time()
        threading.Thread(target=self._listen, args=(prompt_id,), daemon=True, name=f"comfy-progress-{prompt_id[:6]}").start()
        return prompt_id

    def _listen(self, prompt_id: str) -> None:
        """Forwards ComfyUI's websocket progress for this prompt to on_progress until the pass is over."""
        try:
            import websocket  # websocket-client
            ws = websocket.create_connection(self._c.COMFY_URL.replace("http", "ws", 1) + f"/ws?clientId={self._client_id}", timeout=5)
        except Exception:  # noqa: BLE001 - progress is a nicety; the pass runs without it
            return
        self._listening.set()
        try:
            while self._listening.is_set():
                try:
                    raw = ws.recv()
                except Exception as exc:  # noqa: BLE001
                    if type(exc).__name__ == "WebSocketTimeoutException":
                        continue
                    return
                if not isinstance(raw, str) or self.on_progress is None:
                    continue
                try:
                    info = progress.from_message(json.loads(raw), prompt_id)
                except ValueError:
                    continue
                if info:
                    self._last_activity = time.time()
                    self.on_progress(info)
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass

    def stop_listening(self) -> None:
        self._listening.clear()

    def wait(self, prompt_id: str) -> dict[str, Any]:
        deadline = time.time() + self._timeout_s
        stuck_since: float | None = None
        while True:
            try:
                history = self._c._get(f"/history/{prompt_id}")
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError):
                history = {}  # ComfyUI stops answering HTTP for a while when it is busy (SAM, unloading models): keep waiting
            if prompt_id in history:
                return history[prompt_id]
            if time.time() > deadline:
                raise PassError("ComfyUI generation timed out")
            # Only judged while progress is being received at all (no websocket = no way to tell quiet from stuck).
            if self._listening.is_set() and time.time() - self._last_activity > STALL_QUIET_S:
                if self.gpu_looks_stuck():
                    stuck_since = stuck_since or time.time()
                    if time.time() - stuck_since > STALL_CONFIRM_S:
                        raise Stalled(f"ComfyUI stalled: no progress for {round((time.time() - self._last_activity) / 60)} min "
                                      "with the GPU at 100% but low power")
                else:
                    stuck_since = None
            time.sleep(POLL_S)

    def view(self, filename: str, subfolder: str, type_: str) -> bytes:
        query = urllib.parse.urlencode({"filename": filename, "subfolder": subfolder, "type": type_})
        with urllib.request.urlopen(f"{self._c.COMFY_URL}/view?{query}", timeout=120) as r:
            return r.read()

    def free(self) -> None:
        try:
            self._c._post_json("/free", {"unload_models": True, "free_memory": True}, timeout=30)
        except Exception:  # noqa: BLE001
            pass

    def interrupt(self) -> None:
        try:
            self._c._post_json("/interrupt", {}, timeout=10)
        except Exception:  # noqa: BLE001
            pass


def mean_luma(path: str) -> float:
    """Mean Y of every 8th frame (video-range: black is 16)."""
    r = subprocess.run([scenes.ffmpeg_exe(), "-v", "info", "-i", str(path), "-vf",
                        "select='not(mod(n\\,8))',signalstats,metadata=print:key=lavfi.signalstats.YAVG",
                        "-an", "-f", "null", "-"], capture_output=True, text=True)
    vals = [float(v) for v in re.findall(r"YAVG=([0-9.]+)", r.stderr)]
    if not vals:
        raise PassError(f"could not measure brightness: {r.stderr[-200:]}")
    return sum(vals) / len(vals)


def _find(items: list[dict[str, Any]], key: str, value: Any) -> dict[str, Any]:
    for it in items:
        if it.get(key) == value:
            return it
    raise PassError(f"{key} {value!r} not found in the project")


def _saved_file(history: dict[str, Any], node_id: str) -> dict[str, Any]:
    status = history.get("status") or {}
    if status.get("status_str") != "success":
        messages = [m for m in status.get("messages") or [] if m and m[0] == "execution_error"]
        detail = messages[0][1].get("exception_message") if messages else status.get("status_str")
        raise PassError(f"ComfyUI execution failed: {detail}")
    node = (history.get("outputs") or {}).get(node_id) or {}
    files = node.get("images") or node.get("videos") or node.get("gifs") or []
    if not files:
        raise PassError("no SaveVideo output")
    return files[0]


def _external_mask(project: dict[str, Any], scene: dict[str, Any], person: dict[str, Any], clip: Path, frames: int, out_dir: Path,
                   pass_id: str, i: int, client: Any) -> tuple[str, int]:
    """Masks of a person with a manual track: SAM 2.1 seeded by a box on any frame (swap/track.py), as a black/white video that is
    uploaded for the render. Returns (uploaded name, expansion in px)."""
    spec = person["track"]
    seed = track.clip_frame(spec["frame"], scene["start_frame_src"], float(project["source"]["fps"]), frames)
    try:
        masks = track.track_masks(clip, seed, spec["box"], ref_size=(project["source"]["width"], project["source"]["height"]),
                                  model=spec.get("model") or track.DEFAULT_MODEL)
    except track.TrackError as exc:
        raise PassError(str(exc)) from exc
    if spec.get("until") is not None:
        masks = track.cut_after(masks, track.clip_frame(spec["until"], scene["start_frame_src"], float(project["source"]["fps"]), frames))
    if not masks.any():
        raise PassError(f"the tracker found nothing for {masked.sam_text(person)!r}: check the box and the frame it is on")
    dest = out_dir / f"{pass_id}_ext{i}.mp4"
    try:
        track.write_mask_video(masks, dest, scenes.ffmpeg_exe())
    except track.TrackError as exc:
        raise PassError(str(exc)) from exc
    return client.upload(str(dest)), int(spec.get("expand_px") or masked.EXTERNAL_EXPAND_PX)


AUTO_SEED_STEP = 4  # frames between the tries when looking for the first frame the person shows up on
AUTO_SEED_TRIES = 10
AUTO_SEED_RELATIVE_AREA = 0.4  # with confirm: the earliest detection at least this fraction of the biggest one seen (tiny blobs are noise)
AUTO_SEED_CONFIRM_GAP = 3  # frames later the same thing must be found again (confirm=True)
AUTO_SEED_MIN_AREA = 120  # px of the prepared frame: smaller than this is noise, not a person


SMALL_PX = 120  # a person shorter than this (source px) is rendered larger automatically
TARGET_PX = 240  # how tall the person should be after the enlargement
WORK_W, WORK_H = 1280, 768  # the enlarged crop's size


def auto_crop(height: float, size: tuple[int, int]) -> dict[str, Any]:
    """The following crop for a small person: the zoom that makes them about TARGET_PX tall (2-4), and the window that gives a WORK_W x WORK_H
    clip after the enlargement (kept inside the picture)."""
    zoom = min(8, max(2, -(-int(TARGET_PX) // max(1, int(round(height))))))
    w, h = min(size[0] // 2 * 2, WORK_W // zoom // 2 * 2), min(size[1] // 2 * 2, WORK_H // zoom // 2 * 2)
    return {"follow": True, "x": 0, "y": 0, "w": w, "h": h, "zoom": zoom, "auto": True}


def mask_box(mask: Any, scale: tuple[float, float], pad: float = 0.15) -> list[float] | None:
    """Bounding box of a bool mask, grown by `pad` and scaled to source pixels; None for an empty mask."""
    import numpy as np
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return None
    x1, x2, y1, y2 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    px, py = (x2 - x1) * pad + 2, (y2 - y1) * pad + 2
    return [float(max(0, x1 - px) * scale[0]), float(max(0, y1 - py) * scale[1]),
            float((x2 + px) * scale[0]), float((y2 + py) * scale[1])]


def auto_seed(project: dict[str, Any], scene: dict[str, Any], person: dict[str, Any], clip: Path, frames: int, client: Any, out_dir: Path,
              tag: str, tries: int = AUTO_SEED_TRIES, step: int = AUTO_SEED_STEP, confirm: bool = False,
              avoid: list[list[float]] | None = None) -> dict[str, Any]:
    """Finds the first frame of the scene on which SAM 3.1 sees this person (its text), every `step` frames, and returns a manual track spec
    (source frame + box + height) seeded there, so someone who is not on the first frame (a blur, entering later) needs no hand-drawn box.
    With `confirm` a detection only counts when SAM finds the same thing again AUTO_SEED_CONFIRM_GAP frames later (a one-frame false
    detection on a wall or a blur is not a person). `avoid` = boxes (source px) of other people: a detection on one of them is not this
    person (the text also matches them): that frame is skipped."""
    import cv2
    import numpy as np
    src_fps = float(project["source"]["fps"])
    text = (person.get("seed_text") or masked.sam_text(person)).strip()  # the text that FINDS them may differ from the one that selects them on the crop

    def detect(off: int, index: int = 0) -> dict[str, Any] | None:
        sub = out_dir / f"{tag}_seed{off}_{index}.mp4"
        r = subprocess.run([scenes.ffmpeg_exe(), "-v", "error", "-y", "-i", str(clip), "-vf",
                            f"select=gte(n\\,{off}),setpts=N/24/TB", "-an", "-r", "24", "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p",
                            str(sub)], capture_output=True, text=True)
        if r.returncode != 0:
            raise PassError(f"cutting the search clip failed: {r.stderr[-200:]}")
        g = masked.build_mask_graph(video_name=client.upload(str(sub)), people=[{"sam_text": text, "select": "index" if index else "largest", "index": index}],
                                    quality="preview", prefix=f"h3studio/seed_{tag}_{off}_{index}")
        try:
            history = client.wait(client.queue(g))
        except Exception:  # noqa: BLE001 - no detection on this frame (SAM raises) or a failed run
            return None
        if (history.get("status") or {}).get("status_str") not in (None, "success"):
            return None
        outs = history.get("outputs") or {}
        mask_f = ((outs.get("mask_save") or {}).get("images") or [None])[0]
        frame_f = ((outs.get("frames_save") or {}).get("images") or [None])[0]
        if not mask_f or not frame_f:
            return None
        mask = cv2.imdecode(np.frombuffer(client.view(mask_f["filename"], mask_f.get("subfolder", ""), mask_f.get("type", "output")), np.uint8), 0) > 127
        frame = cv2.imdecode(np.frombuffer(client.view(frame_f["filename"], frame_f.get("subfolder", ""), frame_f.get("type", "output")), np.uint8), 1)
        if mask.sum() < AUTO_SEED_MIN_AREA:
            return None
        sw, sh = project["source"]["width"], project["source"]["height"]
        box = mask_box(mask, (sw / frame.shape[1], sh / frame.shape[0]))
        if not box:
            return None
        ys = np.nonzero(mask.any(axis=1))[0]
        height = float((ys.max() - ys.min() + 1) * sh / frame.shape[0])
        return {"frame": int(scene["start_frame_src"] + round(off * src_fps / 24)), "box": box, "height": height, "area": int(mask.sum()), "off": off}

    found_all: list[dict[str, Any]] = []
    for t in range(tries):
        off = t * step
        if off >= frames:
            break
        found = detect(off)
        if found is not None and any(box_iou(found["box"], a) > 0.3 for a in avoid or []):
            found = None  # SAM keeps one instance per text, so there is no second-best to fall back to: just not this frame
        if found is None:
            continue
        if confirm:
            again = detect(off + AUTO_SEED_CONFIRM_GAP) if off + AUTO_SEED_CONFIRM_GAP < frames else None
            if again is None or box_iou(found["box"], again["box"]) < 0.15:
                continue
            found_all.append(found)  # scan the whole scene: the earliest detection that is big enough wins (below)
            continue
        return found
    if found_all:
        biggest = max(f["area"] for f in found_all)
        return next(f for f in found_all if f["area"] >= AUTO_SEED_RELATIVE_AREA * biggest)
    raise PassError(f"SAM never saw {text!r} in this scene: give the person a manual mask box instead")


SAME_PERSON_IOU = 0.6  # two people whose first-frame masks overlap more than this (of the smaller one) picked the same person
UNCHANGED_DIFF = 6.0  # mean abs difference (0-255) inside a person's mask below which the render did not change them


def first_frame_masks(client: Any, clip: Path, people: list[tuple[dict[str, Any], dict[str, Any]]], tag: str) -> list[Any]:
    """SAM 3.1 alone (no generation, ~20 s) on the exact clip the pass will render: each text-selected person's mask on the FIRST frame,
    bool [h, w] (None for a person with a manual mask). Used to catch two people that pick the same person before the render starts."""
    import cv2
    import numpy as np
    idx = [i for i, (person, _) in enumerate(people) if not masked.is_external(person)]
    out: list[Any] = [None] * len(people)
    if not idx:
        return out
    g = masked.build_mask_graph(video_name=client.upload(str(clip)),
                                people=[{"sam_text": masked.sam_text(people[i][0]), "select": people[i][0].get("select") or "largest",
                                         "index": people[i][0].get("index") or 0} for i in idx],
                                quality="preview", prefix=f"h3studio/distinct_{tag}")
    try:
        history = client.wait(client.queue(g))
    except Exception as exc:  # noqa: BLE001 - SAM raises when a text finds nobody
        raise PassError(f"SAM could not find everyone on the first frame of the clip being rendered ({str(exc)[:160]}). "
                        "Describe each person differently, or give them a manual mask.") from exc
    for k, i in enumerate(idx):
        node = "mask_save" if k == 0 else f"mask_save_p{k}"
        f = (((history.get("outputs") or {}).get(node) or {}).get("images") or [None])[0]
        if f:
            out[i] = cv2.imdecode(np.frombuffer(client.view(f["filename"], f.get("subfolder", ""), f.get("type", "output")), np.uint8), 0) > 127
    return out


def check_distinct(masks: list[Any], people: list[tuple[dict[str, Any], dict[str, Any]]]) -> None:
    """Raises a clear error when two people's texts select the same person on the clip (otherwise the render fails later with the
    unhelpful 'SAM found no subject')."""
    for a in range(len(masks)):
        for b in range(a + 1, len(masks)):
            if masks[a] is None or masks[b] is None or not masks[a].any() or not masks[b].any():
                continue
            overlap = float((masks[a] & masks[b]).sum()) / max(1, min(int(masks[a].sum()), int(masks[b].sum())))
            if overlap > SAME_PERSON_IOU:
                na, nb = (masked.sam_text(people[i][0]) for i in (a, b))
                raise PassError(f"{na!r} and {nb!r} select the same person on this clip ({overlap:.0%} of the smaller mask overlaps). "
                                "Describe what differs (what they wear or sit on, where they are) instead of 'person'.")


def unchanged_people(source: Path, rendered: Path, masks: list[Any], people: list[tuple[dict[str, Any], dict[str, Any]]]) -> list[str]:
    """People whose first-frame mask region is (almost) identical in the render and in the clip it was cut from: the swap did not
    take for them (a tiny, dark or smeared subject). Compared on the first 12 frames the render has."""
    import cv2
    import numpy as np
    cs, cr = cv2.VideoCapture(str(source)), cv2.VideoCapture(str(rendered))
    diffs = [[] for _ in masks]
    for _ in range(12):
        ok1, a = cs.read()
        ok2, b = cr.read()
        if not (ok1 and ok2):
            break
        b = cv2.resize(b, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_AREA)
        d = np.abs(a.astype(np.float32) - b.astype(np.float32)).mean(axis=2)
        for i, m in enumerate(masks):
            if m is None or not m.any():
                continue
            mm = cv2.resize(m.astype(np.uint8), (a.shape[1], a.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
            if mm.any():
                diffs[i].append(float(d[mm].mean()))
    cs.release()
    cr.release()
    out = []
    for i, ds in enumerate(diffs):
        if ds and max(ds) < UNCHANGED_DIFF:
            out.append(f"{people[i][1].get('name') or 'Person'} ({masked.sam_text(people[i][0])})")
    return out


def follow_origins(masks: Any, crop: dict[str, Any], size: tuple[int, int]) -> list[tuple[int, int]]:
    """Top-left corner of the fixed-size crop window on every frame, centred on the tracked person's mask (frames without a mask take the
    nearest frame that has one), smoothed over 7 frames and kept inside the picture."""
    import numpy as np
    n = len(masks)
    c = np.full((n, 2), np.nan)
    for i, m in enumerate(masks):
        ys, xs = np.nonzero(m)
        if len(xs):
            c[i] = ((xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2)  # the box centre, not the centroid: a big body under a small head pulls the centroid down
    have = ~np.isnan(c[:, 0])
    if not have.any():
        raise PassError("the tracker found nobody to follow")
    idx = np.arange(n)
    for a in (0, 1):
        c[:, a] = np.interp(idx, idx[have], c[have, a])
    pad = np.pad(c, ((3, 3), (0, 0)), mode="edge")
    c = np.stack([np.convolve(pad[:, a], np.ones(7) / 7, mode="valid") for a in (0, 1)], axis=1)
    W, H = size
    out = []
    for cx, cy in c:
        x = int(round(min(max(cx - crop["w"] / 2, 0), W - crop["w"])) // 2 * 2)
        y = int(round(min(max(cy - crop["h"] / 2, 0), H - crop["h"])) // 2 * 2)
        out.append((x, y))
    return out


def crop_clip_follow(src: Path, dest: Path, crop: dict[str, Any], origins: list[tuple[int, int]], first: int = 0) -> None:
    """Like crop_clip, but the window moves with the person (one origin per frame). Starts at frame `first` of the scene clip: SAM picks the
    person on the FIRST frame, so the clip must begin where they are clearly visible."""
    import cv2
    z = crop["zoom"]
    cap = cv2.VideoCapture(str(src))
    cap.set(cv2.CAP_PROP_POS_FRAMES, first)
    cmd = [scenes.ffmpeg_exe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{crop['w'] * z}x{crop['h'] * z}", "-r", "24",
           "-i", "-", "-an", "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv420p", str(dest)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for k in range(first, len(origins)):
            ok, f = cap.read()
            if not ok:
                break
            x, y = origins[k]
            proc.stdin.write(cv2.resize(f[y:y + crop["h"], x:x + crop["w"]], (crop["w"] * z, crop["h"] * z), interpolation=cv2.INTER_LANCZOS4).tobytes())
    finally:
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace")
        proc.wait()
        cap.release()
    if proc.returncode != 0:
        raise PassError(f"cropping failed: {err[-300:]}")


def crop_masks_follow(masks: Any, origins: list[tuple[int, int]], crop: dict[str, Any], first: int = 0) -> Any:
    """The tracked masks cut with the same moving window as the video and enlarged the same way: bool [frames - first, h*zoom, w*zoom]."""
    import cv2
    import numpy as np
    z = crop["zoom"]
    out = []
    for k in range(first, len(origins)):
        x, y = origins[k]
        m = masks[k][y:y + crop["h"], x:x + crop["w"]].astype(np.uint8) * 255
        out.append(cv2.resize(m, (crop["w"] * z, crop["h"] * z), interpolation=cv2.INTER_LINEAR) > 127)
    return np.stack(out)


def crop_clip(src: Path, dest: Path, crop: dict[str, Any]) -> None:
    """The crop box of the scene clip, enlarged `zoom` times (Lanczos), no sound: the swap runs on this."""
    z = crop["zoom"]
    r = subprocess.run([scenes.ffmpeg_exe(), "-v", "error", "-y", "-i", str(src), "-vf",
                        f"crop={crop['w']}:{crop['h']}:{crop['x']}:{crop['y']},scale={crop['w'] * z}:{crop['h'] * z}:flags=lanczos",
                        "-an", "-r", "24", "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv420p", str(dest)], capture_output=True, text=True)
    if r.returncode != 0:
        raise PassError(f"cropping failed: {r.stderr[-300:]}")


def paste_back(full: Path, enlarged: Path, rendered: Path, crop: dict[str, Any], dest: Path,
               origins: list[tuple[int, int]] | None = None, first: int = 0) -> None:
    """Shrinks the render to the box and pastes it over the scene clip ONLY where it differs from the enlarged crop (diff > 22, opened,
    dilated 9 px, blurred 6 px): what the swap copied unchanged stays the original pixels. Same size and frames as the scene clip."""
    import cv2
    import numpy as np
    cap_f, cap_e, cap_r = (cv2.VideoCapture(str(x)) for x in (full, enlarged, rendered))
    w, h = int(cap_f.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap_f.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cw, ch = crop["w"], crop["h"]
    cx, cy = crop.get("x", 0), crop.get("y", 0)
    k = -1
    cmd = [scenes.ffmpeg_exe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", "24", "-i", "-",
           "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(dest)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        while True:
            ok, f = cap_f.read()
            if not ok:
                break
            k += 1
            if k < first:  # before the swapped part: the original frame
                proc.stdin.write(f.tobytes())
                continue
            ok2, e = cap_e.read()
            ok3, s = cap_r.read()
            if not ok2:
                proc.stdin.write(f.tobytes())
                continue
            if origins:
                cx, cy = origins[min(k, len(origins) - 1)]
            if ok3:
                s = cv2.resize(s, (e.shape[1], e.shape[0]), interpolation=cv2.INTER_AREA).astype(np.float32)
                m = (np.abs(s - e.astype(np.float32)).mean(axis=2) > 22).astype(np.uint8)
                m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
                m = cv2.GaussianBlur(cv2.dilate(m, np.ones((9, 9), np.uint8)).astype(np.float32), (0, 0), 6)
                m = cv2.resize(m, (cw, ch), interpolation=cv2.INTER_AREA)[..., None]
                small = cv2.resize(s, (cw, ch), interpolation=cv2.INTER_AREA)
                region = f[cy:cy + ch, cx:cx + cw].astype(np.float32)
                f[cy:cy + ch, cx:cx + cw] = (region * (1 - m) + small * m).clip(0, 255).astype(np.uint8)
            proc.stdin.write(f.tobytes())
    finally:
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace")
        proc.wait()
        for c in (cap_f, cap_e, cap_r):
            c.release()
    if proc.returncode != 0:
        raise PassError(f"pasting the render back failed: {err[-300:]}")


def _render_pass(project: dict[str, Any], pass_: dict[str, Any], client: Any, *, paths: dict[str, Any],
                 people: list[tuple[dict[str, Any], dict[str, Any]]] | None = None, base: Path | None = None, crop: dict[str, Any] | None = None,
                 seed_spec: dict[str, Any] | None = None, prompt: str | None = None, allow_auto: bool = True) -> dict[str, Any]:
    """One Relay render (swap/masked.py) of `people` (default: everyone in the scene) on `base` (default: the scene clip); the scene is one
    chunk. `crop`/`seed_spec` come from the caller for a subtask (a following crop around one small person)."""
    t0 = time.time()
    scene = _find(project["scenes"], "index", pass_["scene_index"])
    chunk = _find(scene["chunks"], "index", pass_["chunk_index"])
    if people is None:
        try:
            people = masked.pass_people(project, scene)
        except masked.MaskedError as exc:
            raise PassError(str(exc)) from exc
    prompt_text = prompt or pass_["prompt"]
    out_dir = Path(paths["dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex[:8]
    raw_path = out_dir / f"{pass_['id']}_{run_id}_raw.mp4"
    output_path = out_dir / f"{pass_['id']}_{run_id}.mp4"
    source = out_dir / f"{pass_['id']}_src.mp4"
    if base is not None:
        source = Path(base)
        frames = scenes.count_frames(str(source))
    else:
        frames = masked.extract_scene_clip(project, scene, source)
    crop = crop or scene.get("crop")
    if not crop and allow_auto and len(people) == 1 and not masked.is_external(people[0][0]):
        # nobody asked for a crop: if this scene's only person is small, render them larger by itself (swap/runner.auto_crop)
        try:
            seed_spec = auto_seed(project, scene, people[0][0], source, frames, client, out_dir, pass_["id"][:8], tries=4)
        except PassError:
            seed_spec = None
        if seed_spec and seed_spec["height"] < SMALL_PX:
            crop = auto_crop(seed_spec["height"], (project["source"]["width"], project["source"]["height"]))
        else:
            seed_spec = None
    origins = None
    start = 0
    follow_mask = None
    if crop:
        full_source = source
        source = out_dir / f"{pass_['id']}_crop_src.mp4"
        if crop.get("follow"):  # the window follows the first person with a manual track (swap/track.py)
            leader = next((person for person, _ in people if masked.is_external(person)), None)
            if leader is not None:
                client.free()
                spec = leader["track"]
            elif seed_spec:  # found while deciding whether the crop is needed
                spec = seed_spec
                client.free()
            else:  # nobody has a hand-drawn box: find the person automatically (first frame SAM sees them on)
                spec = auto_seed(project, scene, people[0][0], full_source, frames, client, out_dir, pass_["id"][:8])
                client.free()  # the tracker needs the GPU
            fps_src = float(project["source"]["fps"])
            seed_f = track.clip_frame(spec["frame"], scene["start_frame_src"], fps_src, frames)
            try:
                masks = track.track_masks(full_source, seed_f, spec["box"], ref_size=(project["source"]["width"], project["source"]["height"]),
                                          model=spec.get("model") or track.DEFAULT_MODEL)
            except track.TrackError as exc:
                raise PassError(str(exc)) from exc
            if spec.get("until") is not None:
                masks = track.cut_after(masks, track.clip_frame(spec["until"], scene["start_frame_src"], fps_src, frames))
            origins = follow_origins(masks, crop, (masks.shape[2], masks.shape[1]))
            start = min(seed_f, max(0, frames - 5))  # the swap begins where the person is first clearly seen
            crop_clip_follow(full_source, source, crop, origins, first=start)
            if leader is not None:
                # the tracked mask itself drives the swap on the crop (it persists where SAM 3.1's text search loses a small, blurred person)
                cm = crop_masks_follow(masks, origins, crop, start)
                if cm.any():
                    mask_dest = out_dir / f"{pass_['id']}_cropmask.mp4"
                    try:
                        track.write_mask_video(cm, mask_dest, scenes.ffmpeg_exe())
                    except track.TrackError as exc:
                        raise PassError(str(exc)) from exc
                    follow_mask = (client.upload(str(mask_dest)), int(spec.get("expand_px") or masked.EXTERNAL_EXPAND_PX))
            people = [({**person, "track": None}, cast) for person, cast in people]  # the swap finds them by text on the enlarged crop
        else:
            if any(masked.is_external(person) for person, _ in people):
                raise PassError("a scene rendered larger (crop) cannot use a manual mask: remove one of the two")
            crop_clip(full_source, source, crop)
    check_masks: list[Any] = []
    if not follow_mask:
        check_masks = first_frame_masks(client, source, people, pass_["id"][:8])
        check_distinct(check_masks, people)
    video_name = client.upload(str(source))
    if any(masked.is_external(person) for person, _ in people):
        client.free()  # the tracker needs the GPU; ComfyUI loads its models again for the render
    entries = []
    for i, (person, cast) in enumerate(people):
        entry = {"image_name": client.upload(cast["image_path"]), "sam_text": masked.sam_text(person),
                 "select": person.get("select") or "largest", "index": person.get("index") or 0}
        if person.get("expand_px") and not masked.is_external(person):
            entry["expand_px"] = person["expand_px"]  # a SAM person's own redraw margin (the template's is 64 px)
        if masked.is_external(person):
            entry["mask_video"], entry["expand_px"] = _external_mask(project, scene, person, source, frames, out_dir, pass_["id"], i, client)
        elif follow_mask and i == 0:
            entry["mask_video"], entry["expand_px"] = follow_mask
        entries.append(entry)
    seed = int(pass_.get("seed") or project["settings"]["seed"])
    g = masked.build_graph(video_name=video_name, people=entries, prompt=prompt_text, quality=pass_["quality"], seed=seed,
                           prefix=f"h3studio/swap_{pass_['id'][:8]}", ref_image_size=project["settings"].get("ref_image_size", "match"),
                           turbo=project["settings"].get("turbo", True) is not False, steps=project["settings"].get("steps"),
                           unet=project["settings"].get("unet") or graph.UNET)
    prompt_id = client.queue(g)
    f = _saved_file(client.wait(prompt_id), masked.SAVE_NODE)
    raw_path.write_bytes(client.view(f["filename"], f.get("subfolder", ""), f.get("type", "output")))
    luma = mean_luma(str(raw_path))
    if luma < BLACK_LUMA:
        raise PassError(f"black output (mean luma {luma:.1f})")
    unchanged: list[str] = []
    if check_masks:
        unchanged = unchanged_people(source, raw_path, check_masks, people)
    if crop:
        pasted = out_dir / f"{pass_['id']}_{run_id}_pasted.mp4"
        paste_back(full_source, source, raw_path, crop, pasted, origins, start)
        raw_path = pasted
    rendered = scenes.count_frames(str(raw_path))
    keep = min(frames, chunk["frames_24"], rendered)
    try:
        scenes.cut_frames(str(raw_path), str(output_path), 0, keep)
    except RuntimeError as exc:
        raise PassError(f"trimming failed: {exc}") from exc
    import cv2
    cap = cv2.VideoCapture(str(raw_path))
    width, height = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()
    return {"run_id": run_id, "output_path": str(output_path), "raw_path": str(raw_path), "mean_luma": round(luma, 1),
            "seconds": round(time.time() - t0, 1), "raw_frames": rendered, "lead_used": 0, "quality": pass_["quality"], "width": width,
            "height": height, "seed": seed, "prompt": prompt_text, "extra_loras": [], "control": None, "crop": crop, "unchanged": unchanged}


def box_iou(a: list[float], b: list[float]) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


PLAN_SEED_STEP = 12  # the planner looks for each person every 12 frames over the whole scene
GROUP_MAX_ZOOM = 3  # people sharing one window: the zoom that worked by hand for two small people (window 480x280)
GROUP_FIT = 0.8  # the people's boxes together may fill this much of the window


def group_crop(specs: list[dict[str, Any]], size: tuple[int, int]) -> dict[str, Any] | None:
    """One following window for several small people, or None when they do not fit together: the biggest zoom (<= GROUP_MAX_ZOOM, and what
    the smallest person needs) at which the union of their boxes fits inside the window."""
    x1, y1 = min(sp["box"][0] for sp in specs), min(sp["box"][1] for sp in specs)
    x2, y2 = max(sp["box"][2] for sp in specs), max(sp["box"][3] for sp in specs)
    want = auto_crop(min(sp["height"] for sp in specs), size)["zoom"]
    if len(specs) == 1:  # one person alone: the zoom they need, no group cap
        return auto_crop(specs[0]["height"], size)
    for zoom in range(min(want, GROUP_MAX_ZOOM), 1, -1):
        crop = auto_crop(TARGET_PX / zoom, size)
        if crop["zoom"] == zoom and (x2 - x1) <= GROUP_FIT * crop["w"] and (y2 - y1) <= GROUP_FIT * crop["h"]:
            return crop
    return None


def plan_subtasks(project: dict[str, Any], scene: dict[str, Any], people: list[tuple[dict[str, Any], dict[str, Any]]], source: Path, frames: int,
                  client: Any, out_dir: Path, tag: str) -> tuple[list[list[tuple[int, dict[str, Any]]]], list[int]] | None:
    """For a scene with several text-selected people and no crop of its own: finds each person on the scene (their own text, first frame SAM
    sees them on) and splits them into the SMALL ones (shorter than SMALL_PX source px: each gets its own enlarged following-crop pass) and
    the rest (one normal pass). None when nobody is small (a single normal pass is right). Fails early if two people pick the same person."""
    if len(people) < 2 or any(masked.is_external(person) for person, _ in people):
        return None
    # no first-frame same-person check here: a person who is not on the scene's first frame (a blur) is found later by auto_seed, and the
    # first frame can show the same blob for every text. The seeds themselves are compared below.
    smalls: list[tuple[int, dict[str, Any]]] = []
    rest: list[int] = []
    n_scan = -(-frames // PLAN_SEED_STEP)
    specs: dict[int, dict[str, Any] | None] = {}
    for i, (person, _) in enumerate(people):
        try:
            specs[i] = auto_seed(project, scene, person, source, frames, client, out_dir, f"{tag}p{i}", tries=n_scan, step=PLAN_SEED_STEP, confirm=True)
        except PassError:
            specs[i] = None  # not found: leave it to the normal pass (it will say so if SAM cannot find them)
    for i in range(len(people)):  # two texts that found the same thing: the earlier person keeps it, the other looks for the next-best one
        for j in range(i):
            a, b = specs.get(i), specs.get(j)
            if a and b and a["frame"] == b["frame"] and box_iou(a["box"], b["box"]) > 0.5:
                try:
                    specs[i] = auto_seed(project, scene, people[i][0], source, frames, client, out_dir, f"{tag}p{i}r", tries=n_scan,
                                         step=PLAN_SEED_STEP, confirm=True, avoid=[b["box"]])
                except PassError:
                    specs[i] = None  # no second person to look at: leave both to the normal pass, whose own first-frame check says so if they truly collide
    for i in range(len(people)):
        spec = specs.get(i)
        if spec is None or spec["height"] >= SMALL_PX:
            rest.append(i)
        else:
            smalls.append((i, spec))
    if not smalls:
        return None
    size = (project["source"]["width"], project["source"]["height"])
    groups: list[list[tuple[int, dict[str, Any]]]] = []  # small people close together share ONE window (and one pass); the rest get their own
    for item in smalls:
        for g in groups:
            if group_crop([sp for _, sp in g] + [item[1]], size):
                g.append(item)
                break
        else:
            groups.append([item])
    return groups, rest


def run_masked_pass(project: dict[str, Any], pass_: dict[str, Any], client: Any, *, paths: dict[str, Any]) -> dict[str, Any]:
    """Every replaced person of one scene. Normally one Relay render. When the scene has several people and some are small (and the scene has
    no crop of its own) the small ones are rendered one at a time, each enlarged on a window that follows them and pasted back, and the
    others in one normal pass on top: subtasks, chained through the pasted clip."""
    scene = _find(project["scenes"], "index", pass_["scene_index"])
    try:
        people = masked.pass_people(project, scene)
    except masked.MaskedError as exc:
        raise PassError(str(exc)) from exc
    plan = None
    out_dir = Path(paths["dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    overlay = scene.get("overlay")
    if overlay and overlay.get("cast_ids"):
        return run_overlay_pass(project, pass_, client, paths=paths, scene=scene, people=people, overlay=overlay)
    base_clip = out_dir / f"{pass_['id']}_plan_src.mp4"
    if not scene.get("crop") and len(people) > 1 and not any(masked.is_external(person) for person, _ in people):
        n = masked.extract_scene_clip(project, scene, base_clip)
        plan = plan_subtasks(project, scene, people, base_clip, n, client, out_dir, pass_["id"][:8])
    if plan is None:
        return _render_pass(project, pass_, client, paths=paths, people=people)
    groups, rest = plan
    size = (project["source"]["width"], project["source"]["height"])
    base: Path = base_clip
    done: list[dict[str, Any]] = []
    unchanged: list[str] = []
    result: dict[str, Any] = {}
    for k, g in enumerate(groups):
        sub = {**pass_, "id": f"{pass_['id']}s{k}"}
        client.free()
        members = [people[i] for i, _ in g]
        # the scene's background text describes everybody in it: it only goes into a pass that renders all of them
        background = scene.get("background_text", "") if len(members) == len(people) else ""
        result = _render_pass(project, sub, client, paths=paths, people=members, base=base, crop=group_crop([sp for _, sp in g], size) or auto_crop(g[0][1]["height"], size),
                              seed_spec=g[0][1], prompt=masked.build_prompt(members, background), allow_auto=False)
        base = Path(result["raw_path"])
        unchanged += result.get("unchanged") or []
        done.append({"person": ", ".join(masked.sam_text(p) for p, _ in members), "crop": result.get("crop"), "seconds": result.get("seconds")})
    if rest:
        group = [people[i] for i in rest]
        result = _render_pass(project, pass_, client, paths=paths, people=group, base=base, allow_auto=False,
                              prompt=masked.build_prompt(group, ""))
        unchanged += result.get("unchanged") or []
        done.append({"person": ", ".join(masked.sam_text(p) for p, _ in group), "crop": None, "seconds": result.get("seconds")})
    result["unchanged"] = unchanged
    result["subtasks"] = done
    return result


def scale_to(src: Path, dest: Path, width: int, height: int) -> None:
    """The first pass's render (the swap's own size) at the source's size, so a following window in source pixels fits it."""
    r = subprocess.run([scenes.ffmpeg_exe(), "-y", "-v", "error", "-i", str(src), "-vf", f"scale={width}:{height}:flags=lanczos", "-an",
                        "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(dest)], capture_output=True, text=True)
    if r.returncode != 0 or not dest.exists():
        raise PassError(f"scaling the first pass failed: {r.stderr[-300:]}")


def run_overlay_pass(project: dict[str, Any], pass_: dict[str, Any], client: Any, *, paths: dict[str, Any], scene: dict[str, Any],
                     people: list[tuple[dict[str, Any], dict[str, Any]]], overlay: dict[str, Any]) -> dict[str, Any]:
    """Two renders chained: everybody except the overlay people (with their manual masks, no crop), then the overlay people on top of that
    result with their own enlarged following window (their manual box seeds the window and the mask; swap/runner._render_pass)."""
    out_dir = Path(paths["dir"])
    ids = set(overlay["cast_ids"])
    main = [pc for pc in people if pc[0].get("cast_id") not in ids]
    extra = [pc for pc in people if pc[0].get("cast_id") in ids]
    if not extra:
        raise PassError("the second pass has nobody in it: its cast ids are not in this scene")
    background = scene.get("background_text", "")
    result: dict[str, Any] = {}
    base: Path | None = None
    unchanged: list[str] = []
    if main:
        sub = {**pass_, "id": f"{pass_['id']}m"}
        result = _render_pass(project, sub, client, paths=paths, people=main, prompt=masked.build_prompt(main, background), allow_auto=False)
        unchanged += result.get("unchanged") or []
        base = out_dir / f"{pass_['id']}_first_full.mp4"
        scale_to(Path(result["output_path"]), base, int(project["source"]["width"]), int(project["source"]["height"]))
        client.free()
    result2 = _render_pass(project, pass_, client, paths=paths, people=extra, base=base, crop=overlay["crop"], allow_auto=False,
                           prompt=masked.build_prompt(extra, background if not main else ""))
    unchanged += result2.get("unchanged") or []
    result2["unchanged"] = unchanged
    result2["subtasks"] = [{"person": ", ".join(masked.sam_text(p) for p, _ in grp), "crop": crop, "seconds": r.get("seconds")}
                           for grp, crop, r in ((main, None, result), (extra, overlay["crop"], result2)) if grp]
    return result2


def run_pass(project: dict[str, Any], pass_: dict[str, Any], client: Any, *, paths: dict[str, Any]) -> dict[str, Any]:
    if pass_.get("method") == "masked":
        return run_masked_pass(project, pass_, client, paths=paths)
    t0 = time.time()
    scene = _find(project["scenes"], "index", pass_["scene_index"])
    chunk = _find(scene["chunks"], "index", pass_["chunk_index"])
    person = _find(scene["people"], "id", pass_["person_id"])
    entry = _find(project["cast"], "id", person["cast_id"])
    out_dir = Path(paths["dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex[:8]  # every run keeps its own files: re-runs no longer overwrite earlier results
    raw_path = out_dir / f"{pass_['id']}_{run_id}_raw.mp4"
    output_path = out_dir / f"{pass_['id']}_{run_id}.mp4"

    lead_used = 0
    length = chunk["padded_frames"]
    if pass_["order"] == 0:
        source = out_dir / f"{pass_['id']}_src.mp4"
        lead = int(pass_.get("lead_frames") or 0)
        length = scenes.render_length(lead + chunk["frames_24"]) if lead else chunk["padded_frames"]
        lead_used = scenes.extract_segment(project["source"]["path"], str(source), scene["start_frame_src"], scene["end_frame_src"],
                                           float(project["source"]["fps"]), chunk["start"], chunk["end"], length, extend=True, lead=lead)
    else:
        prev = next((p for p in project["passes"] if p["scene_index"] == pass_["scene_index"]
                     and p["chunk_index"] == pass_["chunk_index"] and p["order"] == pass_["order"] - 1), None)
        if prev is None or prev.get("status") != "done" or not prev.get("raw_path"):
            raise PassError("the previous pass of this scene is not done yet")
        source = Path(prev["raw_path"])
        lead_used = int(prev.get("lead_used") or 0)  # the previous pass's render carries the same lead-in
        length = int(prev.get("raw_frames") or 0) + lead_used or chunk["padded_frames"]

    video_name = client.upload(str(source))
    image_name = client.upload(entry["image_path"])
    control = None
    if pass_.get("control"):
        edges = out_dir / f"{pass_['id']}_{run_id}_edges.mp4"
        scenes.make_edge_video(str(source), str(edges))
        control = {"patch": graph.CONTROL_PATCH, "strength": pass_["control"].get("strength", 0.5), "video": client.upload(str(edges))}
    g = graph.build_graph(video_name=video_name, image_name=image_name, prompt=pass_["prompt"],
                          width=pass_.get("width") or project["settings"]["width"], height=pass_.get("height") or project["settings"]["height"],
                          length=length, seed=int(pass_.get("seed") or project["settings"]["seed"]),
                          quality=pass_["quality"], prefix=f"h3studio/swap_{pass_['id'][:8]}",
                          extra_loras=[tuple(x) for x in pass_.get("extra_loras") or []], control=control)
    prompt_id = client.queue(g)
    history = client.wait(prompt_id)
    status = history.get("status") or {}
    if status.get("status_str") != "success":
        messages = [m for m in status.get("messages") or [] if m and m[0] == "execution_error"]
        detail = messages[0][1].get("exception_message") if messages else status.get("status_str")
        raise PassError(f"ComfyUI execution failed: {detail}")
    node = (history.get("outputs") or {}).get(graph.SAVE_NODE) or {}
    files = node.get("images") or node.get("videos") or node.get("gifs") or []
    if not files:
        raise PassError("no SaveVideo output")
    f = files[0]
    raw_path.write_bytes(client.view(f["filename"], f.get("subfolder", ""), f.get("type", "output")))

    luma = mean_luma(str(raw_path))
    if luma < BLACK_LUMA:
        raise PassError(f"black output (mean luma {luma:.1f})")
    try:
        scenes.cut_frames(str(raw_path), str(output_path), lead_used, chunk["frames_24"])
    except RuntimeError as exc:
        raise PassError(f"trimming failed: {exc}") from exc
    return {"run_id": run_id, "output_path": str(output_path), "raw_path": str(raw_path), "mean_luma": round(luma, 1),
            "seconds": round(time.time() - t0, 1), "raw_frames": length - lead_used, "lead_used": lead_used, "quality": pass_["quality"], "width": g["12"]["inputs"]["width"],
            "height": g["12"]["inputs"]["height"], "seed": g["13"]["inputs"]["noise_seed"], "prompt": pass_["prompt"],
            "extra_loras": [list(x) for x in pass_.get("extra_loras") or []], "control": pass_.get("control")}


def make_runner(project_id: str, pass_id: str, *, store_mod: Any, client_factory: Callable[[], Any],
                release_wangp: Callable[[], None], keep_loaded: Callable[[], bool] | None = None) -> Callable[[Path], Path]:
    """keep_loaded: True when the next queued job also runs on ComfyUI; the models then stay loaded. Unloading after every
    pass made each masked scene reload the H3 model and re-apply its LoRAs (~9 min on the first sampling step)."""
    def run(_dest: Path) -> Path:
        project = store_mod.find(project_id)
        pass_ = _find(project["passes"], "id", pass_id)
        if pass_.get("status") == "cancelled":
            raise PassError("cancelled")
        store_mod.update_pass(project_id, pass_id, status="running", error=None, started_at=time.time())
        client = client_factory()
        client.on_progress = lambda info: progress.set(pass_id, info)
        release_wangp()  # free WanGP's VRAM before ComfyUI loads H3
        client.job_started()
        try:
            client.ensure_running()
            paths = {"dir": Path(store_mod.project_dir(project)) / "passes"}
            try:
                result = run_pass(project, pass_, client, paths=paths)
            except Stalled as exc:
                # Interrupting does not help (ComfyUI only checks it between steps); a fresh ComfyUI renders it fine.
                stop = getattr(client, "stop_listening", None)
                if stop:
                    stop()
                if not client.restart():
                    raise Stalled(f"{exc}; ComfyUI was started by hand, so restart it and re-run this scene") from exc
                result = run_pass(project, pass_, client, paths=paths)
        except Exception as exc:  # noqa: BLE001
            current = next((p for p in store_mod.find(project_id)["passes"] if p["id"] == pass_id), {})
            if current.get("status") != "cancelled":  # a user cancel interrupts ComfyUI, which surfaces here as an error
                store_mod.update_pass(project_id, pass_id, status="failed", error=str(exc))
            raise exc if isinstance(exc, PassError) else PassError(str(exc)) from exc
        finally:
            progress.clear(pass_id)
            stop = getattr(client, "stop_listening", None)
            if stop:
                stop()
            try:
                if not (keep_loaded and keep_loaded()):
                    client.free()
            finally:
                client.job_finished()
        entry = {"id": result["run_id"], "created_at": time.time(), **{k: result[k] for k in (
            "quality", "width", "height", "seed", "seconds", "mean_luma", "output_path", "raw_path", "prompt", "extra_loras", "control", "raw_frames", "lead_used")}}
        history = list(next((p for p in store_mod.find(project_id)["passes"] if p["id"] == pass_id), {}).get("history") or []) + [entry]
        store_mod.update_pass(project_id, pass_id, status="done", error=None, history=history, output_path=result["output_path"],
                              raw_path=result["raw_path"], mean_luma=result["mean_luma"], seconds=result["seconds"],
                              raw_frames=result.get("raw_frames"), lead_used=result.get("lead_used", 0), trim_frames=None)
        return Path(result["output_path"])

    return run
