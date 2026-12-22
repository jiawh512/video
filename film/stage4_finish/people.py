"""Offline YuNet shadow QC. No generation decisions."""
from pathlib import Path
import sys
root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root/'.p4lib'))
import cv2 as cv
import numpy as np

def inspect_video(video, shot):
    cap = cv.VideoCapture(str(video))
    length = int(cap.get(cv.CAP_PROP_FRAME_COUNT))
    if length < 9:
        raise ValueError(str(video))
    detector = cv.FaceDetectorYN.create(str(root/'yunet.onnx'), '', (640, 384), .65, .3)
    samples, tiles = [], []
    for idx in np.linspace(0, length-1, 9, dtype=int):
        cap.set(cv.CAP_PROP_POS_FRAMES, int(idx))
        ok, frame = cap.read()
        if not ok:
            raise ValueError((video, idx))
        h = round(640*frame.shape[0]/frame.shape[1])
        frame = cv.resize(frame, (640,h))
        detector.setInputSize((640,h))
        _, faces = detector.detect(frame)
        boxes = []
        for face in ([] if faces is None else faces):
            x,y,w,height = map(int,face[:4])
            boxes.append(dict(xywh=[x,y,w,height], confidence=round(float(face[-1]),3),
                              edge=min(x,y,640-x-w,h-y-height) <= 5))
            cv.rectangle(frame,(x,y),(x+w,y+height),(0,240,80),2)
        samples.append(dict(frame=int(idx),faces=boxes))
        tiles.append(cv.resize(frame,(280,160)))
    cap.release()
    counts = [len(s['faces']) for s in samples]
    expected = shot.get('expected_person_count',len(shot.get('characters') or []))
    bg = bool(shot.get('extras') or shot.get('allow_background_people'))
    excess = sum(n>expected for n in counts)
    missing = sum(n<expected for n in counts)
    clipped = sum(any(f['edge'] for f in s['faces']) for s in samples)
    status = 'PASS'
    if bg or excess or missing or (shot.get('require_full_face') and clipped):
        status = 'REVIEW'
    # Only sustained excess at comparable scale can trigger a seed change.
    # Preserve all distant faces in counts for review.
    principal = []
    for sample in samples:
        heights = [f["xywh"][3] for f in sample["faces"]]
        cutoff = max(20, max(heights, default=0) / 2)
        principal.append(sum(h >= cutoff for h in heights))
    if not bg and sum(n > expected for n in principal) >= 5:
        status = 'WOULD_FAIL'
    head = min((f["xywh"][1]/h for s in samples for f in s["faces"]), default=None)
    return dict(head=head,expected=expected,background=bg,counts=counts,principal=principal,edge_frames=clipped,
                status=status,samples=samples), np.vstack([np.hstack(tiles[i:i+3]) for i in (0,3,6)])

