"""生成镜头的「引导图（首帧静帧）」——给 render.py 锁构图用。

    python -m film guides 1 8            # 为 S8 出 3 个候选
    python -m film guides 1 8 --pick b   # 选 b 作为引导图 -> temp/shot_008_guide.png
    python -m film guides 1 1-10         # 批量

为什么要有这一步：
    ref2va 的参考图只锁人物身份，构图由模型自由决定（实测 S8 要全景却给了近景）。
    先用 T2I 出静帧，构图对不对**在 10 秒一张的阶段就能看出来**，
    比渲完 5 分钟才发现便宜两个数量级。

产物：
    <CHAPTER_OUT>/temp/shot_NNN_guide_a.png / _b / _c   （候选）
    <CHAPTER_OUT>/temp/shot_NNN_guide.png                （选定后 render.py 自动使用）
"""
import argparse
import os
import shutil
import sys
import time

from ..common import paths
from ..stage2_prompts import compile as comp, storyboard

sys.path.insert(0, paths.PROJECT)
sys.path.insert(0, paths.T2V)

from comfyui_api import ComfyUIClient, build_character_workflow  # noqa: E402

UNET = "z_image_turbo_bf16.safetensors"
CLIP = "qwen_3_4b.safetensors"
VAE = "Z-image-vae.safetensors"
OUTPUT_DIR = paths.COMFY_OUTPUT

LABELS = "abcde"


def parse_sel(sel: str, total: int) -> list[int]:
    if sel == "all":
        return list(range(1, total + 1))
    out = []
    for part in sel.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.extend(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


def main(argv) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("chapter", type=int)
    ap.add_argument("shots", nargs="?", default="all")
    ap.add_argument("--n", type=int, default=3, help="每镜出几张候选")
    ap.add_argument("--pick", default="", help="把哪一张（a/b/c）作为引导图")
    ap.add_argument("--end", action="store_true", help="出尾帧图（用 action_end 描述）")
    ap.add_argument("--seed", type=int, default=20261210)
    ap.add_argument("--steps", type=int, default=8)
    a = ap.parse_args(argv)

    client = ComfyUIClient(paths.COMFY_HOST)
    if not client.is_server_running():
        print("[FAIL] ComfyUI 未运行")
        return 2

    canon = comp.load_canon()
    data, _ = storyboard.load(a.chapter)
    shots = {int(s["idx"]): s for s in data.get("shots", [])}
    targets = parse_sel(a.shots, len(shots))

    os.makedirs(paths.CHAPTER_OUT[a.chapter], exist_ok=True)
    tmpdir = os.path.join(paths.CHAPTER_OUT[a.chapter], "temp")
    os.makedirs(tmpdir, exist_ok=True)

    for idx in targets:
        shot = shots.get(idx)
        if not shot:
            print(f"S{idx}: 分镜里没有这一镜，跳过")
            continue
        target = dict(shot)
        if a.end:
            if not (shot.get("action_end") or "").strip():
                print(f"S{idx}: 没有 action_end，跳过尾帧")
                continue
            target["action"] = shot["action_end"]
        pack = comp.compile_prompt(target, canon, still=True)
        prompt = pack["prompt"]
        print(f"\n[S{idx}] {shot.get('shot_size')} / {shot.get('location')} "
              f"{len(prompt)} 字符" + (f"  缺口 {pack['gaps'][:2]}" if pack.get("gaps") else ""))

        best = None
        for i in range(a.n):
            label = LABELS[i]
            prefix = f"guide_{a.chapter}_{idx:03d}{'_end' if a.end else ''}_{label}"
            t0 = time.time()
            try:
                wf = build_character_workflow(
                    positive_prompt=prompt,
                    unet_name=UNET, clip_name=CLIP, vae_name=VAE,
                    width=paths.WIDTH, height=paths.HEIGHT,
                    seed=a.seed + i * 977, steps=a.steps, cfg=1.0,
                    filename_prefix=prefix,
                )
                pid = client.queue_prompt(wf)["prompt_id"]
                hist = client.wait_for_completion(pid, timeout=600)
            except Exception as e:  # noqa: BLE001
                print(f"  [{label}] 失败 {type(e).__name__}: {str(e)[:100]}")
                continue
            got = None
            for node_out in (hist.get("outputs") or {}).values():
                for img in (node_out.get("images") or []):
                    src = os.path.join(OUTPUT_DIR, img.get("subfolder", ""), img["filename"])
                    if os.path.exists(src):
                        got = src
                        break
                if got:
                    break
            if not got:
                print(f"  [{label}] 没有输出")
                continue
            dst = os.path.join(tmpdir, f"shot_{idx:03d}_guide{'_end' if a.end else ''}_{label}.png")
            shutil.copy2(got, dst)
            print(f"  [{label}] → {os.path.basename(dst)}  {time.time()-t0:.0f}s")
            best = best or dst

        if a.pick and best:
            pick_idx = LABELS.index(a.pick)
            src = os.path.join(tmpdir, f"shot_{idx:03d}_guide{'_end' if a.end else ''}_{a.pick}.png")
            if os.path.exists(src):
                shutil.copy2(src, paths.shot_temp(a.chapter, idx, "_guide_end.png" if a.end else "_guide.png"))
                print(f"  [PICK] {a.pick} → shot_{idx:03d}_guide.png")
            else:
                print(f"  [PICK] 找不到 {pick_idx} 那一张")

    print("\n完成。选定后 render.py 会自动使用 shot_NNN_guide.png")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
