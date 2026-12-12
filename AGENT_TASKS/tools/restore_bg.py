"""Puts the original background back around the swapped people: the render is kept inside the people's (dilated) masks and wherever it
differs strongly from the source; everything else is the source frame."""
import sys, json, shutil, subprocess
from pathlib import Path
import numpy as np, cv2
sys.path.insert(0, r"E:\repo\h3-studio")
from backend.swap import store, masked, track, scenes

def run(project_id, scene_index, boxes, dilate=12, diff_thr=45, out_suffix="_pre_restore"):
    project = store.find(project_id)
    scene = next(s for s in project["scenes"] if s["index"] == scene_index)
    ps = [p for p in project["passes"] if p["scene_index"] == scene_index and p.get("output_path") and p["status"] == "done"]
    p = ps[-1]
    out_path = Path(p["output_path"])
    work = Path(store.project_dir(project)) / "passes" / f"restore_{scene_index}"
    work.mkdir(parents=True, exist_ok=True)
    clip = work / "scene.mp4"
    n = masked.extract_scene_clip(project, scene, clip)
    cap = cv2.VideoCapture(str(clip)); src = []
    while True:
        ok, fr = cap.read()
        if not ok: break
        src.append(fr)
    cap.release()
    H, W = src[0].shape[:2]
    cap = cv2.VideoCapture(str(out_path)); ren = []
    while True:
        ok, fr = cap.read()
        if not ok: break
        ren.append(cv2.resize(fr, (W, H), interpolation=cv2.INTER_LANCZOS4))
    cap.release()
    assert len(ren) == len(src), (len(ren), len(src))
    union = np.zeros((len(src), H, W), bool)
    fps = float(project["source"]["fps"])
    for box_frame, box in boxes:
        seed = track.clip_frame(box_frame, scene["start_frame_src"], fps, len(src))
        m = track.track_masks(clip, seed, box, ref_size=(project["source"]["width"], project["source"]["height"]))
        union |= m[: len(src)]
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * dilate + 1, 2 * dilate + 1))
    frames = []
    for i in range(len(src)):
        pm = cv2.dilate(union[i].astype(np.uint8) * 255, k)
        d = np.abs(ren[i].astype(np.int16) - src[i].astype(np.int16)).mean(axis=2)
        d = cv2.GaussianBlur(d.astype(np.float32), (0, 0), 3)
        strong = ((d > diff_thr).astype(np.uint8)) * 255
        strong = cv2.morphologyEx(strong, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        strong = cv2.dilate(strong, np.ones((9, 9), np.uint8))
        a = np.maximum(pm, strong).astype(np.float32) / 255.0
        a = cv2.GaussianBlur(a, (0, 0), 4)[..., None]
        frames.append((a * ren[i] + (1 - a) * src[i]).astype(np.uint8))
    backup = out_path.with_name(out_path.stem + out_suffix + out_path.suffix)
    if not backup.exists(): shutil.copy2(out_path, backup)
    tmp = work / "restored.mp4"
    enc = subprocess.Popen([scenes.ffmpeg_exe(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", "24", "-i", "-",
                            "-an", "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv420p", str(tmp)], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    for f in frames: enc.stdin.write(f.tobytes())
    enc.stdin.close(); err = enc.stderr.read().decode(); assert enc.wait() == 0, err
    return tmp, backup, out_path

if __name__ == "__main__":
    pid = "13f72b0333e64a4b9d5d9afa95377f1a"
    cfg = json.loads(sys.argv[2])
    tmp, backup, out = run(pid, int(sys.argv[1]), [(b[0], b[1]) for b in cfg], dilate=int(sys.argv[3]) if len(sys.argv) > 3 else 12)
    print("restored ->", tmp, "backup", backup, "target", out)
