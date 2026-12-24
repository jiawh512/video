"""Release gate for the most recent full chapter scan."""
import json
import math
from datetime import date
from pathlib import Path
from ..common import paths
from ..stage2_prompts import storyboard


def approvals(path):
    accepted = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            try:
                shot, seed, stamp, issue, reason, day, who, decision = (
                    x.strip() for x in line.strip("|").split("|"))
                date.fromisoformat(day)
                if decision == "人工豁免" and all(
                    x and x not in {"-", "—", "未知", "待复核", "未署名"} for x in (reason, who)
                ):
                    accepted.add((shot, seed, stamp, issue))
            except ValueError:
                continue
    return accepted


def evaluate(ch, root, shot, r):
    i = int(shot["idx"])
    record = json.loads((root / "records" / f"shot_{i:03}.json").read_text(encoding="utf-8-sig"))
    raw = record["artifact_selected"]
    art = r["artifact"]
    fatal, review = [], []
    if (not all(math.isfinite(art[k]) for k in ("label","sticker","glow","blue","score"))
            or not all(math.isfinite(r[k]) for k in ("dur","adur","luma","motion","zoom","zoom_score"))
            or len(r["counts"]) != 9 or "head" not in r or not isinstance(r["flags"], list)):
        fatal.append("检测记录不完整")
    if (record["status"] != "ok" or record["idx"] != i or record["chapter"] != ch
            or not record["artifact_attempts"] or raw["seed"] != record["seed"]):
        fatal.append("生成失败或记录不一致")
    if (r["shot"] != shot or r["miss"] or any(
        (p.stat().st_mtime_ns if (p := Path(paths.shot_temp(ch, i, ext))).exists()
         else None) != r[key]
        for ext, key in ((".mp4", "stamp"), (".mp3", "audio_stamp"))
    )):
        fatal.append("QC已过期")
    if raw["hit"]:
        fatal.append("原片选中仍FAIL（%d次尝试）" % len(record["artifact_attempts"]))
    if art["hit"] or art["score"] >= 1:
        fatal.append("成片伪影FAIL")
    people = raw.get("people", {}).get("status", "历史未测")
    for name, status in (("原片人数", people), ("人数", r["people"]), ("背景", r["background"])):
        if status in ("REVIEW", "WARNING"):
            review.append(name + status)
        elif status != "PASS" and not (name == "原片人数" and status == "历史未测"):
            fatal.append(name + str(status))
    for item in r["flags"]:
        if item in ("硬失败", "黑屏?", "音画差", "未测"):
            fatal.append(item)
        elif not item.startswith(("人数", "背景", "伪影")):
            review.append(item)
    info = (f"伪影={art['score']:.4f} 人数={people}/{r['people']} 背景={r['background']} "
            f"zoom={r['zoom']:.2f} {r['expected']} " + "、".join(r["flags"]))
    return str(record["seed"]), fatal, review, info


def main(argv):
    if len(argv) != 1 or not argv[0].isdigit():
        print("python -m film gate <章>")
        return 2
    ch = int(argv[0])
    root = Path(paths.CHAPTER_OUT[ch])
    shots = storyboard.load(ch)[0]["shots"]
    try:
        data = json.loads((root / "qc_latest.json").read_text(encoding="utf8"))
        rows = {r["idx"]: r for r in data}
        if not shots or len(rows) != len(data):
            raise ValueError("空章或重复记录")
        ok = approvals(root / "豁免记录.md")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print("NOT READY 缺记录或格式错误", exc)
        return 1
    blocked, pending = [], []
    id_rows, id_note = {}, None
    id_path = root / "identity_latest.json"
    if id_path.exists():
        try:
            ident = json.loads(id_path.read_text(encoding="utf8"))
            id_rows = {int(s["idx"]): s for s in ident["shots"]}
            if (ident["chapter"] != ch or ident["missing"] != []
                    or len(id_rows) != len(ident["shots"])
                    or set(id_rows) != {int(s["idx"]) for s in shots}):
                raise ValueError("章号、参考卡或镜号覆盖异常")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            id_note = f"人物一致性记录格式错误 {exc}"
    else:
        id_note = f"人物一致性未测（python -m film identity {ch} --save）"
    for shot in shots:
        i = int(shot["idx"])
        try:
            r = rows[i]
            seed, fatal, review, info = evaluate(ch, root, shot, r)
            print(f"S{i} {info}")
            remaining = [x for x in review if (f"S{i}", seed, str(r["stamp"]), x) not in ok]
            ist = id_rows.get(i, {}).get("status") if id_rows else None
            if not id_note:
                item = id_rows[i]
                if ist not in ("PASS", "SKIP", "REVIEW"):
                    remaining.append("身份状态无效或无视频")
                if (item["stamp"] != r["stamp"] if "stamp" in item
                        else id_path.stat().st_mtime_ns < r["stamp"]):
                    remaining.append("身份记录过期")
            if ist == "REVIEW":
                issue = "人物一致性REVIEW"
                if (f"S{i}", seed, str(r["stamp"]), issue) not in ok:
                    detail = "；".join((id_rows[i].get("issues") or [])[:1])
                    remaining.append(issue + ("（" + detail + "）" if detail else ""))
                    print(f"S{i} 人物一致性 REVIEW {id_rows[i].get('per_char', {})}")
            if remaining:
                pending.append(f"S{i} " + "、".join(remaining))
            if fatal:
                blocked.append(f"S{i} " + "、".join(fatal))
        except (OSError, KeyError, TypeError, ValueError, AttributeError) as exc:
            blocked.append(f"S{i} 缺记录或格式错误 {exc}")
    if id_note:
        pending.append(id_note)
    print("硬阻断", *blocked, sep="\n")
    print("待复核清单", *pending, sep="\n")
    print("NOT READY" if blocked or pending else "READY",
          f"硬阻断 {len(blocked)} 镜，待复核 {len(pending)} 镜")
    return int(bool(blocked or pending))
