"""干跑检查（不碰 GPU）：把每镜将要使用的参数列出来，逐项判定是否合规。

    python -m film preflight 201 default
    python -m film preflight 201 1,2,3

检查项（任一不合规即 FAIL）：
    定场图 / 角色参考图 / 提示词长度 / 帧网格 17n+5 / 旁白时长 / 景别与运镜在词表内
"""
import os
import re
import sys

from ..common import paths
from ..stage2_prompts import assets, compile as comp, storyboard


def motion_warnings(shot, prompt, duration):
    warnings = []
    beats = shot.get("motion_beats") or []
    turns = []
    for line in shot.get("lines") or []:
        who = line.get("speaker") if isinstance(line, dict) else None
        if who and who != "旁白" and line.get("text") and (not turns or turns[-1] != who):
            turns.append(who)
    valid = set()
    for b in beats:
        try:
            a, e = float(b["start"]), float(b["end"])
            if 0 <= a < e and a < duration and str(b.get("action_en") or "").strip():
                valid.add((a,e))
        except (KeyError, TypeError, ValueError):
            continue
    dialogue = duration > 8 and len(set(shot.get("characters") or [])) >= 2 and len(turns) >= 3
    if dialogue or (duration > 6 and len(valid) < 2):
        sizes = ["全景","中景/过肩","近景"] if duration > 8 else ["中景/过肩","近景"]
        step = duration / len(sizes)
        warnings.append("建议拆镜 " + ("多人多轮" if dialogue else "节拍不足") + " " +
                        " → ".join(f"{i*step:.1f}–{(i+1)*step:.1f}s {size}" for i,size in enumerate(sizes)))
    action = (shot.get("action_en") or "").strip()
    if not action and not beats:
        warnings.append("视频缺英文动作")
    if duration > 6 and not beats:
        warnings.append("超过6秒无 motion_beats")
    if beats:
        cursor = duration * 0.8
        for beat in beats:
            try:
                start, end = float(beat["start"]), float(beat["end"])
            except (KeyError, TypeError, ValueError):
                continue  # compile_prompt reports malformed beats
            if start <= cursor + 0.01:
                cursor = max(cursor, end)
        if cursor < duration - 0.01:
            warnings.append("节拍未覆盖最后20%")
    for term in re.findall(r"\b(?:film still|motionless|frozen)\b", prompt, re.I):
        warnings.append("静态措辞 " + term)
    composition = shot.get("composition_en") or ""
    for pattern in (r"\b(?:wide shot|medium shot|close[- ]up|full shot|long shot|two-shot)\b",
                    r"\b(?:camera|eye[- ]level|tripod|high angle|low angle|over.the.shoulder)\b"):
        if all(re.search(pattern, field, re.I) for field in (composition, action)):
            warnings.append("composition_en 与 action_en 重复描述景别或机位")
            break
    return warnings


def main(argv) -> int:
    if not argv:
        print("用法: python -m film preflight <章节> [all|1-4|1,3]")
        return 2
    chapter = int(argv[0])
    sel = argv[1] if len(argv) > 1 else "all"
    data, _ = storyboard.load(chapter)
    canon = comp.load_canon()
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

    print(f"\n=== 第 {chapter} 章 · 干跑检查 ===")
    op_shots = set()
    if (opening_op := data.get("opening_op")) is not None:
        op_end = float(opening_op["ref_end"])
        print(f"开头是 OP 段（参考时间轴 0–{op_end:.3f}s），正片分镜应从该边界起。")
        op_shots = {i for i, s in shots.items()
                    if s.get("ref_start") is None or float(s["ref_start"]) < op_end}
        if op_shots:
            print("FAIL 仍涉及 OP 或缺参考起点的分镜：" +
                  "、".join(f"S{i}" for i in sorted(op_shots)))
    print(f"{'镜':<4}{'景别':<5}{'运镜':<4}{'字数':>4}{'旁白':>6}{'参考':>4}{'提示':>5}{'帧数':>6}  结果")
    bad = 0
    for i in idxs:
        s = shots.get(i)
        if not s:
            print(f"S{i:<3} 分镜表里没有这一镜")
            bad += 1
            continue
        pack = comp.compile_prompt(s, canon)
        refs = [r for r in (pack.get("references") or []) if r.get("path")]
        prompt = pack.get("prompt") or ""
        audio = paths.shot_temp(chapter, i, ".mp3")
        adur = 0.0
        if os.path.exists(audio):
            import subprocess
            o = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                "-of", "default=nw=1:nk=1", audio],
                               capture_output=True, text=True)
            try:
                adur = float(o.stdout.strip())
            except ValueError:
                adur = 0.0
        length = 0
        if adur > 0:
            length = int(round(max(paths.SHOT_MIN_SEC, min(adur, paths.SHOT_MAX_SEC)) * paths.FPS))
            length += (5 - length % 17) % 17

        for warning in motion_warnings(s, prompt, adur or s.get("duration_sec") or 0):
            print(f"S{i} WARN {warning}")
        problems = comp.validate(pack, s)
        if not any(r.get("role") == "plate" for r in refs):
            problems.append("缺定场图")
        need = [c for c in (s.get("characters") or []) if assets.needs_ref(c)]
        have = " ".join(str(r.get("role")) for r in refs)
        miss = [c for c in need if assets.normalize(c) not in have]
        if miss:
            problems.append("缺角色图:" + ",".join(miss))
        if not audio:
            problems.append("无旁白")
        elif length % 17 != 5:
            problems.append("帧数不合网格")
        if not s.get("shot_size"):
            problems.append("无景别")
        if not s.get("camera_move"):
            problems.append("无运镜")

        # canon 长度约束：角色人设超过 400 字符会压掉动作描述
        over = [f"{c}:{len(canon.get(assets.normalize(c), ''))}"
                for c in (s.get("characters") or [])
                if len(canon.get(assets.normalize(c), "")) > 400]
        if over:
            problems.append("人设过长 " + ",".join(over))
        cn_cnt = len([ch for ch in prompt if "\u4e00" <= ch <= "\u9fa5"])
        if cn_cnt > 120:
            problems.append(f"中文{cn_cnt}字")

        n_chars = len([c for c in (s.get("narration") or "") if "\u4e00" <= c <= "\u9fa5"])
        ok = "OK" if not problems else "FAIL " + "；".join(problems)
        if problems:
            bad += 1
        print(f"S{i:<3}{s.get('shot_size',''):<5}{s.get('camera_move',''):<4}{n_chars:>4}"
              f"{adur:>6.1f}{len(refs):>4}{len(prompt):>5}{(length if length else 0):>6}  {ok}")
    print(f"\n不合规 {bad} / {len(idxs)} 镜")
    return int(bool(bad or op_shots))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
