"""Offline regression checks. Never import render or contact ComfyUI."""
import ast
import filecmp
import json
import re
from pathlib import Path

from .common import records
from .stage2_prompts import compile as comp, storyboard, assets
from .continuity import BIBLE

ROOT = Path(__file__).parent


def trace(i):
    record = records.load_shot(201, i)
    seed = record["seed"]
    raw = Path(record["raw"])
    wf = Path(records.record_dir(201)) / "wf" / f"story_{i:03}_{seed}.json"
    if not wf.exists() and i == 6:
        # P9 shifted S4 to S6. Only accept the exact diagnostic clip.
        diag = raw.parent / "_diag"
        if not filecmp.cmp(raw, diag / f"A_{seed}.mp4", shallow=False):
            return False
        wf = diag / "wf" / f"diag_A_{seed}.json"
    dump = json.loads(wf.read_text("utf8"))
    meta = dump["meta"]
    return (record["idx"] == i and record["chapter"] == 201 and raw.is_file()
            and record["refs"] and dump["workflow"] and meta["seed"] == seed
            and meta["prompt"] == record["prompt"])


def main():
    shots = storyboard.load(201)[0]["shots"]
    canon = comp.load_canon()
    pairs = [(s, comp.compile_prompt(s, canon)) for s in shots]
    render = (ROOT / "stage3_video/render.py").read_text("utf8")
    pre = (ROOT / "stage4_finish/preflight.py").read_text("utf8")
    tree = ast.parse(render)
    failures = []

    def check(label, condition):
        print("PASS" if condition else "FAIL", label)
        if not condition:
            failures.append(label)

    def each(label, test):
        bad = []
        for s, p in pairs:
            try:
                if test(s, p):
                    continue
            except (KeyError, TypeError, ValueError, OSError) as exc:
                print(s["idx"], exc)
            bad.append(s["idx"])
        check(label + (f" S{bad}" if bad else ""), pairs and not bad)

    check("201 镜号", [s["idx"] for s in shots] == list(range(1, 39)))
    check("Guide 默认关", 'if os.environ.get("FILM_USE_GUIDE") != "1":\n        guide = None\n    elif' in render)
    check("Guide index=0", "guide_image=guide, guide_frame_idx=0" in render)
    check("match 默认", 'os.getenv("FILM_REF_SIZE", "match")' in render)
    attempts = [node.value for node in ast.walk(tree) if isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == "attempts" for t in node.targets)]
    check("retry 保留 refs", len(attempts) == 1 and len(attempts[0].elts) == 3
          and all(ast.unparse(item).startswith("{'refs': refs,") for item in attempts[0].elts)
          and 'reference_images=at["refs"]' in render and "choose_seed(raw, seed_val, generate" in render)
    check("render/preflight 共用 validate", all("comp.validate(pack," in src for src in (render, pre)))
    each("英文及长度", lambda s, p: p["prompt"].isascii() and comp.PROMPT_MIN <= len(p["prompt"]) <= comp.PROMPT_MAX
         and not comp.validate(p, s))
    sample, pack = pairs[0]
    for size in (comp.PROMPT_MIN - 1, comp.PROMPT_MIN, comp.PROMPT_MAX, comp.PROMPT_MAX + 1):
        errors = comp.validate(dict(pack, prompt="x" * size), sample)
        check(f"长度边界 {size}", any("长度异常" in e for e in errors)
              == (size < comp.PROMPT_MIN or size > comp.PROMPT_MAX))
    each("refs 双别名", lambda s, p: p["refs"] == p["references"])
    each("角色与定场图", lambda s, p: all(Path(r["path"]).is_file() for r in p["refs"])
         and [r["role"] for r in p["refs"]] == ["character:" + assets.normalize(c)
         for c in s["characters"] if assets.needs_ref(c)] + ["plate"])
    each("Picture 连续", lambda s, p: set(map(int, re.findall(r"<Picture (\d+)>", p["prompt"])))
         == set(range(1, len(p["refs"]) + 1)))
    check("composition 与 motion_beats 共存样本", any(s.get("motion_beats") and s.get("composition_en") for s in shots))
    each("motion_beats 保留", lambda s, p: not s.get("motion_beats") or
         ("motion_beats" in p["provenance"]["action_source"].split("+") and
          all(f"[{float(b['start']):g}-{float(b['end']):g}s] {b['action_en']}" in p["prompt"] for b in s["motion_beats"])))
    each("连续性与可见性", lambda s, p: s["scene_id"] == s["location_id"]
         and set(s["wardrobe_ids"]) == set(s["characters"])
         and {r["id"] for r in s["prop_refs"] if r["visibility"]}
         == {k for k, v in BIBLE["props"].items() if s["idx"] in v["visible_in"]}
         and all((v["appearance"] in p["prompt"]) == (s["idx"] in v["visible_in"])
                 for v in BIBLE["props"].values()))
    for idx, field, action in [(1, "action", "蓝色桌面"), (8, "action_en", "phone at left ear")]:
        probe = dict(shots[idx-1], **{field: action})
        check(f"S{idx} 冲突告警", any("冲突" in x for x in comp.compile_prompt(probe, canon)["gaps"]))
    each("生成记录与工作流", lambda s, p: trace(s["idx"]))
    from .stage4_finish.preflight import motion_warnings
    from .stage4_finish.gate import approvals
    from tempfile import TemporaryDirectory
    def split(s, d):
        return any("建议拆镜" in x for x in motion_warnings(s, "", d))
    probe = dict(characters=["甲","乙"], lines=[dict(speaker=x,text="问答") for x in "甲乙甲"],
                 motion_beats=[dict(start=i,end=i+1,action_en="moves") for i in range(2)])
    check("拆镜严格边界", not split({},6) and split({},6.1) and not split(probe,8) and split(probe,8.1))
    check("两集运镜映射", all(s["expected_zoom"] == {"推":"push_in","拉":"pull_out","固定":"none"}.get(s["camera_move"],"any")
          for ch in (201,202) for s in storyboard.load(ch)[0]["shots"]))
    with TemporaryDirectory() as tmp:
        f = Path(tmp)/"review.md"
        f.write_text("|S1|1|2|人数REVIEW|背景行人|2026-12-22|甲|人工豁免|\n"
                     "|S2|1|2|人数REVIEW|待复核|2026-12-22|甲|人工豁免|",encoding="utf8")
        check("逐项豁免拒绝占位", approvals(f) == {("S1","1","2","人数REVIEW")})
    from .bible_merge import main as merge
    with TemporaryDirectory() as tmp:
        book, rows = Path(tmp)/"test.json", Path(tmp)/"rows.json"
        original = b'{"props":{"phone":{"count":1,"lock":true}},"wardrobes":{},"scenes":{}}'
        book.write_bytes(original)
        rows.write_bytes(b'[{"chapter":201,"category":"prop","id":"phone","field":"count","value":2,"from_frames":["test"],"note":"test"}]')
        args = ["201","--approvals",str(rows)]
        merge(args,book)
        dry = book.read_bytes() == original
        merge(args+["--apply"],book)
        import json as codec
        prop = codec.loads(book.read_bytes())["props"]["phone"]
        merge(["201","--undo",str(next(Path(tmp).glob("*.bak-*"))),"--apply"],book)
        check("bible-merge", dry and prop["count"]==2 and prop["lock"] and prop["approved"]["count"]["approved"] and book.read_bytes()==original)
    return int(bool(failures))
