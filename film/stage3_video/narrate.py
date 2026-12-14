"""用 IndexTTS-2.5 批量生成旁白（替代 edge-tts / SAPI）。

必须在 IndexTTS 自己的 venv 里跑（Python 3.10–3.11）：

    cd D:\Backup\Documents\deepseek-harness\default-workspace
    "D:\tools\index-tts\index-tts-main\.venv\Scripts\python.exe" -m film.stage3_video.narrate 1

产物写到 <CHAPTER_OUT>/temp/shot_NNN.mp3；render.py 发现 mp3 已存在就跳过 TTS。

时长对齐用「乘法迭代」：duration_factor 只调韵律，不动语速；实测 factor=0.91
只把 10.82s 压到 10.45s（约 3%），所以按 目标/实测 连乘修正，最多 3 轮取最接近。

⚠️ 2026-12-03 起不再用 atempo 变速挤压音频：
   配音超时说明文案长度不对，应当改词或延展画面（video-recap 的规矩）。
   复核后仍超过 FIX_TOL 的，打印 [改词] 并给出该删/该补多少字，命令返回非 0。
"""
import argparse
import os
import subprocess
import sys
import time

from ..common import paths, records, voices
from ..stage2_prompts import storyboard

TOL = 0.30          # 迭代中认为「够接近」就停手
FIX_TOL = 0.45      # 最终复核：帧网格向上取整最多 +0.71s（合成时会裁掉），不算错
MAX_ROUNDS = 3
FACTOR_MIN, FACTOR_MAX = 0.5, 2.0


GAP_SEC = 0.12


def synth_lines(tts, lines, workdir, tag):
    """按说话人逐段合成，再拼成一条 wav。返回 wav 路径与时长。"""
    import subprocess as _sp

    parts = []
    for i, ln in enumerate(lines):
        text = (ln.get("text") or "").strip()
        if not text:
            continue
        ref = voices.ref_for(ln.get("speaker") or "")
        out = os.path.join(workdir, f"{tag}_l{i:02d}.wav")
        tts.infer(spk_audio_prompt=ref, text=text, output_path=out,
                  lang="ZH", duration_factor=1.0, verbose=False)
        # 每段裁掉首尾静音，否则多段拼起来会比整段读长一大截
        trimmed = out.replace(".wav", "_t.wav")
        try:
            _sp.run(["ffmpeg", "-y", "-loglevel", "error", "-i", out,
                     "-af", "silenceremove=start_periods=1:start_threshold=-45dB:"
                            "stop_periods=-1:stop_threshold=-45dB", trimmed],
                    check=True, timeout=180)
            if os.path.exists(trimmed) and audio_duration(trimmed) > 0.2:
                out = trimmed
        except Exception:  # noqa: BLE001
            pass
        parts.append(out)
    if not parts:
        return None, 0.0
    sil = os.path.join(workdir, f"{tag}_gap.wav")
    _sp.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
             "anullsrc=r=24000:cl=mono", "-t", str(GAP_SEC), sil], check=True)
    lst = os.path.join(workdir, f"{tag}_list.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for p in parts:
            f.write(f"file '{p}'\n")
            f.write(f"file '{sil}'\n")
    final = os.path.join(workdir, f"{tag}_joined.wav")
    _sp.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
             "-i", lst, final], check=True)
    return final, audio_duration(final)


def h3_quantize(sec: float) -> float:
    """把目标时长对齐到 H3 的帧网格（17n+5 帧 @24fps）。

    H3 的 length 只能是 17n+5 帧，render.py 会把旁白秒数向上取整到最近的网格，
    多出来的部分在合成时被 -t 裁掉（每条镜头白丢最多 0.7 秒尾部画面）。
    让旁白直接长成网格值，视频和音频天然吻合，不用裁。
    """
    if not sec:
        return 0.0
    frames = max(5, int(round(sec * 24)))
    rem = frames % 17
    if rem != 5:
        frames += (5 - rem) % 17
    return frames / 24.0


def audio_duration(path: str) -> float:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path],
            capture_output=True, text=True, timeout=60,
        )
        return float(out.stdout.strip())
    except Exception:  # noqa: BLE001
        return 0.0


def to_mp3(src: str, dst: str) -> bool:
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-q:a", "2", dst],
            check=True, timeout=300,
        )
    except Exception as e:  # noqa: BLE001
        print(f"  [FAIL] 转 mp3 失败: {str(e)[:100]}")
        return False
    return os.path.exists(dst) and os.path.getsize(dst) > 0


def main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("chapter", type=int)
    ap.add_argument("--shots", default="all", help="all 或 1,8,32")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--ref", default="")
    ap.add_argument("--lang", default="ZH")
    ap.add_argument("--emo-text", default="", help="文字描述情绪，如「压低的、克制的恐惧」")
    ap.add_argument("--no-fit", action="store_true", help="不做时长对齐，只跑一遍")
    a = ap.parse_args(argv)

    ck = os.environ.get("INDEX_TTS_CKPT", r"D:\tools\index-tts\index-tts-main\checkpoints")
    ref = a.ref or os.environ.get("INDEX_TTS_REF", r"D:\tools\index-tts\ref.wav")
    if not os.path.exists(ref):
        print(f"[FAIL] 缺音色参考音频: {ref}")
        return 2
    if not os.path.exists(os.path.join(ck, "config.yaml")):
        print(f"[FAIL] 模型目录不完整: {ck}")
        return 2

    data, _ = storyboard.load(a.chapter)
    shots = data.get("shots", [])
    if a.shots != "all":
        want = {int(x) for x in a.shots.split(",") if x.strip()}
        shots = [s for s in shots if int(s.get("idx", -1)) in want]

    todo = []
    for s in shots:
        idx = int(s["idx"])
        if not (s.get("narration") or "").strip():
            continue
        if os.path.exists(paths.shot_temp(a.chapter, idx, ".mp3")) and not a.force:
            continue
        todo.append(s)

    print(f"[计划] 第 {a.chapter} 章：{len(shots)} 镜，待生成 {len(todo)} 镜")
    if not todo:
        print("都已有 mp3，跳过（--force 可强制重做）")
        return 0

    from indextts.infer_v2_5 import IndexTTS2  # noqa: E402

    t0 = time.time()
    print(f"[加载] {ck}")
    tts = IndexTTS2(cfg_path=os.path.join(ck, "config.yaml"), model_dir=ck)
    print(f"[加载] 就绪 {time.time()-t0:.1f}s")

    tmp = os.path.join(paths.CHAPTER_OUT[a.chapter], "temp", "_tts")
    os.makedirs(tmp, exist_ok=True)

    ok, fail, need_fix = 0, 0, 0
    for n, s in enumerate(todo, 1):
        idx = int(s["idx"])
        text = (s.get("narration") or "").strip()
        target = h3_quantize(float(s.get("duration_sec") or 0))
        mp3 = paths.shot_temp(a.chapter, idx, ".mp3")
        os.makedirs(os.path.dirname(mp3), exist_ok=True)

        t1 = time.time()

        # —— 分角色路径：shot 里有 lines 就逐段用各自音色 ——
        lines = s.get("lines") or []
        if lines:
            try:
                joined, jd = synth_lines(tts, lines, tmp, f"s{idx:03d}")
                if joined and jd > 0 and to_mp3(joined, mp3):
                    ok += 1
                    print(f"  [{n}/{len(todo)}] S{idx}  {jd:5.2f}s / 目标 {target:5.2f}s "
                          f"Δ{jd-target:+.2f}  {len(lines)} 段  {time.time()-t1:4.1f}s")
                    records.save_shot(a.chapter, idx, {
                        "audio_sec": round(jd, 3), "audio_target": round(target, 3),
                        "lines": lines, "multi_speaker": True,
                        "voices": sorted({voices.ref_for(x.get("speaker") or "") for x in lines}),
                        "mp3": mp3,
                    })
                    continue
            except Exception as e:  # noqa: BLE001
                print(f"  [WARN] S{idx} 分角色合成失败，回退整段: {str(e)[:100]}")

        best_path, best_d, factor = None, 0.0, 1.0
        try:
            for rnd in range(1 if a.no_fit else MAX_ROUNDS):
                out = os.path.join(tmp, f"s{idx:03d}_r{rnd}.wav")
                kw = dict(spk_audio_prompt=ref, text=text, output_path=out,
                          lang=a.lang, duration_factor=factor, verbose=False)
                if a.emo_text:
                    kw.update(use_emo_text=True, emo_text=a.emo_text)
                tts.infer(**kw)
                d = audio_duration(out)
                if best_path is None or abs(d - target) < abs(best_d - target):
                    best_path, best_d = out, d
                if not target or abs(d - target) <= TOL:
                    break
                factor = max(FACTOR_MIN, min(FACTOR_MAX, factor * target / d))
        except Exception as e:  # noqa: BLE001
            print(f"  [FAIL] S{idx}: {type(e).__name__}: {str(e)[:140]}")
            fail += 1
            continue

        # 复核：不再变速。差得多就是文案长度不对，报出来让人改。
        if best_path and target and best_d > 0 and abs(best_d - target) > FIX_TOL:
            delta = best_d - target
            words = abs(delta) * paths.CHARS_PER_SEC
            action = "删" if delta > 0 else "补"
            print(f"  [改词] S{idx}: {'长' if delta > 0 else '短'}了 {abs(delta):.2f}s "
                  f"≈ 需{action} {words:.0f} 字（实测 {best_d:.2f}s / 目标 {target:.2f}s）")
            need_fix += 1

        if not best_path or not to_mp3(best_path, mp3):
            fail += 1
            continue
        ok += 1
        try:
            records.save_shot(a.chapter, idx, {
                "audio_sec": round(best_d, 3),
                "audio_target": round(target, 3),
                "text": text,
                "ref_voice": os.path.basename(ref),
                "lang": a.lang,
                "mp3": mp3,
            })
        except Exception as _e:  # noqa: BLE001
            print(f"  [WARN] 写配音留档失败: {str(_e)[:60]}")
        print(f"  [{n}/{len(todo)}] S{idx}  {best_d:5.2f}s / 目标 {target:5.2f}s "
              f"Δ{best_d-target:+.2f}  {len(text)}字  {time.time()-t1:4.1f}s")

    print(f"\n完成：成功 {ok}，失败 {fail}，需改词 {need_fix}（{time.time()-t0:.0f}s）")
    if need_fix:
        print("  ⚠️ 有镜头时长对不上：请改文案（删/补字数）后重跑，不要用变速将就")
    return 0 if (fail == 0 and need_fix == 0) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
