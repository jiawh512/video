"""用 Qwen-Image-Edit 出构图图：底图=定场图，参考=角色卡，身份来自卡而不是文字。

    python -m film.guides_edit 201 3        # 出 S3 的构图（首帧）

产物：temp/shot_NNN_guide_a.png（和 guides.py 一致的命名，--pick 后成为 _guide.png）
"""
import os
import shutil
import sys

from ..common import paths
from ..stage2_prompts import assets, compile as comp, storyboard

sys.path.insert(0, paths.PROJECT)
sys.path.insert(0, paths.T2V)
from comfyui_api import ComfyUIClient  # noqa: E402

OUT_DIR = paths.COMFY_OUTPUT
IN_DIR = r"E:\Comfy-Desktop\ComfyUI-Shared\input"


def build_edit(base_img, ref_imgs, prompt, seed, prefix):
    """image1=底图（场景），image2/3=角色参考，按 Qwen-Image-Edit 2511 管线。"""
    wf = {
        "5": {"class_type": "UNETLoader", "inputs": {
            "unet_name": "qwen_image_edit_2511_bf16.safetensors", "weight_dtype": "fp8_e4m3fn"}},
        "6": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": "qwen_2.5_vl_7b_fp8_scaled.safetensors", "type": "qwen_image",
            "device": "default"}},
        "10": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_vae.safetensors"}},
        "18": {"class_type": "LoadImage", "inputs": {"image": base_img, "upload": "image"}},
        "37": {"class_type": "FluxKontextImageScale", "inputs": {"image": ["18", 0]}},
        "8": {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {
            "clip": ["6", 0], "prompt": prompt, "vae": ["10", 0], "image1": ["37", 0]}},
        "9": {"class_type": "TextEncodeQwenImageEditPlus", "inputs": {
            "clip": ["6", 0], "prompt": "", "vae": ["10", 0], "image1": ["37", 0]}},
        "19": {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {
            "conditioning": ["8", 0], "reference_latents_method": "index_timestep_zero"}},
        "20": {"class_type": "FluxKontextMultiReferenceLatentMethod", "inputs": {
            "conditioning": ["9", 0], "reference_latents_method": "index_timestep_zero"}},
        "26": {"class_type": "LoraLoaderModelOnly", "inputs": {
            "model": ["5", 0],
            "lora_name": "Qwen_Image_Edit_2511_Lightning_4步加速Lora_fp32.safetensors",
            "strength_model": 1.0}},
        "27": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["26", 0], "shift": 3.1}},
        "28": {"class_type": "CFGNorm", "inputs": {"model": ["27", 0], "strength": 1.0}},
        "11": {"class_type": "VAEEncode", "inputs": {"pixels": ["37", 0], "vae": ["10", 0]}},
        "1": {"class_type": "KSampler", "inputs": {
            "model": ["28", 0], "positive": ["19", 0], "negative": ["20", 0],
            "latent_image": ["11", 0], "seed": seed, "steps": 4, "cfg": 1.0,
            "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "15": {"class_type": "VAEDecode", "inputs": {"samples": ["1", 0], "vae": ["10", 0]}},
        "31": {"class_type": "SaveImage", "inputs": {"images": ["15", 0], "filename_prefix": prefix}},
    }
    # 角色参考挂到 image2/3
    for i, name in enumerate(ref_imgs[:2], start=2):
        wf[str(40 + i)] = {"class_type": "LoadImage", "inputs": {"image": name, "upload": "image"}}
        wf[str(50 + i)] = {"class_type": "FluxKontextImageScale",
                           "inputs": {"image": [str(40 + i), 0]}}
        for enc in ("8", "9"):
            wf[enc]["inputs"][f"image{i}"] = [str(50 + i), 0]
    return wf


def main(argv) -> int:
    if len(argv) < 2:
        print("用法: python -m film.guides_edit <章节> <镜号> [--pick]")
        return 2
    chapter, idx = int(argv[0]), int(argv[1])
    pick = "--pick" in argv

    data, _ = storyboard.load(chapter)
    shot = next((s for s in data["shots"] if int(s["idx"]) == idx), None)
    if not shot:
        print(f"[FAIL] 没有 S{idx}")
        return 2

    canon = comp.load_canon()
    pack = comp.compile_prompt(shot, canon, still=True)
    plate, _ = assets.plate_for(shot.get("location", ""), shot.get("location_id") or "")
    if not plate:
        print("[FAIL] 这镜没有定场图")
        return 2

    refs = []
    for name in (shot.get("characters") or [])[:2]:
        r, _ = assets.pick_ref(name, shot.get("shot_size", ""), shot.get("camera_move", ""))
        if r:
            refs.append(os.path.basename(r))
    if not refs:
        print("[WARN] 没有角色卡，退回纯文字描述")

    # 提示词：以 Edit 的方式描述"把人放进场景 + 保持身份"
    lines = [pack["prompt"]]
    if refs:
        who = []
        for i, name in enumerate((shot.get("characters") or [])[:2], start=2):
            who.append(f"the person in image {i} ({assets.normalize(name)})")
        lines.append(
            "Place " + " and ".join(who) +
            " into this scene, keeping their exact faces, hairstyles and clothing from the "
            "reference images; match the lighting, perspective and depth of field of the scene; "
            "photorealistic live-action film still, 35mm lens, natural skin texture, no text")
    prompt = ", ".join(lines)

    client = ComfyUIClient(paths.COMFY_HOST)
    if not client.is_server_running():
        print("[FAIL] ComfyUI 未运行")
        return 1

    base = os.path.basename(plate)
    if not os.path.exists(os.path.join(IN_DIR, base)):
        shutil.copy2(plate, os.path.join(IN_DIR, base))

    wf = build_edit(base, refs, prompt, seed=20261213 + idx, prefix=f"guide_edit_{chapter}_{idx:03d}")
    pid = client.queue_prompt(wf)["prompt_id"]
    hist = client.wait_for_completion(pid, timeout=900)
    src = None
    for out in (hist.get("outputs") or {}).values():
        for img in (out.get("images") or []):
            p = os.path.join(OUT_DIR, img.get("subfolder", ""), img["filename"])
            if os.path.exists(p):
                src = p
                break
        if src:
            break
    if not src:
        print("[FAIL] 没拿到图")
        return 1

    dst = paths.shot_temp(chapter, idx, "_guide_edit.png")
    shutil.copy2(src, dst)
    print(f"[OK] {dst}")
    if pick:
        shutil.copy2(src, paths.shot_temp(chapter, idx, "_guide.png"))
        print(f"[PICK] -> shot_{idx:03d}_guide.png")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
