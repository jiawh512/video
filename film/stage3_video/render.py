"""按分镜表渲染：配音 → 参考图组装 → MiniMax H3 出片 → 交给 stage4 合成。

相对旧驱动的改动：
  · 参考图走 assets.pick_ref：按景别挑多视角图，不再永远只喂正面
  · 角色名先归一化，找不到会打印告警而不是静默跳过
  · 出片前先跑 storyboard.check，有阻断错误直接拒绝开工
"""
import os
import random
import sys
import time

from ..common import paths, records
from ..stage2_prompts import assets, compile as comp, storyboard
from ..stage4_finish import assemble

sys.path.insert(0, paths.T2V)
import generate_novel_chapter_video as g  # noqa: E402
from comfyui_api import ComfyUIClient  # noqa: E402


def build_refs(shot, verbose=True):
    refs, notes = [], []
    plate, key = assets.plate_for(shot.get("location", ""), shot.get("location_id") or "")
    if plate:
        refs.append({"path": plate})
        notes.append(f"定场 {os.path.basename(plate)}")
    else:
        notes.append(f"定场 ∅（{key}）")

    for name in (shot.get("characters") or [])[:2]:
        if not assets.needs_ref(name):
            continue
        ref, reason = assets.pick_ref(name, shot.get("shot_size", ""), shot.get("camera_move", ""))
        if ref:
            refs.append({"path": ref})
            notes.append(f"{assets.normalize(name)}·{reason}")
        else:
            notes.append(f"{assets.normalize(name)}·缺图!")
    if verbose:
        print("  [REF] " + " | ".join(notes))
    return refs


_CANON = None


def _canon():
    global _CANON
    if _CANON is None:
        try:
            _CANON = comp.load_canon()
        except Exception:  # noqa: BLE001
            _CANON = {}
    return _CANON


def artifact_score(video):
    """伪影评分（越小越干净）：蓝白块的"分块峰值占比"。

    校准（2026-12-16）：坏帧 blue_peak 0.44-0.50，好帧 0.10-0.31。
    伪影表现为脸上冒出一块高饱和的蓝白块，是全帧占比算不出来的（太小）。
    """
    import subprocess
    import tempfile

    import numpy as np
    from PIL import Image

    scores = []
    for t in (0.8, 1.5, 2.5):
        p = os.path.join(tempfile.gettempdir(), f"_art_{os.getpid()}_{abs(hash(video)) % 9999}.png")
        try:
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(t), "-i", video,
                            "-frames:v", "1", p], timeout=60)
            if not os.path.exists(p):
                continue
            im = Image.open(p).convert("RGB").resize((320, 183))
            a = np.asarray(im, dtype=np.float32) / 255.0
            h, w, _ = a.shape
            c = a[int(h * 0.15):int(h * 0.90), int(w * 0.05):int(w * 0.75)]
            r, g, b = c[..., 0], c[..., 1], c[..., 2]
            blue = (b - r > 0.10) & (b > 0.45)
            hh, ww = blue.shape
            bh, bw = hh // 8, ww // 8
            best = 0.0
            for i in range(8):
                for j in range(8):
                    blk = blue[i * bh:(i + 1) * bh, j * bw:(j + 1) * bw]
                    if blk.size:
                        best = max(best, float(blk.mean()))
            scores.append(best)
        finally:
            if os.path.exists(p):
                os.remove(p)
    return round(sum(scores) / len(scores), 4) if scores else 0.0


def render_shot(client, chapter, shot, steps=0):
    idx = int(shot["idx"])
    audio = paths.shot_temp(chapter, idx, ".mp3")
    raw = paths.shot_temp(chapter, idx, "_raw.mp4")
    seg = paths.shot_temp(chapter, idx, ".mp4")
    os.makedirs(os.path.dirname(audio), exist_ok=True)

    os.environ["FILM_WF_DUMP"] = os.path.join(records.record_dir(chapter), "wf")
    print(f"\n[SHOT {idx}] {shot.get('layer')} / {shot.get('location')} / {shot.get('shot_size')} / {shot.get('camera_move')}")

    if not os.path.exists(audio):
        if not g.generate_narration(shot["narration"], audio):
            print("  [FAIL] 配音失败")
            return None
        g._apply_tempo(audio, paths.NARRATION_SPEED)

    dur = g.get_audio_duration(audio)
    if dur <= 0:
        print("  [FAIL] 音频时长无效")
        return None
    target = max(paths.SHOT_MIN_SEC, min(dur, paths.SHOT_MAX_SEC))
    length = g.round_minimax_h3_length(int(target * paths.FPS))
    print(f"  旁白 {dur:.2f}s → {length} 帧 = {length/24:.2f}s")

    refs = build_refs(shot)
    # —— 参数契约 1：参考图必须齐 ——
    if not refs:
        raise RuntimeError(f"S{idx} 参数不合法：一张参考图都没有")
    if (shot.get("characters") or []) and all((r or {}).get("role", "").startswith("shot") for r in []):
        pass  # 占位，真正的角色校验在编译后做


    # 首帧引导：temp/shot_NNN_guide.png 存在就用它锁构图（不存在则行为不变）
    guide = None
    gp = paths.shot_temp(chapter, idx, "_guide.png")
    # 2026-12-14：默认不用首帧引导（实测会给画面引入"另一张脸"）
    if os.environ.get("FILM_USE_GUIDE") != "1":
        guide = None
    elif os.path.exists(gp):
        try:
            import subprocess as _sp
            comfy_in = os.environ.get("COMFY_INPUT", r"E:\Comfy-Desktop\ComfyUI-Shared\input")
            os.makedirs(comfy_in, exist_ok=True)
            guide = f"guide_{chapter}_{idx:03d}.png"
            _sp.run(["ffmpeg", "-y", "-loglevel", "error", "-i", gp,
                     "-vf", f"scale={paths.WIDTH}:{paths.HEIGHT}", "-frames:v", "1",
                     os.path.join(comfy_in, guide)], timeout=120)
            print(f"  [GUIDE] {os.path.basename(gp)} → 锁第 1 帧")
        except Exception as e:  # noqa: BLE001
            print(f"  [WARN] 首帧引导准备失败，忽略: {str(e)[:80]}")
            guide = None

    # 2026-12-14：生成阶段只钉首帧。双关键帧会把构图钉死、把动作压平，相关代码已移除。
    move = shot.get("camera_move") or ""

    if not os.path.exists(raw):
        attempts = [
            {"refs": refs, "length": length},
            {"refs": refs[:1], "length": max(85, length - 17)},
            {"refs": [], "length": max(85, length - 34)},
        ]
        ok = False
        seed_val = random.randint(1, 10**8)
        t_start = time.time()
        # ⭐ 2026-12-01：以前这里直接用 shot["visual_prompt"]，编译器的 canon/运动/负向条款全部没生效
        try:
            pack = comp.compile_prompt(shot, _canon())
            prompt = pack["prompt"]
            if pack.get("gaps"):
                print(f"  [WARN] 编译缺口: {pack['gaps'][:3]}")
        except Exception as e:  # noqa: BLE001
            print(f"  [WARN] 编译失败，回退到分镜表 prompt: {str(e)[:80]}")
            prompt = shot.get("visual_prompt", "")
        _prompt_used = prompt
        # —— 参数契约 2：提示词与角色参考 ——
        if len(_prompt_used) < 300 or len(_prompt_used) > 2400:
            raise RuntimeError(f"S{idx} 提示词长度异常：{len(_prompt_used)} 字符")
        need = [c for c in (shot.get("characters") or [])]
        have = [x.get("role", "") for x in (pack.get("references") or [])]
        missing = [c for c in need
                   if not any(str(h).endswith(c) or c in str(h) for h in have)]
        if need and missing:
            raise RuntimeError(
                f"S{idx} 参数不合法：角色 {missing} 没有进参考图（当前 {have}）")
        _gaps_used = (pack.get("gaps") if isinstance(pack, dict) else []) or []
        for ai, at in enumerate(attempts, 1):
            try:
                g.generate_minimax_h3_ref2va_video(
                    client=client, prompt=prompt, output_path=raw,
                    reference_images=at["refs"], width=paths.WIDTH, height=paths.HEIGHT,
                    length=at["length"], seed=seed_val, steps=20,
                    scheduler="simple", sampler_name="res_multistep",
                    enable_lightning_lora=True,
                    lightning_steps=(steps or (6 if shot.get("layer") == "inner" else 4)),
                    fps=paths.FPS, filename_prefix=f"story_{idx:03d}",
                    guide_image=guide, guide_frame_idx=1,
                    # 2026-12-11：max 实测没提升身份、还多画了一道红疤，回到 match
                    ref_image_size="match",
                )
                ok = True
                break
            except Exception as e:
                msg = str(e).split("\n")[0][:160]
                print(f"  [RETRY {ai}/3] {msg}")
                if ai < len(attempts):
                    try:
                        client.interrupt()
                    except Exception:
                        pass
                    time.sleep(15)
        if not ok:
            print("  [FAIL] 三次都失败，跳过这一镜")
            return None

    # —— 多出几版挑干净的（伪影是 seed 随机，实测同一提示词约一半概率出现）——
    try:
        _reroll = int(os.environ.get("FILM_REROLL") or "1")
    except ValueError:
        _reroll = 1
    if _reroll > 1 and os.path.exists(raw) and "prompt" in locals():
        best_score = artifact_score(raw)
        for k in range(2, _reroll + 1):
            alt = raw.replace(".mp4", f"_alt{k}.mp4")
            try:
                g.generate_minimax_h3_ref2va_video(
                    client=client, prompt=prompt, output_path=alt,
                    reference_images=at["refs"], width=paths.WIDTH, height=paths.HEIGHT,
                    length=at["length"], seed=seed_val + k * 7919, steps=20,
                    scheduler="simple", sampler_name="res_multistep",
                    enable_lightning_lora=True,
                    lightning_steps=(steps or (6 if shot.get("layer") == "inner" else 4)),
                    fps=paths.FPS, filename_prefix=f"story_{idx:03d}_r{k}",
                    guide_image=guide, guide_frame_idx=1, ref_image_size="match",
                )
                sc = artifact_score(alt)
                print(f"  [REROLL {k}/{_reroll}] 伪影 {sc:.4f}（当前最好 {best_score:.4f}）")
                if sc < best_score:
                    import shutil as _sh
                    _sh.copy2(alt, raw)
                    best_score = sc
            except Exception as e:  # noqa: BLE001
                print(f"  [REROLL {k}] 失败: {str(e)[:80]}")

    # 留档：把这一镜真正用到的东西写下来（2026-12-10 起）
    try:
        records.save_shot(chapter, idx, {
            "status": "ok",
            "location": shot.get("location"),
            "location_id": shot.get("location_id"),
            "shot_size": shot.get("shot_size"),
            "camera_move": shot.get("camera_move"),
            "layer": shot.get("layer"),
            "characters": shot.get("characters") or [],
            "narration": shot.get("narration"),
            "action": shot.get("action"),
            "prompt": _prompt_used,
            "prompt_gaps": _gaps_used,
            "refs": [os.path.basename(r["path"]) for r in refs if r.get("path")],
            "guide": guide,
            "frames": length,
            "fps": paths.FPS,
            "width": paths.WIDTH,
            "height": paths.HEIGHT,
            "seed": locals().get("seed_val"),
            "audio_sec": round(dur, 3),
            "gen_sec": round(time.time() - t_start, 1) if "t_start" in locals() else None,
            "raw": raw,
        })
    except Exception as _e:  # noqa: BLE001
        print(f"  [WARN] 写留档失败: {str(_e)[:80]}")

    if not g.combine_video_with_audio(raw, audio, seg):
        print("  [FAIL] 合成失败")
        return None
    print(f"  [OK] {seg}")
    return seg


def main(argv):
    if not argv:
        print("用法: python -m film render <章节号> <all|1,8,32>")
        return 2
    chapter = int(argv[0])
    sel = argv[1] if len(argv) > 1 else "all"
    steps = int(argv[2]) if len(argv) > 2 else 0

    res = storyboard.check(chapter)
    if not storyboard.report(res):
        print("\n[拒绝开工] 先修上面的阻断问题：\n"
          f"  建卡清点 → python -m film cast {chapter}\n"
          f"  补建     → python -m film cast {chapter} --build\n"
          f"  补构图   → python -m film guides {chapter} <镜号>")
        return 1

    data, _ = storyboard.load(chapter)
    all_shots = data["shots"]
    if sel == "all":
        shots = all_shots
    elif "," in sel:
        want = {int(x) for x in sel.split(",") if x.strip()}
        shots = [s for s in all_shots if int(s["idx"]) in want]
    else:
        shots = all_shots[: int(sel)]

    client = ComfyUIClient(paths.COMFY_HOST)
    if not client.is_server_running():
        print("[FAIL] ComfyUI 未运行")
        return 1

    videos = []
    for s in shots:
        seg = render_shot(client, chapter, s, steps)
        if seg:
            videos.append(seg)
    assemble.assemble(chapter, videos, shots)
    return 0