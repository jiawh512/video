"""自动体检（渲完就跑）：黑屏 / 冻结 / 构图是否跟住 / 推拉幅度 / 音画对齐 / 跨镜人像一致性。

    python -m film qc 201 1-4
    python -m film qc 1 all

YuNet 使用 CPU。
"""
import os, json
import math
from pathlib import Path
import subprocess
import sys

import numpy as np
from PIL import Image

from ..common import paths
from .artifacts import detect
from ..stage2_prompts import storyboard

def stream_timing(video):
    """Return (start, duration) for the first muxed video and audio streams."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "stream=codec_type,start_time,duration", "-of", "json", video],
            capture_output=True, text=True, check=True, timeout=30,
        )
        streams = json.loads(result.stdout)["streams"]
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        streams = []
    timing = {}
    for stream in streams:
        kind = stream.get("codec_type")
        if kind not in ("video", "audio") or kind in timing:
            continue
        try:
            start, duration = float(stream["start_time"]), float(stream["duration"])
            if math.isfinite(start) and math.isfinite(duration) and duration > 0:
                timing[kind] = (start, duration)
        except (KeyError, TypeError, ValueError):
            pass
    return timing.get("video", (None, 0.0)), timing.get("audio", (None, 0.0))


def grab(video, t, size=(480, 274)):
    p = video + f".qc_{t}.png"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(t), "-i", video,
                    "-frames:v", "1", p], timeout=60)
    if not os.path.exists(p):
        return None
    a = np.asarray(Image.open(p).convert("L").resize(size), dtype=np.float32)
    os.remove(p)
    return a


def ncc(a, b):
    a = a - a.mean()
    b = b - b.mean()
    d = (np.linalg.norm(a) * np.linalg.norm(b))
    return float((a * b).sum() / d) if d else 0.0


def zoom_ratio(first, last):
    """估推拉：把末帧按不同比例裁中心再放大，找与首帧最像的那个比例。"""
    h, w = first.shape
    best, best_r = -1.0, 1.0
    for r in [i/100 for i in range(65, 146, 5)]:
        ch, cw = int(h * min(r,1/r)), int(w * min(r,1/r))
        y0, x0 = (h - ch) // 2, (w - cw) // 2
        crop = (last if r <= 1 else first)[y0:y0 + ch, x0:x0 + cw]
        crop = np.asarray(Image.fromarray(crop.astype(np.uint8)).resize((w, h)), dtype=np.float32)
        s = ncc(first if r <= 1 else last, crop)
        if s > best:
            best, best_r = s, float(r)
    # r<1 说明末帧内容更"远"（拉），r>1 说明更"近"（推）
    return best_r, best


def motion_mean(video):
    """逐帧差分均值：真正衡量"画面动没动"。"""
    import re
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "info", "-i", video,
                        "-vf", "scale=320:183,tblend=all_mode=difference,"
                               "signalstats,metadata=print",
                        "-an", "-f", "null", "-"],
                       capture_output=True, encoding="utf-8", errors="replace", timeout=180)
    v = [float(x) for x in re.findall(r"signalstats\.YAVG=([\d.]+)", r.stderr or "")]
    return round(sum(v) / len(v), 2) if v else 0.0


def center_hist(img, bins=24):
    """取画面中心 45% 区域做灰度直方图（近似"人像区"）。"""
    h, w = img.shape
    ch, cw = int(h * 0.45), int(w * 0.45)
    y0, x0 = (h - ch) // 2, (w - cw) // 2
    patch = img[y0:y0 + ch, x0:x0 + cw]
    hist, _ = np.histogram(patch, bins=bins, range=(0, 255))
    hist = hist.astype(np.float32)
    n = np.linalg.norm(hist)
    return hist / n if n else hist


def hist_corr(a, b):
    return float((a * b).sum())


def main(argv) -> int:
    if not argv:
        print("用法: python -m film qc <章节> <all|1-4|1,3>")
        return 2
    chapter = int(argv[0])
    sel = argv[1] if len(argv) > 1 else "all"
    data, _ = storyboard.load(chapter)
    shots = {int(s["idx"]): s for s in data["shots"]}
    if sel == "all":
        idxs = sorted(shots)
    else:
        idxs = []
        for part in sel.split(","):
            if "-" in part:
                a, b = part.split("-")
                idxs.extend(range(int(a), int(b) + 1))
            else:
                idxs.append(int(part))

    report = Path(paths.CHAPTER_OUT[chapter]) / "qc_latest.json"
    if sel == "all":
        report.unlink(missing_ok=True)
    rows = []
    for i in idxs:
        v = paths.shot_temp(chapter, i, ".mp4")
        a = paths.shot_temp(chapter, i, ".mp3")
        g = paths.shot_temp(chapter, i, "_guide.png")
        if not os.path.exists(v):
            rows.append({"idx": i, "miss": True})
            continue
        (vs, vd), (ats, ad) = stream_timing(v)
        f0 = grab(v, 0.25)
        fl = grab(v, max(0.2, vd - 0.30))
        r = {"idx": i, "dur": vd, "adur": ad, "vstart": vs, "astart": ats, "miss": False}
        if f0 is not None:
            r["luma"] = float(f0.mean())
        r["motion"] = motion_mean(v)
        if f0 is not None and fl is not None:
            r["zoom"], r["zoom_score"] = zoom_ratio(f0, fl)
        try:
            from .people import inspect_video
            people, _ = inspect_video(v, shots[i])
            r["people"] = people["status"]
            r["counts"] = people["counts"]
            r["head"] = people["head"]
        except Exception as exc:
            print(f"S{i} 人数检测失败 {exc}")
        r["stamp"] = Path(v).stat().st_mtime_ns
        r["audio_stamp"] = Path(a).stat().st_mtime_ns if Path(a).exists() else None
        r["shot"] = shots[i]
        r["expected"] = shots[i].get("expected_zoom")
        # 首帧引导默认关闭时，构图相似度无意义（对比的是历史图）
        if f0 is not None and os.path.exists(g) and os.environ.get("FILM_USE_GUIDE") == "1":
            gi = np.asarray(Image.open(g).convert("L").resize((f0.shape[1], f0.shape[0])),
                            dtype=np.float32)
            r["guide"] = round(ncc(f0, gi), 3)
        try:
            r["artifact"] = detect(v)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(f"S{i} 伪影检测失败 {exc}")
        try:
            from .background import compare
            shot = shots[i]
            key = shot.get("location_id") or shot["location"]
            base = min(j for j, item in shots.items()
                       if (item.get("location_id") or item.get("location")) == key)
            result = compare(v, shot, paths.shot_temp(chapter, base, ".mp4"))
            r["background"] = result if isinstance(result,str) else result[2]
            if isinstance(result, str):
                print(f"S{i} 背景 {result}")
            else:
                print(f"S{i} 背景 {result[2]} 定场 {result[0]:.3f} 基准 S{base} {result[1]:.3f}")
        except Exception as exc:
            print(f"S{i} 背景 SKIP {exc}")
        rows.append(r)

    # 跨镜人像一致性：同场景相邻两镜比中心区直方图
    seq = [r for r in rows if not r.get("miss")]
    prev = None
    for r in seq:
        loc = shots.get(r["idx"], {}).get("location", "")
        if prev is not None and prev[0] == loc:
            v_prev = paths.shot_temp(chapter, prev[1], ".mp4")
            v_cur = paths.shot_temp(chapter, r["idx"], ".mp4")
            a0 = grab(v_prev, 0.6)
            b0 = grab(v_cur, 0.6)
            if a0 is None or b0 is None:
                r["id_error"] = True
            else:
                r["id_sim"] = round(hist_corr(center_hist(a0), center_hist(b0)), 3)
        prev = (loc, r["idx"])

    # 输出
    print(f"\n=== 第 {chapter} 章 · 体检（{len(rows)} 镜）===")
    print(f"{'镜':<4}{'时长':>6}{'音轨':>6}{'Δ':>7}{'亮度':>6}{'动':>6}{'构图':>7}{'推拉':>7}{'像似':>7}  判定")
    bad = 0
    for r in rows:
        if r.get("miss"):
            print(f"S{r['idx']:<3}  缺文件")
            bad += 1
            continue
        flags = []
        art = r.get("artifact")
        detail = "伪影未测"
        if art:
            detail = (f"伪影 {art['score']:.4f} 文字 {art['label']:.4f} "
                      f"彩贴 {art['sticker']:.4f} 发光 {art['glow']:.4f} 蓝块 {art['blue']:.4f} "
                      f"{'警告' if art['hit'] else '通过'}")
        if not art or art["hit"]:
            flags.append("伪影?" if art else "未测")
        if r.get("luma", 99) < 12:
            flags.append("黑屏?")
        if r.get("motion", 99) < 1.0:
            flags.append("太静")
        if r.get("guide") is not None and r["guide"] < 0.55:
            flags.append("构图偏")
        z = r.get("zoom")
        exp = r["expected"]
        ranges = {"push_in": (.95,1.35), "pull_out": (.74,1.05), "none": (.92,1.08), "any": (0, float("inf"))}
        if r.get("head") is not None and r["head"] < .03:
            flags.append("发顶贴边/裁切")
        elif r.get("head") is not None and r["head"] < .10:
            flags.append("发顶留白复核")
        if z is not None and exp in ranges:
            lo, hi = ranges[exp]
            if lo <= z <= hi:
                detail += f" {exp}符合预期"
            else:
                flags.append(f"意外推拉{z:.2f}")
        elif z is not None and (z < 0.90 or z > 1.15):
            flags.append(f"推拉{z:.2f}")
        if r["dur"] and r["adur"]:
            start_delta = r["vstart"] - r["astart"]
            end_delta = start_delta + r["dur"] - r["adur"]
            if max(abs(start_delta), abs(end_delta), abs(r["dur"] - r["adur"])) > 0.06:
                flags.append("音画差")
        if r.get("id_sim") is not None and r["id_sim"] < 0.75:
            flags.append(f"人像变{r['id_sim']:.2f}")
        if r.get("people") != "PASS":
            flags.append("人数" + r.get("people","缺记录"))
        if r.get("background") != "PASS":
            flags.append("背景" + r.get("background","缺记录"))
        if r.get("id_error") or not r["adur"] or not r["dur"] or z is None or not r["motion"]:
            flags.append("硬失败")
        r["flags"] = flags
        if flags:
            bad += 1
        print(f"S{r['idx']:<3}{r['dur']:6.2f}{r['adur']:6.2f}{r['dur']-r['adur']:+7.2f}"
              f"{r.get('luma',0):6.0f}{r.get('motion',0):6.2f}{r.get('guide',0):7.2f}"
              f"{(z if z else 0):7.2f}{(r.get('id_sim') or 0):7.2f}  "
              f"{detail}  {'、'.join(flags) if flags else 'OK'}")
    print(f"\n异常 {bad} / {len(rows)} 镜")
    if sel == "all":
        report.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

