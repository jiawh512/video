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
from ..stage2_prompts import compile as comp, storyboard
from ..stage4_finish import assemble

sys.path.insert(0, paths.T2V)
import generate_novel_chapter_video as g  # noqa: E402
from comfyui_api import ComfyUIClient  # noqa: E402


def build_refs(shot, verbose=True, *, pack=None):
    if pack is None:
        pack = comp.compile_prompt(shot, _canon())
    refs = pack["references"]
    if verbose:
        print("  [REF] " + " | ".join(f"{r['role']} {os.path.basename(r['path'])}" for r in refs))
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


def choose_seed(raw, seed, generate, shot=None):
    """Score newly generated footage only. Never retry on motion or zoom."""
    from ..stage4_finish.artifacts import detect
    import shutil
    import tempfile

    automatic = os.getenv("FILM_AUTO_RETRY", "1") != "0"
    try:
        manual = min(3, max(1, int(os.getenv("FILM_REROLL", "1"))))
    except ValueError:
        manual = 1
    mode = os.getenv("FILM_PERSON_QC", "shadow")
    def rejected(item):
        return mode == "enforce" and item.get("people", {}).get("status") == "WOULD_FAIL"

    def rank(item):
        return (item["hit"] or rejected(item), rejected(item), item["score"])

    history = []
    best = None
    with tempfile.TemporaryDirectory(dir=os.path.dirname(raw)) as folder:
        for i in range(3):
            if i >= manual and (not automatic or not (best["hit"] or rejected(best))):
                break
            current = seed + i * 7919
            path = os.path.join(folder, f"{current}.mp4") if i else raw
            row = {"seed": current, "reason": "initial" if not i else
                   ("manual" if i < manual else "people" if rejected(best) else "artifact")}
            history.append(row)
            started = time.monotonic()
            try:
                if i:
                    generate(path, current)
                row.update(detect(path))
                if shot and "expected_person_count" in shot and mode in ("shadow", "enforce"):
                    try:
                        from ..stage4_finish.people import inspect_video
                        result, _ = inspect_video(path, shot)
                        result.pop("samples")
                        row["people"] = dict(result, mode=mode)
                    except Exception as exc:
                        row["people"] = dict(status="REVIEW", error=str(exc)[:200])
                        print(f"  [WARN] 人数检测不可用 {exc}")
                if best is None or rank(row) < rank(best):
                    if i:
                        # Keep the previous winner intact on failed copies.
                        staged = os.path.join(folder, "winner.mp4")
                        shutil.copyfile(path, staged)
                        os.replace(staged, raw)
                    best = row
                print(f"  [QC] seed={current} 伪影 {row['score']:.4f} "
                      f"{'警告' if row['hit'] else '通过'}")
            except Exception as exc:
                row["error"] = str(exc)[:200]
                print(f"  [WARN] seed={current} {row['error']}")
                if not i:
                    return seed, history
            finally:
                if i:
                    row["seconds"] = round(time.monotonic() - started, 2)
    return best["seed"], history


def render_shot(client, chapter, shot, steps=0):
    ref_size = os.getenv("FILM_REF_SIZE", "match").strip().lower()
    lightning = os.getenv("FILM_LIGHTNING", "1").strip()
    if ref_size not in ("match", "max") or lightning not in ("0", "1"):
        raise ValueError("Expected FILM_REF_SIZE=match|max and FILM_LIGHTNING=0|1")
    idx = int(shot["idx"])
    audio = paths.shot_temp(chapter, idx, ".mp3")
    raw = paths.shot_temp(chapter, idx, "_raw.mp4")
    seg = paths.shot_temp(chapter, idx, ".mp4")
    if os.path.isfile(raw) and os.path.isfile(seg) and os.path.getsize(seg):
        saved = records.load_shot(chapter, idx)
        if (saved or {}).get("status") == "ok" and os.path.isfile(audio) and os.path.getmtime(seg) >= max(os.path.getmtime(raw), os.path.getmtime(audio)):
            print(f"[RESUME] S{idx} 已合成")
            return seg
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

    pack = comp.compile_prompt(shot, _canon())
    refs = build_refs(shot, pack=pack)
    if not refs or refs[-1]["role"] != "plate":
        raise RuntimeError(f"S{idx} 缺定场图")

    # FILM_USE_GUIDE=1 时才启用首帧引导，AddGuide 从 0 编号。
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
            print(f"  [GUIDE] {os.path.basename(gp)} → 锁首帧 (index 0)")
        except Exception as e:  # noqa: BLE001
            print(f"  [WARN] 首帧引导准备失败，忽略: {str(e)[:80]}")
            guide = None

    # 2026-12-14：生成阶段只钉首帧。双关键帧会把构图钉死、把动作压平，相关代码已移除。
    move = shot.get("camera_move") or ""

    if not os.path.exists(raw):
        attempts = [
            {"refs": refs, "length": length},
            {"refs": refs, "length": max(85, length - 17)},
            {"refs": refs, "length": max(85, length - 34)},
        ]
        ok = False
        seed_val = random.randint(1, 10**8)
        t_start = time.time()
        prompt = _prompt_used = pack["prompt"]
        issues = comp.validate(pack, shot)
        if issues:
            raise RuntimeError(f"S{idx} 参数不合法：{issues}")
        _gaps_used = pack["gaps"]
        def generate(output, current):
            g.generate_minimax_h3_ref2va_video(
                client=client, prompt=prompt, output_path=output,
                reference_images=at["refs"], width=paths.WIDTH, height=paths.HEIGHT,
                length=at["length"], seed=current, steps=20,
                scheduler="simple", sampler_name="res_multistep",
                enable_lightning_lora=(lightning == "1"),
                lightning_steps=(steps or (6 if shot.get("layer") == "inner" else 4)),
                fps=paths.FPS, filename_prefix=f"story_{idx:03d}_{current}",
                guide_image=guide, guide_frame_idx=0,
                # 2026-12-11：max 实测没提升身份、还多画了一道红疤，回到 match
                ref_image_size=ref_size,
            )

        for ai, at in enumerate(attempts, 1):
            try:
                generate(raw, seed_val)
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

        seed_val, history = choose_seed(raw, seed_val, generate, shot)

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
                "frames": at["length"],
                "fps": paths.FPS,
                "width": paths.WIDTH,
                "height": paths.HEIGHT,
                "seed": seed_val,
                "artifact_attempts": history,
                "artifact_selected": next(r for r in history if r["seed"] == seed_val),
                "audio_sec": round(dur, 3),
                "gen_sec": round(time.time() - t_start, 1),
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
