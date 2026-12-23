"""提示词编译器：把结构化分镜编译成可校验的提示词包。

为什么要有它（2026-11-22 审计）：
  第 1 章 60 镜的 visual_prompt 是「LLM 自由写的英文散文」，
  · 长度 510–844 字符，长短差 65%
  · 角色外形出现 61 种写法（杨间 → "a lean teenage boy" / "a boy" / "the boy"）
  · shot_size / camera_move 字段存着，但基本没进 prompt
  结果就是换镜换人、景别失准。

设计（参考 storyboard-master 的「决策先行」）：
  提示词不是写出来的，是**编译**出来的：
    风格锚（常量）
  + 镜头语言（shot_size / camera_move → 固定英文词表）
  + 场景（location + location_id）
  + 角色（canon.json 里的正典外形，**逐字**复制，不允许改写）
  + 英文动作和说听关系（后期配音）
  + 人群纪律（常量）
  + 负向条款（常量）
  同一份分镜 → 永远生成同一段 prompt，可复现、可 diff。

不自作聪明的地方：
  · 不翻译 action（翻译是 LLM 的活；没有 action_en 就如实报告缺口）
  · 不补写角色（canon 里没有的名字 → 报错，不猜）
"""
from __future__ import annotations

import json
import os
import re
import sys

from ..common import paths
from . import assets

HERE = os.path.dirname(os.path.abspath(__file__))
CANON_PATH = os.path.join(HERE, "canon.json")

# ---------- 固定词表 ----------
STYLE_ANCHOR = (
    "Chinese characters with East Asian faces, photorealistic live-action cinematic footage, "
    "real human skin texture, natural skin pores, cinematic color grade, "
    "35mm film look, shallow depth of field"
)
# 出「引导图（静帧）」时用：没有运动句，否则模型会试图画动作导致构图散
STILL_ANCHOR = (
    "Chinese characters with East Asian faces, photorealistic live-action film still, "
    "real human skin texture, natural skin pores, cinematic color grade, "
    "35mm film look, shallow depth of field, sharp focus, crisp fine detail"
)

NEGATIVE = (
    "no anime, no illustration, no 3d render, no cartoon, no CGI look, "
    "no plastic skin, no extra fingers, no watermark, no text overlay, "
    "no children, no stylized hair, no extra hands, no deformed hands, "
    # ⭐ S10 的手被模型发挥出伤口和血迹（触发平台审核，也毁画面）
    "no blood, no gore, no open wounds"
)
CROWD_RULE = (
    "Crowd discipline: at most FOUR background people, each with a different posture and "
    "none looking at the camera; background people stay in place across the shot."
)
HAND_RULE = ("anatomy lock: the person has exactly two hands and two arms, five fingers per hand; " + "any object is held by two hands at most; no third hand, no extra limbs")

# LOCATION_ANCHORS holds environment only. See P7.md for prop confirmation.
PROP_ANCHORS = {
    "LOC_ER_ROOM": [{
        "name": "desk",
        "appearance": "The same small light-coloured wooden desk with thin metal legs and papers spread across its surface.",
        "forbidden": "No blue tabletop, no attached drawer pedestal.",
        "when": "when visible",
        "confirmed_from": "201/S1",
    }],
}

LOCATION_ANCHORS = {
    "LOC_ER_ROOM": "the gray glass-fronted cabinet, stretcher bed, blue stripe on the wall and windowless walls",
    "LOC_CORRIDOR_HOSPITAL": "white walls, blue stripe and wooden doors",
    "LOC_AIRPORT": "the departures hall, electronic information screens, check-in counters and glass curtain wall",
    "LOC_CABIN": "airplane seats, cabin windows and overhead luggage bins",
}

SCENE_EN = {"LOC_S1_ROOM":"a Chinese high school classroom at night","LOC_S1_HALL":"a school corridor at night",
    "LOC_AFT_LAV": "the aft aircraft lavatory vestibule",
    "LOC_ER_ROOM": "a hospital examination room",
    "LOC_CORRIDOR_HOSPITAL": "a hospital corridor",
    "LOC_AIRPORT": "an airport terminal hall",
    "LOC_CABIN": "an airplane cabin",
    "LOC_CLASSROOM_NIGHT": "a school classroom at night",
    "LOC_CLASSROOM_OFF": "a dark school classroom",
    "LOC_BEDROOM": "a small bedroom",
    "LOC_MORGUE": "a hospital morgue",
    "LOC_RESTROOM": "a public restroom",
    "LOC_CORRIDOR_SCHOOL": "a school corridor",
    "LOC_APARTMENT_BLOCK": "a residential apartment block",
    "LOC_STAIRCASE": "a stairwell",
    "LOC_SCHOOL_EXTERIOR": "a school campus exterior",
    "LOC_NETIZEN_HOME": "a stranger's apartment",
    "LOC_MONITOR_ROOM": "a security monitor room",
    "LOC_DOCTOR_DOOR": "a doctor's apartment door",
    "LOC_DOCTOR_LIVING": "a doctor's living room",
}

SHOT_SIZE_EN = {
    # 每条都写成"机位距离 + 取景范围"，光写 shot size 模型不听（实测）
    "大远景": "extremely wide shot, camera far away across the building, people tiny in the frame, "
              "the whole space visible",
    "远景": "wide shot, camera about six meters away, full bodies visible with space around them, "
            "the whole room in frame",
    "全景": "wide shot, camera about four meters away, both people visible from head to knees, "
            "the whole examination room in frame, plenty of space above their heads",
    "中景": "medium shot, camera about two meters away, framed from the waist up, "
            "the upper body fills the lower half of the frame",
    "近景": "medium close-up, camera about one and a half meters away, head and shoulders in frame, "
            "the face occupies about a third of the frame height",
    "特写": "close-up, camera about one meter away, the face fills most of the frame",
    "大特写": "extreme close-up, a single facial detail or the eyes fill the frame",
}
# 运镜的负向：明确禁止它不该做的事（2026-12-12 加，之前完全没约束）
CAMERA_NEG = {
    "推": "no zoom out, no pull-back, no pan, no handheld shake, the camera only moves forward",
    "拉": "no push-in, no pan, no handheld shake, the camera only moves backward",
    "摇": "no zoom, no push-in, no dolly, the camera only rotates in place",
    "移": "no zoom, no push-in, no rotation, the camera only slides sideways",
    "跟": "no zoom, no push-in, no rotation, the camera only follows the subject",
    "手持": "no zoom, no dolly, no smooth gimbal glide, only slight handheld sway",
}

CAMERA_MOVE_EN = {
    "固定": "The camera remains on a fixed tripod throughout",
    "推": "slow push-in",
    "拉": "slow pull-back",
    "摇": "slow pan",
    "移": "lateral tracking move",
    "跟": "follow tracking shot",
    "手持": "handheld slight sway",
}
LAYER_STYLE = {
    "outer": "",  # 现实层：不加额外修饰
    "inner": "inside a story-telling reconstruction, slightly heightened atmosphere",
}


def load_canon(path: str = CANON_PATH) -> dict:
    if not os.path.exists(path):
        raise FileNotFoundError(f"缺少正典外形表: {path}")
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    return {k: (v.get("canon") if isinstance(v, dict) else v) for k, v in raw.items()}


PROMPT_MIN, PROMPT_MAX = 300, 4000
CAST_EN = {"周正（第一季）":"Zhou Zheng","苏磊（第一季）":"Su Lei","方静（第一季）":"Fang Jing","墨镜女乘客":"the woman in red", "男乘客":"the man in green", "王东": "Wang Dong", "杨间": "Yang Jian", "医生": "the doctor", "安检员": "the security officer", "万德路": "Wan Delu"}


def _blocking(names, action):
    # Picture order stays fixed even when the reverse angle swaps screen sides.
    for i, name in enumerate(names, 1):
        label = CAST_EN.get(name)
        if label:
            match = re.search(re.escape(label) + r"\s+(?:(?:sits|stands|is) )?(?:(?:on|at|in) the )?(left|right)\b",
                              action, re.I)
            if match:
                return i if match[1].lower() == "left" else 3 - i
    return 1


def compile_prompt(shot: dict, canon: dict, model: str = "minimax_h3", still: bool = False) -> dict:
    """编译单个镜头。返回提示词包；缺料进 `gaps`，不静默糊过去。"""
    gaps: list[str] = []

    # 1) 镜头语言
    size_cn = (shot.get("shot_size") or "").strip()
    move_cn = (shot.get("camera_move") or "").strip()
    size_en = SHOT_SIZE_EN.get(size_cn)
    move_en = CAMERA_MOVE_EN.get(move_cn)
    if not size_en:
        gaps.append(f"景别「{size_cn}」不在词表里")
    if not move_en:
        gaps.append(f"运镜「{move_cn}」不在词表里")

    # 2) 场景
    loc = (shot.get("location") or "").strip()
    plate, plate_key = assets.plate_for(loc, shot.get("location_id") or "")
    if not loc:
        gaps.append("location 为空")
    if not plate:
        gaps.append(f"定场图未匹配（{plate_key}）")

    annotated = "scene_id" in shot
    if annotated:
        from ..continuity import constraints, wardrobe
        environment, props = constraints(shot, gaps)

    # 3) 角色正典（逐字）
    cast = [c for c in (shot.get("characters") or []) if assets.needs_ref(c)]
    refs, definitions, retention, names = [], [], [], []
    for name in cast:
        key = assets.normalize(name)
        ref, reason = assets.pick_ref(name, size_cn, move_cn)
        if not ref:
            gaps.append(f"角色「{name}」缺图")
            continue
        refs.append({"role": f"character:{key}", "path": ref, "reason": reason})
        names.append(key)
        i = len(refs)
        text = canon.get(key) or canon.get(name)
        if annotated:
            text = wardrobe(shot, key, text)
        if not text or not text.isascii():
            gaps.append(f"角色「{name}」缺英文正典外形")
            text = "the referenced person"
        if len(text) > 400:
            gaps.append(f"人设过长 {key}({len(text)})")
        label = CAST_EN.get(key, "the person")
        definitions.append(f"<Subject {i}> is {label} in <Picture {i}>: {text.rstrip('.')}.")
        retention.append(f"<Subject {i}> fully_preserved: face, hairstyle, clothing and body type.")

    scene = SCENE_EN.get(shot.get("location_id"), loc if loc and loc.isascii() else "the reference setting")
    if plate:
        refs.append({"role": "plate", "path": plate})
        i = len(refs)
        definitions.append(f"<Subject {i}> is {scene} in <Picture {i}>.")
        anchors = environment if annotated else LOCATION_ANCHORS.get(shot.get("location_id"))
        if anchors:
            setting = re.sub(r"^(a|an|the) ", "", scene)
            retention.append(
                f"<Subject {i}> partially_preserved: The exact same {setting} as <Picture {i}>. "
                f"Preserve {anchors}. Only camera position, framing and perspective may change. "
                "Do not introduce new furniture, windows or wall decorations.")
            for prop in () if annotated else PROP_ANCHORS.get(shot.get("location_id"), ()):
                retention[-1] += (
                    f" {prop['name'].capitalize()} continuity ({prop['when']} only): "
                    f"{prop['appearance']} {prop['forbidden']}")
        else:
            retention.append(f"<Subject {i}> partially_preserved: keep architecture, furnishings, palette and lighting. Camera position and composition may change.")

    if annotated:
        retention.extend(props)
    composition = (shot.get("composition_en") or "").strip()
    beats = [] if still else shot.get("motion_beats") or []
    action = (shot.get("action_en") or "").strip()
    if any(r.get("id") == "phone" and r.get("approved") and
           r["position"] == "raised left hand" for r in shot.get("prop_refs", [])):
        # Keep the archived action intact while compiling the approved pose.
        old, new = "Raises his phone to his right ear", "Raises his phone in his left hand"
        action = action.replace(old, new)
        beats = [dict(b, action_en=b.get("action_en", "").replace(old, new)) for b in beats]
    source = "action_en"
    if still and composition:
        action, source = composition, "composition_en"
    elif beats:
        source = "motion_beats"
        timed = []
        last = 0
        for beat in beats:
            try:
                start, end = float(beat["start"]), float(beat["end"])
                body = beat["action_en"].strip()
                if not (last <= start < end < float("inf") and body and body.isascii()):
                    raise ValueError
            except (KeyError, TypeError, AttributeError, ValueError):
                gaps.append("motion_beats 时间或英文动作无效")
                continue
            timed.append(f"[{start:g}-{end:g}s] {body}")
            last = end
        action = "\n".join(timed)
    if not action or not action.isascii():
        action = (shot.get("action") or "").strip()
        source = "action"
        if not action or not action.isascii():
            gaps.append("缺英文动作 action_en")
            action, source = "", "缺"
    if composition and not still:
        source = "composition_en+" + source
        action = composition.rstrip(".") + (". " if not beats else ".\n") + action

    lines = shot.get("lines") or shot.get("dialogue") or []
    speakers = [assets.normalize(d.get("speaker") or "") for d in lines]
    turns = list(dict.fromkeys(names.index(k) + 1 for k in speakers if k in names))
    n = len(names)
    count = {0: "No people", 1: "One person", 2: "Two people"}.get(n, f"{n} people")
    blocking = f"Show {count.lower()}, each only once."
    if _has_crowd(shot):
        count, blocking = f"{n} principal characters with a crowd", CROWD_RULE
    elif n == 1:
        blocking = f"Show exactly one person, <Subject 1> alone in the frame, no other people in view. Nobody in the background."
    elif n == 2:
        left = _blocking(names, action)
        blocking = (f"Exactly two people, <Subject {left}> on the left and <Subject {3-left}> on the right, "
                    "clearly separated, each appearing only once. Nobody else.")
    if shot.get("require_full_face"):
        blocking += " Keep every face fully framed from forehead to chin throughout the shot."
    performance = ""
    if len(turns) > 1:
        order = ", then ".join(f"<Subject {i}>" for i in turns)
        performance = f"{order} take turns mouthing lines while the others listen."
    elif turns:
        performance = f"<Subject {turns[0]}> mouths the lines silently."
        if n == 2:
            performance += f" <Subject {3-turns[0]}> listens."
    elif n and any(k and k not in ("旁白", "内心") for k in speakers):
        performance = "The visible cast listens silently to an offscreen speaker."

    summary = f"{count} in {scene}."
    if shot.get("composition_en") and n == 1:
        summary = f"Solo portrait in {scene}."
    elif performance:
        summary = f"{count} in {scene} during a conversation."
    elif action and not beats:
        summary = f"{count} in {scene}: " + re.split(r"(?<=[.!?])\s+", action)[-1].rstrip(".") + "."
    hand_rule, negative = HAND_RULE, NEGATIVE
    if any(r.get("id") == "dead_hand" and r.get("visibility") for r in shot.get("prop_refs", [])):
        hand_rule = ("Each person has exactly two arms and two hands with five fingers each. "
                     "Show exactly one separate pale hand prop with five fingers, "
                     "distinct from the cast and without a visible wound or attached body.")
        negative = negative.replace("no extra hands, ", "")
        summary = f"{count} in {scene} during a supernatural attack."
    detail = [size_en, None if still else move_en, blocking, performance, action,
              STILL_ANCHOR if still else STYLE_ANCHOR, LAYER_STYLE.get(shot.get("layer")),
              hand_rule if n else None, negative, None if still else CAMERA_NEG.get(move_cn)]
    description = "[Shot 1] " + ". ".join(x.rstrip(".") for x in detail if x) + "."
    prompt = "\n\n".join([
        "subject_definitions:\n" + "\n".join(definitions),
        "summary:\n" + summary,
        "retention_analysis:\n" + "\n".join(retention),
        "detailed_description:\n" + description,
        "overall_soundscape:\nQuiet indoor room tone only. No voices, speech or dialogue.",
        "non_diegetic_music:\nNone.",
    ])

    # 参数契约：references 是正名，refs 是兼容别名（历史上脚本取错过）
    return {
        "model": model,
        "prompt": prompt,
        "refs": refs,
        "negative": "",  # H3 把负向写进正文，这里留空以示区别
        "params": {
            "景别": size_cn, "景别_en": size_en,
            "运镜": move_cn, "运镜_en": move_en,
            "duration": shot.get("duration_sec"),
            "width": paths.WIDTH, "height": paths.HEIGHT, "fps": paths.FPS,
        },
        "references": refs,
        "consistency": {"plate": plate_key if plate else None, "characters": list(cast)},
        "provenance": {
            "canon_keys": [assets.normalize(c) for c in cast],
            "action_source": source,
        },
        "gaps": gaps,
        "length": len(prompt),
    }


def _has_crowd(shot: dict) -> bool:
    return any(assets.is_group(c) for c in (shot.get("characters") or []))


def validate(pack: dict, shot: dict) -> list[str]:
    """编译产物的硬校验：不是「包含某个词就过」，而是逐项对账。"""
    issues = list(pack.get("gaps") or [])
    prompt = pack["prompt"]
    params = pack["params"]

    if params.get("景别_en") and params["景别_en"] not in prompt:
        issues.append(f"景别词「{params['景别_en']}」没进 prompt")
    if params.get("运镜_en") and params["运镜_en"] not in prompt:
        issues.append(f"运镜词「{params['运镜_en']}」没进 prompt")
    for i, ref in enumerate(pack["references"], 1):
        if not any(line.startswith(f"<Subject {i}> is ") and f"<Picture {i}>" in line
                   for line in prompt.splitlines()):
            issues.append(f"参考图 {i} 未绑定")
    if not prompt.isascii():
        issues.append("prompt 非英文 ASCII")
    if not PROMPT_MIN <= len(prompt) <= PROMPT_MAX:
        issues.append(f"prompt 长度异常（{len(prompt)} 字符）")
    if "no anime" not in prompt:
        issues.append("缺负向条款")
    return issues


def compile_chapter(chapter: int, model: str = "minimax_h3") -> dict:
    from . import storyboard

    data, path = storyboard.load(chapter)
    canon = load_canon()
    packs = []
    for shot in data.get("shots", []):
        pack = compile_prompt(shot, canon, model)
        pack["idx"] = shot.get("idx")
        pack["issues"] = validate(pack, shot)
        packs.append(pack)
    return {"chapter": chapter, "source": path, "packs": packs}


def main(argv):
    chapter = int(argv[0]) if argv else 1
    out = compile_chapter(chapter)
    packs = out["packs"]
    bad = [p for p in packs if p["issues"]]
    print(f"=== 第 {chapter} 章编译：{len(packs)} 镜，{len(bad)} 镜有问题 ===")
    ls = [p["length"] for p in packs]
    print(f"prompt 长度: 最短 {min(ls)} / 最长 {max(ls)} / 平均 {sum(ls)//len(ls)}")
    shown = 0
    for p in packs[:3]:
        print(f"\n--- S{p['idx']}（{p['length']} 字符）")
        print(p["prompt"][:500])
    for p in bad[:5]:
        print(f"\n!! S{p['idx']}: " + "；".join(p["issues"][:4]))
    if "-o" in argv:
        dst = os.path.join(paths.CHAPTER_OUT[chapter], "prompt_packs.json")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        json.dump(out, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(f"\n已写 {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

