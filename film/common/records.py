"""留档：每个镜头的生成记录。

设计原则：
- 渲染/配音**执行时就写**，不靠事后回忆；
- 一镜一个 JSON（temp 目录旁的 records/），可增量、可断点；
- 由 `python -m film archive` 汇总成人能读的 Markdown。

记录内容（每镜）：
    分镜侧  镜号/景别/运镜/场景/人物/动作/旁白
    提示词  真正送进模型的那一份（不是分镜表的 visual_prompt）
    素材    定场图、角色参考图、首帧引导图
    参数    帧数、seed、采样步数、LoRA、分辨率
    结果    音频实测时长、视频时长、耗时、输出路径、状态
"""
import json
import os
import time

from . import paths


def record_dir(chapter: int) -> str:
    return os.path.join(paths.CHAPTER_OUT[chapter], "records")


def shot_path(chapter: int, idx: int) -> str:
    return os.path.join(record_dir(chapter), f"shot_{idx:03d}.json")


def save_shot(chapter: int, idx: int, data: dict) -> str:
    """合并写入（同镜重渲不丢旧字段）。"""
    os.makedirs(record_dir(chapter), exist_ok=True)
    p = shot_path(chapter, idx)
    cur = {}
    if os.path.exists(p):
        try:
            cur = json.load(open(p, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            cur = {}
    cur.update(data)
    cur["chapter"] = chapter
    cur["idx"] = idx
    cur["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    json.dump(cur, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return p


def load_shot(chapter: int, idx: int) -> dict:
    p = shot_path(chapter, idx)
    if not os.path.exists(p):
        return {}
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def load_all(chapter: int) -> dict[int, dict]:
    d = record_dir(chapter)
    out = {}
    if not os.path.isdir(d):
        return out
    for name in sorted(os.listdir(d)):
        if name.startswith("shot_") and name.endswith(".json"):
            try:
                idx = int(name[5:8])
            except ValueError:
                continue
            out[idx] = json.load(open(os.path.join(d, name), encoding="utf-8"))
    return out


def log_event(chapter: int, kind: str, text: str) -> None:
    """事件流水：补图、重渲、修参数这类操作，追加到 events.md。"""
    os.makedirs(record_dir(chapter), exist_ok=True)
    p = os.path.join(record_dir(chapter), "events.md")
    new = not os.path.exists(p)
    with open(p, "a", encoding="utf-8") as f:
        if new:
            f.write(f"# 第 {chapter} 章 · 制作流水\n\n")
        f.write(f"- `{time.strftime('%Y-%m-%d %H:%M')}` **{kind}** {text}\n")
