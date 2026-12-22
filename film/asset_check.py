"""CPU-only baseline card review. No file mutations."""
import argparse
import json
from pathlib import Path

from .common.paths import CHAR_DIR
from .stage4_finish.people import cv, np, root
from .stage4_finish.artifacts import frame_scores


def inspect(path, detector):
    frame = cv.imdecode(np.fromfile(path, dtype=np.uint8), cv.IMREAD_COLOR)
    h, w = frame.shape[:2]
    size = tuple(max(32, round(x * 960 / max(h, w))) for x in (w, h))
    sample = cv.resize(frame, size, interpolation=cv.INTER_AREA)
    detector.setInputSize(size)
    faces = detector.detect(sample)[1]
    count = 0 if faces is None else len(faces)
    sharp = cv.Laplacian(cv.cvtColor(sample, cv.COLOR_BGR2GRAY), cv.CV_64F).var()
    rgb = cv.cvtColor(cv.resize(frame, (480, 272), interpolation=cv.INTER_AREA), cv.COLOR_BGR2RGB)
    label = float(frame_scores(rgb)[0])
    reasons = [name for name, bad in [
        ("faces", count != 1), ("label", label >= .05),
        ("size", min(w, h) < 512 or max(w, h) > 3 * min(w, h)),
        ("blur", sharp < 30)] if bad]
    return dict(faces=count, size=[w, h], sharpness=round(sharp, 2),
                label=round(label, 4), reasons=reasons)


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    detector = cv.FaceDetectorYN.create(str(root / "yunet.onnx"), "", (960, 960), .65, .3,
                                        5000, cv.dnn.DNN_BACKEND_OPENCV, cv.dnn.DNN_TARGET_CPU)
    rows = []
    for path in sorted(Path(CHAR_DIR).rglob("*_参考图_v2.png")):
        try:
            row = inspect(path, detector)
        except (OSError, cv.error, AttributeError) as exc:
            row = dict(reasons=[str(exc)])
        row.update(character=path.stem.removesuffix("_参考图_v2"), path=str(path),
                   status="REVIEW" if row["reasons"] else "PASS")
        rows.append(row)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
    else:
        for r in rows:
            print(r["character"], r["status"], *r["reasons"], r.get("faces"),
                  r.get("size"), r.get("sharpness"), r.get("label"))
        print(len(rows), "cards,", sum(bool(r["reasons"]) for r in rows), "REVIEW")
    return 0 if rows else 1
