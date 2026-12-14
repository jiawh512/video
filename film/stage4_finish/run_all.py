"""一条命令跑完一章/一集：check → preflight → 旁白 → 渲染 → 体检 → 档案。

    python -m film run 201                 一次跑完
    python -m film run 201 --check-only    只干跑校验，不渲染
    python -m film run 201 1-4             只跑指定镜
    python -m film run 201 --force-tts     重配旁白
    python -m film run 201 --no-qc         跳过体检

任一步失败立即停，不往下走。
"""
import os
import subprocess
import sys

from ..common import paths
from ..stage2_prompts import compile as comp, storyboard
from ..stage3_video import render as render_mod
from . import archive, preflight, qc_auto

TTS_PY = os.environ.get(
    "FILM_TTS_PY", r"D:\tools\index-tts\index-tts-main\.venv\Scripts\python.exe")


def _ids(sel, shots):
    if sel == "all":
        return sorted(int(s["idx"]) for s in shots)
    out = []
    for part in sel.split(","):
        if "-" in part:
            a, b = part.split("-")
            out.extend(range(int(a), int(b) + 1))
        elif part.strip():
            out.append(int(part))
    return out


def _banner(step, msg):
    print(f"\n{'=' * 8} {step} {msg} {'=' * 8}")


def main(argv) -> int:
    if not argv:
        print(__doc__)
        return 2
    chapter = int(argv[0])
    sel = "all"
    for a in argv[1:]:
        if not a.startswith("--"):
            sel = a
    check_only = "--check-only" in argv
    force_tts = "--force-tts" in argv
    no_qc = "--no-qc" in argv

    data, _ = storyboard.load(chapter)
    shots = data.get("shots", [])
    idxs = _ids(sel, shots)
    csv = ",".join(str(i) for i in idxs)

    # ① 结构校验
    _banner("1/6", "结构校验 check")
    res = storyboard.check(chapter)
    if not storyboard.report(res):
        print("[STOP] 结构校验未通过")
        return 1

    # ② 干跑参数
    _banner("2/6", "干跑参数 preflight")
    if preflight.main([str(chapter), csv]) != 0:
        print("[STOP] 干跑发现不合规参数")
        return 1

    if check_only:
        _banner("DONE", "只做校验，不渲染")
        return 0

    # ③ 旁白（缺的才配）
    _banner("3/6", "旁白 narrate")
    missing = [i for i in idxs if not os.path.exists(paths.shot_temp(chapter, i, ".mp3"))]
    if force_tts or missing:
        targets = idxs if force_tts else missing
        print(f"  需要配音 {len(targets)} 镜")
        cmd = [TTS_PY, "-m", "film.stage3_video.narrate", str(chapter),
               "--shots", ",".join(map(str, targets))]
        if force_tts:
            cmd.append("--force")
        r = subprocess.run(cmd, cwd=os.getcwd())
        if r.returncode != 0:
            print("[STOP] 旁白阶段返回非 0")
            return 1
    else:
        print("  旁白齐全，跳过")

    # ④ 渲染
    _banner("4/6", "渲染 render")
    if render_mod.main([str(chapter), csv]) != 0:
        print("[STOP] 渲染阶段失败")
        return 1

    # ⑤ 体检
    if not no_qc:
        _banner("5/6", "体检 qc")
        qc_auto.main([str(chapter), csv])

    # ⑥ 档案
    _banner("6/6", "档案 archive")
    try:
        d = archive.build(chapter)
        print(f"  已生成 {d}")
    except Exception as e:  # noqa: BLE001
        print(f"  [WARN] 档案失败: {str(e)[:100]}")

    _banner("DONE", f"第 {chapter} 章 {sel}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
