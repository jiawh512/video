"""建卡流程（stage2 的前置一步）：清点 + 一键补建。

    python -m film assets 201           # 清点：这集需要哪些角色卡/场景图，谁缺
    python -m film assets 201 --build   # 缺什么补什么（角色卡走 canon 词条，场景图走 PLATES）

规矩（和 check 的闸门对齐）：
    角色要么有卡，要么被显式标成 extras（路人，不需要身份）；
    场景要么有定场图，要么是内层镜（可接受）。
    canon 词条是角色卡的原料——没词条就拒绝生成，逼着先把人设写清楚。
"""
import os
import sys

from ..common import paths
from ..common import records
from ..stage2_prompts import assets, compile as comp, storyboard
from .gen_scene_plates import PLATES as SCENE_PLATES


def inventory(chapter: int) -> dict:
    data, _ = storyboard.load(chapter)
    canon = comp.load_canon()
    chars, scenes, extras = {}, {}, set()
    for s in data.get("shots", []):
        for c in (s.get("characters") or []):
            if assets.needs_ref(c):
                chars.setdefault(assets.normalize(c), []).append(int(s["idx"]))
        for e in (s.get("extras") or []):
            extras.add(e)
        loc, lid = s.get("location"), s.get("location_id")
        plate, key = assets.plate_for(loc or "", lid or "")
        if lid:
            scenes.setdefault(lid, {"loc": loc, "shots": [], "plate": plate, "key": key})
            scenes[lid]["shots"].append(int(s["idx"]))
    # 动作里提到、但既没建卡也没标 extras 的人 —— 和 check 用同一套判定
    unclassified = {}
    for st in data.get("shots", []):
        act = st.get("action") or ""
        named = [c for c in (st.get("characters") or [])] + [e for e in (st.get("extras") or [])]
        for noun in storyboard.PERSON_NOUNS:
            key = storyboard.PERSON_ALIAS.get(noun, noun)
            if noun in act and not any(key in n or noun in n for n in named):
                unclassified.setdefault(noun, []).append(int(st["idx"]))

    rows = []
    for name, idxs in sorted(chars.items()):
        ref = assets.base_ref(name)
        rows.append({
            "kind": "角色", "name": name, "shots": idxs,
            "have": os.path.exists(ref) if ref else False,
            "canon": bool(canon.get(name) or canon.get(name + "·Q版")),
            "buildable": name in SCENE_PLATES or bool(canon.get(name)),
        })
    for lid, info in sorted(scenes.items()):
        rows.append({
            "kind": "场景", "name": f"{lid}（{info['loc']}）", "shots": info["shots"],
            "have": bool(info["plate"]),
            "canon": lid in SCENE_PLATES,
            "buildable": lid in SCENE_PLATES,
        })
    return {"rows": rows, "extras": sorted(extras), "unclassified": unclassified,
            "chapter": chapter}


def report(inv: dict) -> bool:
    rows = inv["rows"]
    print(f"\n=== 第 {inv['chapter']} 章 · 建卡清点 ===")
    missing = [r for r in rows if not r["have"]]
    for r in rows:
        flag = "✅" if r["have"] else ("🟡 可建" if r["buildable"] else "❌ 无原料")
        print(f"  {flag} {r['kind']} {r['name']:<22} 影响 {len(r['shots']):>2} 镜"
              + ("" if r["have"] else f"   canon={'有' if r['canon'] else '缺'}"))
    unc = inv.get("unclassified") or {}
    if unc:
        print("\n  ❌ 动作里出现、但没归类的人（要么写进 characters 建卡，要么写进 extras 当路人）：")
        for name, idxs in sorted(unc.items(), key=lambda x: -len(x[1])):
            print(f"     {name:<8} 影响 {len(idxs):>2} 镜  {idxs[:8]}")
    if inv["extras"]:
        print(f"  路人（不需建卡）：{'、'.join(inv['extras'])}")
    if unc:
        print("\n先归类上面这些人，再谈建卡")
        return False
    if missing:
        buildable = [r for r in missing if r["buildable"]]
        blocked = [r for r in missing if not r["buildable"]]
        print(f"\n缺 {len(missing)} 项：可建 {len(buildable)}，缺原料 {len(blocked)}")
        if blocked:
            print("  缺原料的（先写 canon 词条 / PLATES 场景描述）：" + "、".join(r["name"] for r in blocked))
        print("  补建：python -m film assets %d --build" % inv["chapter"])
        return False
    print("\n全部齐备 ✅")
    return True


def build(chapter: int) -> int:
    import shutil

    sys.path.insert(0, paths.PROJECT)
    sys.path.insert(0, paths.T2V)
    from comfyui_api import ComfyUIClient, build_character_workflow

    client = ComfyUIClient(paths.COMFY_HOST)
    if not client.is_server_running():
        print("[FAIL] ComfyUI 未运行")
        return 1
    out_root = os.path.join(os.path.dirname(assets.CHAR_ROOT), "photo") if hasattr(assets, "CHAR_ROOT") else None
    inv = inventory(chapter)
    canon = comp.load_canon()
    made = 0
    for r in inv["rows"]:
        if r["have"] or not r["buildable"]:
            continue
        if r["kind"] == "角色":
            text = (canon.get(r["name"]) or {}).get("canon") or ""
            if not text:
                print(f"  [SKIP] {r['name']}：没有 canon 词条")
                continue
            prompt = ("photorealistic Chinese person, " + text +
                      ", upper body, three-quarter view, cinematic film still, "
                      "natural skin texture, soft key light, plain background, no text")
            wf = build_character_workflow(
                positive_prompt=prompt, unet_name="z_image_turbo_bf16.safetensors",
                clip_name="qwen_3_4b.safetensors", vae_name="Z-image-vae.safetensors",
                width=1024, height=1344, seed=20261212 + made, steps=8, cfg=1.0,
                filename_prefix=f"card_{made}")
            pid = client.queue_prompt(wf)["prompt_id"]
            hist = client.wait_for_completion(pid, timeout=900)
            src = None
            for out in (hist.get("outputs") or {}).values():
                for img in (out.get("images") or []):
                    p = os.path.join(paths.COMFY_OUTPUT, img.get("subfolder", ""), img["filename"])
                    if os.path.exists(p):
                        src = p
                        break
                if src:
                    break
            if not src:
                print(f"  [FAIL] {r['name']} 生成失败")
                continue
            d = assets.character_dir(r["name"])
            os.makedirs(d, exist_ok=True)
            dst = os.path.join(d, f"{assets.normalize(r['name'])}_参考图_v2.png")
            shutil.copy2(src, dst)
            print(f"  [OK] 角色卡 {r['name']} -> {dst}")
            records.log_event(chapter, "建卡", f"{r['name']} 参考图")
            made += 1
    print(f"\n补建完成 {made} 项")
    return 0


def main(argv) -> int:
    if not argv:
        print("用法: python -m film assets <章节号> [--build]")
        return 2
    args = [a for a in argv if not a.startswith("--")]
    chapter = int(args[0])
    if chapter not in paths.CHAPTER_STORY:
        print(f"[FAIL] 没有第 {chapter} 章的登记")
        return 2
    inv = inventory(chapter)
    ok = report(inv)
    if "--build" in argv:
        build(chapter)
        inv = inventory(chapter)
        ok = report(inv)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
