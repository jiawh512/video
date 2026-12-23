"""角色人脸一致性检查（ArcFace w600k_r50 + YuNet，离线 QC，不参与生成决策）。

用法：
    python -m film identity 201            # 检查第1集（38 镜）
    python -m film identity 202 --json     # 输出 JSON
    python -m film identity 201 1,3,8      # 只查指定镜

原理：
- 从生成分镜录好的成片分段 temp/shot_XXX.mp4 里均匀取 9 帧；
- YuNet 检人脸（含 5 关键点）；ArcFace 对齐 112x112 后出 512 维特征；
- 与角色基准卡（01_角色概念图/<名>/<名>_参考图_v2.png）算余弦相似度；
- 指出：脸不像本人（低相似度）、脸像别的角色（身份错/互换）、未登记身份的主脸。

阈值（阈值在 201/202 上校准，见 film/identity_calibration.md）：
    SAME_MIN = 0.28   # 与本角色卡低于此值 → 可能不是本人
    SWAP_MARGIN = 0.08 # 与“别的角色卡”比本角色卡高这么多 → 可能身份互换了
    UNKNOWN_MIN = 0.22 # 主脸对任何卡都低于此值 → 未登记/新面孔
"""
from pathlib import Path
import sys
import json
import os
import argparse

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / '.p4lib'))
import cv2 as cv
import numpy as np

MODEL = os.environ.get(
    'FILM_ID_MODEL',
    r'D:\BaiduNetdiskDownload\ComfyUIV10\ComfyUIV9.5\ComfyUI-V9.5\models\insightface\models\buffalo_l\w600k_r50.onnx')
YUNET = root / 'yunet.onnx'
TEMPLATE = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                     [41.5493, 92.3655], [70.7299, 92.2041]], np.float32)

SAME_MIN = 0.22
SWAP_MARGIN = 0.08
UNKNOWN_MIN = 0.16
EXTRA_MIN = 0.30        # 判“多出一张已登记角色的脸”要够像（后脑/侧脸通常 0.15-0.25，不算）
MIN_FACE_W = 50          # 640 宽采样帧里，脸宽小于此值不参与身份判断（太小/侧脸不可靠）
SAMPLE_FRAMES = 9
LOW_FRAMES_REVIEW = 5    # 9 帧里至少 5 帧低于 SAME_MIN 才判该角色有问题（容忍个别侧脸）


def _imread(path):
    return cv.imdecode(np.fromfile(str(path), dtype=np.uint8), cv.IMREAD_COLOR)


def _load():
    net = cv.dnn.readNetFromONNX(MODEL)
    det = cv.FaceDetectorYN.create(str(YUNET), '', (640, 384), .65, .3)
    return net, det


def _embed(net, img, landmarks):
    src = landmarks.reshape(5, 2).astype(np.float32)
    M, _ = cv.estimateAffinePartial2D(src, TEMPLATE, method=cv.LMEDS)
    if M is None:
        return None
    aligned = cv.warpAffine(img, M, (112, 112), flags=cv.INTER_LINEAR, borderValue=0)
    rgb = cv.cvtColor(aligned, cv.COLOR_BGR2RGB)
    blob = cv.dnn.blobFromImage(rgb, 1 / 127.5, (112, 112), (127.5, 127.5, 127.5), swapRB=False)
    net.setInput(blob)
    v = net.forward().reshape(-1).astype(np.float32)
    n = np.linalg.norm(v)
    return v / n if n else None


def _faces(net, det, img):
    """检测一张图里的人脸 → [(bbox, landmarks, score, emb)]（bbox 是原图坐标）。"""
    h, w = img.shape[:2]
    scale = 640.0 / w
    small = cv.resize(img, (640, round(h * scale)))
    sh = small.shape[0]
    det.setInputSize((640, sh))
    _, faces = det.detect(small)
    out = []
    if faces is None:
        return out
    for f in faces:
        x, y, fw, fh = [float(v) for v in f[:4]]
        score = float(f[-1])
        if fw / scale < MIN_FACE_W:
            continue
        lm = f[4:14].astype(np.float32).copy().reshape(5, 2)
        lm[:, 0] /= scale
        lm[:, 1] /= scale
        emb = _embed(net, img, lm)
        if emb is None:
            continue
        out.append(dict(bbox=[round(x / scale), round(y / scale), round(fw / scale), round(fh / scale)],
                        landmarks=lm.round(1).tolist(), score=round(score, 3),
                        emb=emb, w=round(fw / scale)))
    return out


def _refs(net, det, names, skip=()):
    from ..common import paths
    refs, missing = {}, []
    for name in names:
        if name in skip or name in refs:
            continue
        p = Path(paths.CHAR_DIR) / name / f'{name}_参考图_v2.png'
        if not p.exists():
            missing.append(name)
            continue
        img = _imread(p)
        if img is None:
            missing.append(name)
            continue
        faces = _faces(net, det, img)
        if not faces:
            missing.append(name + '(卡上没检出脸)')
            continue
        big = max(faces, key=lambda f: f['w'])
        refs[name] = big['emb']
    return refs, missing


def _cos(a, b):
    return float(np.dot(a, b))


def inspect_shot(video, shot, net, det, refs):
    cap = cv.VideoCapture(str(video))
    length = int(cap.get(cv.CAP_PROP_FRAME_COUNT))
    if length < SAMPLE_FRAMES:
        cap.release()
        raise ValueError(str(video))
    frames = []
    for idx in np.linspace(0, length - 1, SAMPLE_FRAMES, dtype=int):
        cap.set(cv.CAP_PROP_POS_FRAMES, int(idx))
        ok, frame = cap.read()
        if not ok:
            continue
        faces = _faces(net, det, frame)
        for f in faces:
            sims = {n: _cos(f['emb'], v) for n, v in refs.items()}
            f['sims'] = {n: round(s, 3) for n, s in sims.items()}
            best = max(sims, key=sims.get) if sims else None
            f['best'] = best
            f['best_sim'] = round(sims[best], 3) if best else None
            del f['emb']
        frames.append(dict(frame=int(idx), faces=[{k: v for k, v in f.items() if k != 'emb'} for f in faces]))
    cap.release()

    chars = list(shot.get('characters') or [])
    known = [c for c in chars if c in refs]
    other = [c for c in refs if c not in known]
    issues = []
    per_char = {c: [] for c in known}
    for fr in frames:
        faces = sorted(fr['faces'], key=lambda f: -f['w'])
        # 贪心分配：每对(角色,脸)按相似度从高到低，一对一
        pairs = sorted(((f['sims'].get(c, -1), ci, fi) for ci, c in enumerate(known)
                        for fi, f in enumerate(faces)), reverse=True)
        used_c, used_f, assign = set(), set(), {}
        for sim, ci, fi in pairs:
            if ci in used_c or fi in used_f or sim < UNKNOWN_MIN:
                continue
            assign[ci] = fi
            used_c.add(ci)
            used_f.add(fi)
        for ci, c in enumerate(known):
            if ci not in assign:
                continue
            f = faces[assign[ci]]
            own = f['sims'][c]
            per_char[c].append(own)
            # 这张脸更像别的（已登记）角色 → 可能互换 / 错位
            if f['best'] and f['best'] != c and f['best_sim'] - own >= SWAP_MARGIN:
                issues.append(f'frame{fr["frame"]}: “{c}”的脸更像“{f["best"]}”({f["best_sim"]:.2f} vs {own:.2f})')
            # 这张脸像本镜没要求的角色
            elif f['best'] and f['best'] in other and f['best_sim'] >= EXTRA_MIN:
                issues.append(f'frame{fr["frame"]}: 出现没在本镜要求的“{f["best"]}”({f["best_sim"]:.2f})')
        # 多出来的脸：足够大且够像某个已登记角色
        for fi, f in enumerate(faces):
            if fi in used_f or f['w'] < 40:
                continue
            if f['best'] and f['best_sim'] >= EXTRA_MIN:
                issues.append(f'frame{fr["frame"]}: 多出一张像“{f["best"]}”的脸({f["best_sim"]:.2f}, w{f["w"]})')
    summary = {}
    for c, vals in per_char.items():
        if not vals:
            continue
        summary[c] = dict(mean=round(float(np.mean(vals)), 3), min=round(float(np.min(vals)), 3),
                          low_frames=sum(1 for v in vals if v < SAME_MIN))
    return dict(frames=frames, per_char=summary, issues=issues,
                expected=shot.get('expected_person_count', len(chars)))


def check_chapter(chapter, only=None):
    from ..common import paths
    from ..stage2_prompts import storyboard
    data, _ = storyboard.load(chapter)
    shots = data['shots']
    if only:
        shots = [s for s in shots if int(s['idx']) in only]
    net, det = _load()
    names = []
    for s in shots:
        for c in (s.get('characters') or []):
            if c not in names:
                names.append(c)
    refs, missing = _refs(net, det, names)
    out = dict(chapter=chapter, refs={n: True for n in refs}, missing=missing, shots=[])
    for s in shots:
        idx = int(s['idx'])
        v = Path(paths.CHAPTER_OUT[chapter]) / 'temp' / f'shot_{idx:03d}.mp4'
        if not v.exists():
            out['shots'].append(dict(idx=idx, status='NO_VIDEO'))
            continue
        stamp = v.stat().st_mtime_ns
        r = inspect_shot(v, s, net, det, refs)
        r['stamp'] = stamp
        r['idx'] = idx
        r['chars'] = list(s.get('characters') or [])
        low = [c for c, d in r['per_char'].items()
               if d['mean'] < SAME_MIN or d['low_frames'] >= LOW_FRAMES_REVIEW]
        r['small_face_only'] = not r['per_char'] and bool(s.get('characters'))
        r['status'] = 'REVIEW' if (r['issues'] or low) else ('SKIP' if r['small_face_only'] else 'PASS')
        out['shots'].append(r)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('chapter', type=int)
    ap.add_argument('shots', nargs='?', default='')
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--save', action='store_true', help='写 <集目录>/identity_latest.json 供 gate 用')
    a = ap.parse_args(argv)
    only = {int(x) for x in a.shots.split(',') if x.strip().isdigit()} or None
    if a.save and only:
        ap.error('局部检查不能覆盖全章身份报告，请去掉 --save')
    res = check_chapter(a.chapter, only)
    if a.save:
        from ..common import paths
        slim = dict(chapter=res['chapter'], missing=res['missing'], shots=[
            dict(idx=s['idx'], stamp=s.get('stamp'), status=s.get('status'), per_char=s.get('per_char'), issues=s.get('issues', []),
                 chars=s.get('chars', []))
            for s in res['shots']])
        p = Path(paths.CHAPTER_OUT[a.chapter]) / 'identity_latest.json'
        p.write_text(json.dumps(slim, ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'写入 {p}')
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    if res['missing']:
        print('缺参考卡:', ', '.join(res['missing']))
    print(f"第{a.chapter}章 人物一致性：{len(res['shots'])} 镜")
    rev = 0
    for s in res['shots']:
        if s.get('status') == 'NO_VIDEO':
            print(f"S{s['idx']:>3} 无视频")
            continue
        flags = []
        if s['per_char']:
            parts = []
            for c, d in s['per_char'].items():
                parts.append(f"{c} mean{d['mean']:.2f}/min{d['min']:.2f}")
            txt = ' '.join(parts)
        else:
            txt = '（无角色卡匹配）'
        if s['issues']:
            flags.append('; '.join(s['issues'][:2]))
        if s['status'] == 'REVIEW':
            rev += 1
        print(f"S{s['idx']:>3} {s['status']:<5} {txt}" + ('  ⚠ ' + ' | '.join(flags) if flags else ''))
    skip = sum(1 for s in res['shots'] if s.get('status') == 'SKIP')
    print(f"\nREVIEW {rev}/{len(res['shots'])} 镜；SKIP {skip}（脸太小/侧脸不判）")
    return 0


if __name__ == '__main__':
    sys.exit(main())
