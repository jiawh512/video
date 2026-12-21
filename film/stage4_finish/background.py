"""Advisory background continuity checks, independent of render retries."""
from functools import lru_cache
from pathlib import Path
from .people import cv, np, root
from ..stage2_prompts import assets


def feature(frame, detector):
    image = cv.resize(frame, (640, 368), interpolation=cv.INTER_AREA)
    mask = np.full(image.shape[:2], 255, np.uint8)
    _, faces = detector.detect(image)
    for face in (() if faces is None else faces):
        x, y, w, h = map(int, face[:4])
        cv.rectangle(mask, (x-w//2, y-h//2), (x+3*w//2, y+h), 0, -1)
        cv.rectangle(mask, (x-w, y+h), (x+2*w, 368), 0, -1)
    gray = cv.cvtColor(image, cv.COLOR_BGR2GRAY)
    sharp = cv.Laplacian(gray, cv.CV_32F)[mask > 0]
    if sharp.size < mask.size * .15 or sharp.var() < 20:
        return None
    hist = cv.calcHist([cv.cvtColor(image, cv.COLOR_BGR2HSV)], [0,1,2], mask,
                       [12,4,8], [0,180,0,256,0,256])
    return np.sqrt(hist.ravel()/hist.sum())


@lru_cache(maxsize=48)
def features(path, mtime):
    detector = cv.FaceDetectorYN.create(str(root/'yunet.onnx'), '', (640,368), .65, .3)
    if Path(path).suffix.lower() != '.mp4':
        return feature(cv.imdecode(np.fromfile(path, np.uint8), 1), detector)
    cap = cv.VideoCapture(str(path))
    samples = []
    try:
        n = int(cap.get(cv.CAP_PROP_FRAME_COUNT))
        for idx in (0, n//2, n-1):
            cap.set(cv.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if ok:
                hist = feature(frame, detector)
                if hist is not None:
                    samples.append(hist)
    finally:
        cap.release()
    if len(samples) >= 2:
        mean = np.mean(samples, axis=0)
        return mean / np.linalg.norm(mean)


def compare(video, shot, baseline):
    plate, _ = assets.plate_for(shot['location'], shot.get('location_id',''))
    a,b,c = [features(str(p), Path(p).stat().st_mtime_ns) for p in (video,plate,baseline)]
    if any(x is None for x in (a,b,c)):
        return 'SKIP 背景不足、虚化或采样不足'
    plate_sim, base_sim, reference = (round(float(v), 3) for v in (a@b, a@c, b@c))
    warning = reference - plate_sim > .14 and base_sim < .83
    return plate_sim, base_sim, 'WARNING' if warning else 'PASS'
