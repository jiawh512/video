"""Shot-local continuity constraints for annotated storyboards."""
import json
import re
from pathlib import Path

BIBLE = json.loads(Path(__file__).with_name("continuity_bible.json").read_text("utf8"))
CONFLICTS = {
    "phone": r"左耳|左手.{0,6}手机|手机.{0,6}左手|left (ear|hand)|两部手机|two phones",
    "case": r"黑色.{0,3}箱|软壳|black suitcase|soft.shell|two wheels|两轮",
    "desk": r"蓝色?桌|蓝色?的桌|blue (wooden )?(table|desk)|抽屉",
    "bag": r"(白|红)色?.{0,2}包|(white|red) (shoulder )?bag",
    "book": r"(红|白|绿)色?.{0,3}(封皮|封面|书)|(red|white|green) (book|cover)",
}


def apply_states(chapter, shots):
    states = BIBLE.get("shot_states", {}).get(str(chapter), {})
    for shot in shots:
        for key, entry in states.get(str(shot["idx"]), {}).items():
            refs = shot.setdefault("prop_refs", [])
            ref = next((r for r in refs if r["id"] == key), None)
            if ref is None:
                ref = dict(id=key, holder=BIBLE["props"][key]["owner"], visibility=False)
                refs.append(ref)
            pos = entry["state"]
            ref.update(state="calling" if pos.endswith("ear") else "held",
                       position=pos, hand="left" if "left" in pos else "right",
                       approved=entry["approved"]["state"])


def constraints(shot, gaps):
    scene = BIBLE["scenes"].get(shot["scene_id"])
    if not scene or shot["scene_id"] != shot.get("location_id"):
        gaps.append("scene_id 与定场图不一致")
    action = " ".join(shot.get(k) or "" for k in ("action", "action_en"))
    if "杨间" in shot.get("shoes_visible", []) and re.search(
        r"黑鞋|黑色.{0,3}鞋|black (shoes|sneakers)", action, re.I
    ):
        gaps.append("杨间鞋色冲突")
    lines, seen = [], set()
    for ref in shot.get("prop_refs", []):
        key = ref["id"]
        prop = BIBLE["props"].get(key)
        if not prop or key in seen or ref["state"] not in prop["states"]:
            gaps.append(f"{key} 未登记、重复或状态非法")
            continue
        seen.add(key)
        if key == "phone" and prop["lock"] and not ref.get("approved") and (
            ref["hand"] != "right" or ref["holder"] != prop["owner"]
            or (ref["state"] == "calling" and ref["position"] != "right ear")
        ):
            gaps.append("phone 持有人或左右侧冲突")
        if not ref["visibility"]:
            mention = {"phone": r"手机|\bphone\b", "book": r"翻书|书页|\bbook\b",
                       "case": r"行李箱|\bsuitcase\b", "bag": r"肩包|\bbag\b"}.get(key)
            if mention and re.search(mention, action, re.I):
                gaps.append(f"{key} 不可见但动作提及，请核对")

            continue
        if key in CONFLICTS and re.search(CONFLICTS[key], action, re.I):
            gaps.append(f"{key} 动作与外观或持握锁冲突")
        state = ref["state"]
        if key in ("case", "book") and (
            (state == "closed" and re.search(r"打开|opens?|opened", action, re.I)) or
            (state == "open" and re.search(r"合上|关上|closed|closes", action, re.I))
        ):
            gaps.append(f"{key} 开合冲突")
        parts = [f"{prop['count']} {prop['appearance']}", state, ref["position"]]
        if ref["holder"]:
            parts.append(ref["holder"])
        if ref["hand"]:
            parts.append(ref["hand"] + " hand")
        lines.append(", ".join(parts) + ".")
    return scene["environment"] if scene and shot.get("scene_visible", True) else None, lines


def wardrobe(shot, key, text):
    item = BIBLE["wardrobes"].get(key)
    if not item:
        return text
    parts = [item["identity"]]
    if key in shot.get("wardrobe_ids", []):
        parts.append(item["outfit"].rstrip("."))
        if key in shot.get("shoes_visible", []) and item["shoes"]:
            parts.append(item["shoes"])
    return ". ".join(parts)
