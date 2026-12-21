"""Spatial artifact heuristics. See P1_artifacts.md for calibration."""
import subprocess
import numpy as np


def _density(mask, h, w):
    # Integral image, stride 4.
    a = np.pad(mask, ((1, 0), (1, 0))).cumsum(0, dtype=np.int32).cumsum(1, dtype=np.int32)
    return (a[h::4, w::4] - a[:-h:4, w::4] - a[h::4, :-w:4] + a[:-h:4, :-w:4]) / (h*w)


def frame_scores(frame):
    rgb = frame[32:248, 36:444].astype(np.int16)
    r, g, b = rgb.transpose(2, 0, 1)
    hi = np.maximum(np.maximum(r, g), b)
    lo = np.minimum(np.minimum(r, g), b)
    y = (3*r + 6*g + b)//10
    white = (y > 154) & (hi-lo < 60)
    dark = y < 90
    edges = np.zeros_like(white)
    vertical = edges.copy()
    for gap in (2, 3, 4, 5):
        mid = slice(gap, -gap)
        edges[:, mid] |= dark[:, mid] & white[:, :-2*gap] & white[:, 2*gap:]
        vertical[mid] |= dark[mid] & white[:-2*gap] & white[2*gap:]
    label = np.minimum(_density(edges, 24, 40), _density(vertical, 24, 40)) * np.minimum(1, _density(white, 24, 40)/0.3)
    # Colored lettering on pale stickers, surrounded by warm skin tones.
    pale = (y > 130) & (b >= r) & (hi-lo < 85)
    ink = (y < 110) & (b-g > 15)
    enclosed = np.zeros_like(ink)
    for gap in range(2, 10):
        mid = slice(gap, -gap)
        enclosed[:, mid] |= pale[:, :-2*gap] & pale[:, 2*gap:]
        enclosed[mid] |= pale[:-2*gap] & pale[2*gap:]
    ink &= enclosed
    warm = (r-b > 20) & (r-g > 10) & (y > 45)
    sticker = np.minimum(_density(pale, 48, 64), _density(ink, 48, 64)*3)
    sticker *= np.minimum(1, _density(np.pad(warm, 24), 96, 112)/0.40)
    bright = (hi >= 190) & (hi-lo >= 110)
    blue = (b-r > 26) & (b > 195)
    return label.max(), sticker.max(), _density(bright, 24, 32).max(), _density(blue, 32, 48).max()


def detect(video):
    data = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(video), "-an", "-vf",
        "fps=3,scale=480:274", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"
    ], timeout=90)
    frames = np.frombuffer(data, np.uint8).reshape(-1, 274, 480, 3)
    if not len(frames):
        raise ValueError(f"无法取样 {video}")
    values = np.percentile([frame_scores(f) for f in frames], 75, axis=0)
    limits = (0.05, 0.085, 0.035, 0.7)
    score = round(float(max(values / limits)), 4)
    return dict(label=round(float(values[0]), 4), sticker=round(float(values[1]), 4), glow=round(float(values[2]), 4),
                blue=round(float(values[3]), 4), score=score, hit=score >= 1)






