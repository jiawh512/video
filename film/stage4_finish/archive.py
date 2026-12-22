"""把一章/一集的全部文字记录汇总成可读的 Markdown（留档用）。

    python -m film archive 1            # 第 1 章
    python -m film archive 201          # 鬼差篇第 1 集

产物写到 <CHAPTER_OUT>/archive/：
    分镜.md        镜号 / 时长 / 景别 / 运镜 / 场景 / 人物 / 旁白
    提示词.md      每镜真正送进模型的完整提示词
    旁白.md        逐镜旁白文本 + 音频参数（目标 / 实测 / 偏差）
    生成记录.md    帧数 / seed / 参考图 / 引导图 / 耗时 / 输出路径
    索引.md        一页目录 + 统计
"""
import json
import os
import shutil
import sys
import time

from ..common import paths, records
from ..stage2_prompts import compile as comp, storyboard


def _fmt(v, nd=1):
    try:
        return f"{float(v):.{nd}f}"
    except (TypeError, ValueError):
        return "—"


def backfill(chapter: int) -> int:
    """给「还没有留档」的镜头补记录：提示词按当前规则重新编译，音频时长读 mp3。

    seed / 耗时这类一次性参数补不回来，留 null（比编一个假值好）。
    """
    data, _ = storyboard.load(chapter)
    canon = comp.load_canon()
    done = 0
    for s in data.get("shots", []):
        idx = int(s["idx"])
        r = records.load_shot(chapter, idx)
        if r.get("prompt"):
            continue
        try:
            pack = comp.compile_prompt(s, canon)
        except Exception:  # noqa: BLE001
            continue
        audio = paths.shot_temp(chapter, idx, ".mp3")
        guide = paths.shot_temp(chapter, idx, "_guide.png")
        records.save_shot(chapter, idx, {
            "status": "backfilled",
            "location": s.get("location"), "location_id": s.get("location_id"),
            "shot_size": s.get("shot_size"), "camera_move": s.get("camera_move"),
            "layer": s.get("layer"), "characters": s.get("characters") or [],
            "narration": s.get("narration"), "action": s.get("action"),
            "prompt": pack.get("prompt"), "prompt_gaps": pack.get("gaps") or [],
            "refs": [os.path.basename(x["path"]) for x in (pack.get("refs") or []) if x.get("path")],
            "guide": os.path.basename(guide) if os.path.exists(guide) else None,
            "audio_sec": _mp3_dur(audio),
            "seed": None, "gen_sec": None,
            "note": "渲染早于留档功能，提示词为事后按当时规则重编译",
        })
        done += 1
    return done


def _mp3_dur(p: str):
    import subprocess
    if not os.path.exists(p):
        return None
    try:
        o = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", p], capture_output=True, text=True, timeout=30)
        return round(float(o.stdout.strip()), 3)
    except Exception:  # noqa: BLE001
        return None


def build(chapter: int) -> str:
    data, _ = storyboard.load(chapter)
    shots = sorted(data.get("shots", []), key=lambda s: int(s["idx"]))
    recs = records.load_all(chapter)
    out_dir = os.path.join(paths.CHAPTER_OUT[chapter], "archive")
    os.makedirs(out_dir, exist_ok=True)

    # ---------- 分镜.md ----------
    lines = [f"# 第 {chapter} 章 分镜表", "", f"> 导出时间：{time.strftime('%Y-%m-%d %H:%M')}", "",
             "| 镜 | 时长 | 景别 | 运镜 | 场景 | 人物 | 旁白 |",
             "|---|---|---|---|---|---|---|"]
    total = 0.0
    for s in shots:
        idx = int(s["idx"])
        d = float(s.get("duration_sec") or 0)
        total += d
        nar = (s.get("narration") or "").replace("|", "／")
        chars = "、".join(s.get("characters") or []) or "—"
        lines.append(f"| S{idx} | {d:.1f}s | {s.get('shot_size','')} | {s.get('camera_move','')} "
                     f"| {s.get('location','')} | {chars} | {nar} |")
    lines += ["", f"**合计 {len(shots)} 镜 / {total:.1f} 秒**", ""]
    open(os.path.join(out_dir, "分镜.md"), "w", encoding="utf-8").write("\n".join(lines))

    # ---------- 提示词.md ----------
    lines = [f"# 第 {chapter} 章 提示词留档", "",
             "> 每镜**真正送进模型**的那一份（不是分镜表里的 visual_prompt）。", ""]
    for s in shots:
        idx = int(s["idx"])
        r = recs.get(idx, {})
        lines.append(f"## S{idx}　{s.get('shot_size','')} / {s.get('camera_move','')} / {s.get('location','')}")
        lines.append("")
        lines.append("```text")
        lines.append(r.get("prompt") or "（还没渲染，暂无记录）")
        lines.append("```")
        if r.get("prompt_gaps"):
            lines.append(f"编译缺口：{r['prompt_gaps']}")
        lines.append("")
    open(os.path.join(out_dir, "提示词.md"), "w", encoding="utf-8").write("\n".join(lines))

    # ---------- 旁白.md ----------
    lines = [f"# 第 {chapter} 章 旁白留档", "",
             "| 镜 | 目标 | 实测 | 偏差 | 字数 | 文本 |", "|---|---|---|---|---|---|"]
    for s in shots:
        idx = int(s["idx"])
        r = recs.get(idx, {})
        tgt = float(s.get("duration_sec") or 0)
        act = r.get("audio_sec")
        delta = f"{float(act)-tgt:+.2f}" if act else "—"
        nar = (s.get("narration") or "").replace("|", "／")
        n = len([c for c in (s.get("narration") or "") if "\u4e00" <= c <= "\u9fa5"])
        lines.append(f"| S{idx} | {tgt:.2f}s | {_fmt(act,2)} | {delta} | {n} | {nar} |")
    lines.append("")
    open(os.path.join(out_dir, "旁白.md"), "w", encoding="utf-8").write("\n".join(lines))

    # ---------- 生成记录.md ----------
    lines = [f"# 第 {chapter} 章 生成记录", "",
             "| 镜 | 帧数 | seed | 参考图 | 引导图 | 耗时 | 更新时间 |",
             "|---|---|---|---|---|---|---|"]
    for s in shots:
        idx = int(s["idx"])
        r = recs.get(idx, {})
        refs = "、".join(r.get("refs") or []) or "—"
        lines.append(f"| S{idx} | {r.get('frames','—')} | {r.get('seed','—')} | {refs} "
                     f"| {'有' if r.get('guide') else '—'} | {_fmt(r.get('gen_sec'),0)} | {r.get('updated_at','—')} |")
    lines.append("")
    open(os.path.join(out_dir, "生成记录.md"), "w", encoding="utf-8").write("\n".join(lines))

    # ---------- 事件流水 ----------
    ev = os.path.join(records.record_dir(chapter), "events.md")
    if os.path.exists(ev):
        shutil.copy2(ev, os.path.join(out_dir, "事件流水.md"))

    # ---------- 索引.md ----------
    have = len(recs)
    lines = [f"# 第 {chapter} 章 · 档案索引", "",
             f"- 导出时间：{time.strftime('%Y-%m-%d %H:%M')}",
             f"- 镜数：{len(shots)}",
             f"- 已生成：{have} 镜",
             f"- 总时长：{total:.1f} 秒（{total/60:.1f} 分）",
             "",
             "## 文件",
             "",
             "- [分镜.md](分镜.md)　镜号/时长/景别/运镜/场景/人物/旁白",
             "- [提示词.md](提示词.md)　每镜实际送进模型的完整提示词",
             "- [旁白.md](旁白.md)　旁白文本与音频时长对账",
             "- [生成记录.md](生成记录.md)　帧数/seed/参考图/耗时",
             "- [事件流水.md](事件流水.md)　补图、重渲、改参数的操作记录（若有）",
             "",
             "## 机器可读",
             "",
             f"- 分镜表原文：`{paths.CHAPTER_STORY.get(chapter)}`",
             f"- 逐镜 JSON：`{records.record_dir(chapter)}`",
             ""]
    open(os.path.join(out_dir, "索引.md"), "w", encoding="utf-8").write("\n".join(lines))

    return out_dir


def main(argv) -> int:
    if not argv:
        print("用法: python -m film archive <章节号>")
        return 2
    args = [a for a in argv if not a.startswith("--")]
    flags = [a for a in argv if a.startswith("--")]
    ch = int(args[0])
    if any("backfill" in f for f in flags):
        n = backfill(ch)
        print(f"[回填] 补齐 {n} 镜的提示词/参考图记录")
    if ch not in paths.CHAPTER_STORY:
        print(f"[FAIL] 没有第 {ch} 章的登记")
        return 2
    d = build(ch)
    print(f"[OK] 档案已生成: {d}")
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f)
        print(f"     {f}  {os.path.getsize(p)/1024:.1f} KB")
    from .gate import main as gate
    gate([str(ch)])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
