"""按角色分步生成首帧（构图图）：每步只加一个人，引用一张角色卡。

为什么分步：
    一次引用两张卡，模型会把同一张脸画两遍（实测出现"两个杨间"）
    分步 + 每步一张卡 → 人数正确、脸正确

    python -m film.guides_cast 201 1-4        # 出 S1-S4 的首帧
    python -m film.guides_cast 201 3 --pick   # 直接选用

产物：temp/shot_NNN_guide_cast.png（--pick 时覆盖 _guide.png）
"""
import os
import shutil
import sys

from ..common import paths
from ..stage2_prompts import assets, compile as comp, storyboard

sys.path.insert(0, paths.PROJECT)
sys.path.insert(0, paths.T2V)
from comfyui_api import ComfyUIClient  # noqa: E402

IN = r"E:\Comfy-Desktop\ComfyUI-Shared\input"
OUT_DIR = paths.COMFY_OUTPUT
DENOISE = 0.62


def _wf(base, ref, prompt, seed, prefix):
    wf = {
        "5": {"class_type": "UNETLoader", "inputs": {
            "unet_name": "qwen_image_edit_2511_bf16.safetensors", "weight_dtype": "fp8_e4m3fn"}},
        "6": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": "qwen_2.5_vl_7b_fp8_scaled.safetensors", "type": "qwen_image",
            "device": "default"}},
        "10": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_vae.safetensors"}},
        "26": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": ["5", 0],
            "lora_name": "Qwen_Image_Edit_2511_Lightning_4步加速Lora_fp32.safetensors",
            "strength_model": 1.0}},
        "27": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["26", 0], "shift": 3.1}},
        "28": {"class_type": "CFGNorm", "inputs": {"model": ["27", 0], "strength": 1.0}},
        "1": {"class_type": "KSampler", "inputs": {
            "model": ["28", 0], "positive": ["19", 0], "negative": ["20", 0],
            "latent_image": ["11", 0], "seed": seed, "steps": 4, "cfg": 1.0,
            "sampler_name": "euler", "scheduler": "simple", "denoise": DENOISE}},
        "15": {"class_type": "VAEDecode", "inputs": {"samples": ["1", 0], "vae": ["10", 0]}},
        "31": {"class_type": "SaveImage", "inputs": {"images": ["15", 0], "filename_prefix": prefix}},
        "8": {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {
            "clip": ["6", 0], "prompt": prompt, "vae": ["10", 0], "image1": ["37", 0],
            "image2": ["52", 0]}},
        "9": {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {
            "clip": ["6", 0], "prompt": "", "vae": ["10", 0], "image1": ["37", 0],
            "image2": ["52", 0]}},
        "19": {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {
            "conditioning": ["8", 0], "reference_latents_method": "index_timestep_zero"}},
        "20": {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {
            "conditioning": ["9", 0], "reference_latents_method": "index_timestep_zero"}},
        "18": {"class_type": "LoadImage", "inputs": {"image": base, "upload": "image"}},
        "37": {"class_type": "FluxKontextImageScale", "inputs": {"image": ["18", 0]}},
        "11": {"class_type": "VAEEncode", "inputs": {"pixels": ["37", 0], "vae": ["10", 0]}},
        "42": {"class_type": "LoadImage", "inputs": {"image": ref, "upload": "image"}},
        "52": {"class_type": "FluxKontextImageScale", "inputs": {"image": ["42", 0]}},
    }
    return wf


def run(client, wf, tag):
    pid = client.queue_prompt(wf)["prompt_id"]
    hist = client.wait_for_completion(pid, timeout=900)
    for out in (hist.get("outputs") or {}).values():
        for img in (out.get("images") or []):
            p = os.path.join(OUT_DIR, img.get("subfolder", ""), img["filename"])
            if os.path.exists(p):
                return p
    print(f"  [WARN] {tag} 没有输出")
    return None


def parse(sel, total):
    out = []
    for part in sel.split(","):
        if "-" in part:
            a, b = part.split("-")
            out.extend(range(int(a), int(b) + 1))
        elif part.strip():
            out.append(int(part))
    return out


def main(argv) -> int:
    if len(argv) < 2:
        print("用法: python -m film.guides_cast <章节> <1-4|all> [--pick]")
        return 2
    chapter = int(argv[0])
    sel = argv[1]
    pick = "--pick" in argv

    data, _ = storyboard.load(chapter)
    shots = {int(s["idx"]): s for s in data["shots"]}
    idxs = sorted(shots) if sel == "all" else parse(sel, len(shots))
    canon = comp.load_canon()

    client = ComfyUIClient(paths.COMFY_HOST)
    if not client.is_server_running():
        print("[FAIL] ComfyUI 未运行")
        return 1

    for idx in idxs:
        shot = shots[idx]
        plate, _ = assets.plate_for(shot.get("location", ""), shot.get("location_id") or "")
        if not plate:
            print(f"S{idx}: 没有定场图，跳过")
            continue
        base_name = os.path.basename(plate)
        if not os.path.exists(os.path.join(IN, base_name)):
            shutil.copy2(plate, os.path.join(IN, base_name))

        chars = [c for c in (shot.get("characters") or []) if assets.needs_ref(c)]
        # 定场图必须先放到 input
        base_cur = base_name
        who_desc = []
        for step, name in enumerate(chars, 1):
            ref, _ = assets.pick_ref(name, shot.get("shot_size", ""), shot.get("camera_move", ""))
            if not ref:
                continue
            ref_name = os.path.basename(ref)
            if not os.path.exists(os.path.join(IN, ref_name)):
                shutil.copy2(ref, os.path.join(IN, ref_name))
            clause = canon.get(assets.normalize(name)) or ""
            n_people = step
            prompt = (
                f"Add ONE more person into this room without changing the room, the lighting or the "
                f"camera angle: the person with the exact face from image 2, {clause}. "
                f"{'Keep the people already in the frame unchanged. ' if step > 1 else ''}"
                f"Exactly {n_people} {'person' if n_people == 1 else 'people'} in the frame, nobody else. "
                f"Scene action: {shot.get('action')}. "
                f"{shot.get('shot_size')}, photorealistic live-action film still, 35mm lens, "
                f"natural skin texture, no text, no watermark."
            )
            out = run(client, _wf(base_cur, ref_name, prompt, 20261214 + idx * 10 + step,
                                  f"cast_{chapter}_{idx:03d}_{step}"), f"S{idx} step{step}")
            if not out:
                break
            tmp_name = f"cast_{chapter}_{idx:03d}_{step}.png"
            shutil.copy2(out, os.path.join(IN, tmp_name))
            base_cur = tmp_name
            who_desc.append(name)

        if base_cur.startswith("cast_"):
            final = os.path.join(IN, base_cur)
            dst = paths.shot_temp(chapter, idx, "_guide_cast.png")
            shutil.copy2(final, dst)
            print(f"  [OK] S{idx} 首帧（{'+'.join(who_desc)}） -> {os.path.basename(dst)}")
            if pick:
                shutil.copy2(final, paths.shot_temp(chapter, idx, "_guide.png"))
                print(f"       [PICK] -> shot_{idx:03d}_guide.png")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
