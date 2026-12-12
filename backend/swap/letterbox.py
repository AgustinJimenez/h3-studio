"""Black bars around the picture (a 16:9 clip inside a 9:16 file, a pillar-boxed phone video).

Reposted reels are often a 1080x1920 file whose picture is a band in the middle. Everything downstream (scene detection, SAM, the Relay
render size, the 1080p finish) would work on a mostly black frame, so the bars are cropped off when the video is uploaded (the original
file is kept next to the cropped one).
"""

from __future__ import annotations

import re
import subprocess
from collections import Counter
from pathlib import Path

from . import scenes

MIN_SAVING = 0.08  # do nothing unless the crop removes at least this share of the frame
CROP_RE = re.compile(r"crop=(\d+):(\d+):(\d+):(\d+)")


def detect(path: str) -> list[int] | None:
    """[w, h, x, y] of the picture inside the file, or None when there are no (worthwhile) bars."""
    r = subprocess.run([scenes.ffmpeg_exe(), "-v", "info", "-i", str(path), "-vf", "fps=3,cropdetect=24:2:0", "-f", "null", "-"],
                       capture_output=True, text=True)
    found = Counter(m.groups() for m in CROP_RE.finditer(r.stderr))
    if not found:
        return None
    w, h, x, y = (int(v) for v in found.most_common(1)[0][0])
    info = subprocess.run([scenes.ffmpeg_exe(), "-i", str(path)], capture_output=True, text=True).stderr
    m = re.search(r", (\d{2,5})x(\d{2,5})[ ,\[]", info)
    if not m:
        return None
    fw, fh = int(m.group(1)), int(m.group(2))
    if w <= 0 or h <= 0 or (w * h) > (1 - MIN_SAVING) * fw * fh:
        return None
    return [w - (w % 2), h - (h % 2), x, y]


def crop(src: str, dest: Path, box: list[int]) -> Path:
    """The picture area as its own file (audio kept, near-lossless so the later renders start from the original quality)."""
    w, h, x, y = box
    r = subprocess.run([scenes.ffmpeg_exe(), "-v", "error", "-y", "-i", str(src), "-vf", f"crop={w}:{h}:{x}:{y}", "-map", "0:v:0", "-map", "0:a?",
                        "-c:v", "libx264", "-crf", "12", "-preset", "medium", "-pix_fmt", "yuv420p", "-c:a", "copy", str(dest)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"cropping the black bars failed: {r.stderr[-300:]}")
    return dest
