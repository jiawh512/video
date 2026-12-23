"""角色音色表：谁说话用哪个参考音色。

    python -m film voices         # 打印当前映射
"""
import json
import os

from ..common import paths

BASE = r"D:\tools\index-tts"
VOICES = {
    # 角色: 参考音色
    "旁白": os.path.join(BASE, "ref_yangjian.wav"),      # 杨间内心，109Hz
    "杨间": os.path.join(BASE, "ref_yangjian.wav"),
    "医生": os.path.join(BASE, "refs", "voice_12.wav"),   # 95Hz 最沉
    "万德路": os.path.join(BASE, "refs", "voice_07.wav"),  # 169Hz 偏油
    "女声": os.path.join(BASE, "refs", "voice_09.wav"),   # 220Hz 空姐/地勤/安检
}
VOICES.update({"王东": os.path.join(BASE,"refs","voice_05.wav"), **{k: VOICES["女声"] for k in ("总部女声","空姐","女乘客")}})
VOICES["男乘客"] = os.path.join(BASE,"refs","voice_12.wav")
VOICES["墨镜女乘客"] = VOICES["女声"]
DEFAULT = "旁白"


def ref_for(speaker: str) -> str:
    """取某个说话人的参考音色；没登记的退回旁白。"""
    for key, p in VOICES.items():
        if key in (speaker or ""):
            return p
    return VOICES[DEFAULT]


def describe() -> str:
    rows = []
    for k, p in VOICES.items():
        rows.append(f"  {k:<6} {os.path.basename(p)}")
    return "\n".join(rows)


def main(argv) -> int:
    print("角色音色映射：")
    print(describe())
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main(sys.argv[1:]))
VOICES.update({k:os.path.join(BASE,"refs","voice_"+v+".wav") for k,v in {"周正":"12","苏磊":"07","方静":"05","同学":"09","班主任":"09"}.items()})
