"""Per-frame visual facts from Apple Vision (faces, head angle, capture quality, hands) plus motion.
Turned into 'is this a bad moment to show person X on angle Y' (hand on face, fiddling with the mic
or a mug, looking away, out of frame). Apple Vision runs on the Neural Engine; on non-Mac systems only
motion is measured, so the director falls back to audio-only decisions."""
import numpy as np

try:  # pyobjc, bundled in the Mac app
    import objc
    import Quartz
    import Vision
    from Foundation import NSData
    HAVE_VISION = True
except Exception:  # pragma: no cover - Linux test runs
    HAVE_VISION = False


class FrameAnalyzer:
    def __init__(self):
        self.prev_small = None
        if HAVE_VISION:
            self._hand_group = Vision.VNHumanHandPoseObservationJointsGroupNameAll

    def _cgimage(self, rgb):
        h, w, _ = rgb.shape
        data = NSData.dataWithBytes_length_(rgb.tobytes(), w * h * 3)
        provider = Quartz.CGDataProviderCreateWithCFData(data)
        cs = Quartz.CGColorSpaceCreateDeviceRGB()
        return Quartz.CGImageCreate(w, h, 8, 24, w * 3, cs, Quartz.kCGImageAlphaNone, provider, None, False,
                                    Quartz.kCGRenderingIntentDefault)

    def analyze(self, rgb):
        """Returns {'faces': [[x,y,w,h,yaw,pitch,quality]], 'hands': [[x,y]...], 'motion_map': 16x9 float}.
        Coordinates are normalised, origin top-left."""
        gray = rgb.mean(axis=2)
        h, w = gray.shape
        small = gray[: h - h % 9, : w - w % 16].reshape(9, (h - h % 9) // 9, 16, (w - w % 16) // 16).mean(axis=(1, 3))
        motion = np.zeros((9, 16), np.float32) if self.prev_small is None else np.abs(small - self.prev_small).astype(np.float32)
        self.prev_small = small
        out = {"faces": [], "hands": [], "motion_map": motion}
        if not HAVE_VISION:
            return out
        with objc.autorelease_pool():  # worker threads have none, so every frame would stay in memory until the end
            self._look(rgb, out)
        return out

    def _look(self, rgb, out):
        try:
            img = self._cgimage(rgb)
            handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(img, {})
            fr = Vision.VNDetectFaceRectanglesRequest.alloc().init()  # revision 3+: yaw and pitch
            hp = Vision.VNDetectHumanHandPoseRequest.alloc().init()
            hp.setMaximumHandCount_(6)
            ok, _err = handler.performRequests_error_([fr, hp], None)
            if not ok:
                return
            faces = list(fr.results() or [])
            quals = [None] * len(faces)
            if faces:
                fq = Vision.VNDetectFaceCaptureQualityRequest.alloc().init()
                fq.setInputFaceObservations_(faces)
                ok2, _e2 = handler.performRequests_error_([fq], None)
                if ok2:
                    for k, o in enumerate(list(fq.results() or [])[: len(faces)]):
                        quals[k] = o.faceCaptureQuality()
            for f, q in zip(faces, quals):
                bb = f.boundingBox()
                yaw = f.yaw()
                pitch = f.pitch() if f.respondsToSelector_("pitch") else None
                out["faces"].append([float(bb.origin.x), float(1 - bb.origin.y - bb.size.height),
                                     float(bb.size.width), float(bb.size.height),
                                     float(yaw) if yaw is not None else 0.0,
                                     float(pitch) if pitch is not None else 0.0,
                                     float(q) if q is not None else -1.0])
            for obs in hp.results() or []:
                pts, _e = obs.recognizedPointsForJointsGroupName_error_(self._hand_group, None)
                for p in (pts or {}).values():
                    if p.confidence() > 0.3:
                        loc = p.location()
                        out["hands"].append([float(loc.x), float(1 - loc.y)])
        except Exception:
            pass  # a single bad frame must never stop the job


def _assign_faces(samples, n_people):
    """Map faces to people left-to-right using a 1-D k-means on face centre x over the whole clip."""
    xs = np.array([f[0] + f[2] / 2 for s in samples for f in s["faces"] if f[2] > 0.03])
    if len(xs) == 0 or n_people == 0:
        return None
    centers = np.quantile(xs, (np.arange(n_people) + 0.5) / n_people)
    for _ in range(20):
        lab = np.argmin(np.abs(xs[:, None] - centers[None]), axis=1)
        centers = np.array([xs[lab == k].mean() if np.any(lab == k) else centers[k] for k in range(n_people)])
    return np.sort(centers)


def person_badness(samples, shows, solo):
    """samples: list of analyze() results (one per sample); shows: person ids left-to-right.
    Returns {person: badness array (0 good .. 1 unusable)}, {person: reasons list per sample},
    {person: mean frontalness}."""
    n = len(samples)
    P = len(shows)
    bad = {p: np.zeros(n, np.float32) for p in shows}
    why = {p: [""] * n for p in shows}
    front = {p: [] for p in shows}
    if n == 0:
        return bad, why, {p: 0.5 for p in shows}
    have_faces = any(s["faces"] for s in samples)
    centers = None if solo else _assign_faces(samples, P)
    qual = {p: [] for p in shows}
    motion_hist = {p: [] for p in shows}
    per = []  # per sample: person -> (face or None, motion)
    for s in samples:
        faces = [f for f in s["faces"] if f[2] > 0.03]
        m = {}
        if solo:
            m[shows[0]] = max(faces, key=lambda f: f[2] * f[3]) if faces else None
        elif centers is not None:
            for f in faces:
                k = int(np.argmin(np.abs(centers - (f[0] + f[2] / 2))))
                if shows[k] not in m or (m[shows[k]] and f[2] > m[shows[k]][2]):
                    m[shows[k]] = f
        row = {}
        for k, p in enumerate(shows):
            f = m.get(p)
            mm = s["motion_map"]
            if f is not None:
                # upper-body region: face box widened 1.5x each side and down to the frame bottom
                x0 = max(0, int((f[0] - 1.5 * f[2]) * 16))
                x1 = min(16, int(np.ceil((f[0] + 2.5 * f[2]) * 16)))
                y0 = max(0, int(f[1] * 9))
                region = mm[y0:, x0:max(x0 + 1, x1)]
            else:
                c = centers[k] if centers is not None else 0.5
                region = mm[:, max(0, int((c - 0.2) * 16)):min(16, int((c + 0.2) * 16)) + 1]
            mot = float(region.mean()) if region.size else 0.0
            row[p] = (f, mot)
            motion_hist[p].append(mot)
            if f is not None and f[6] >= 0:
                qual[p].append(f[6])
        per.append((row, s["hands"]))
    for p in shows:
        mh = np.array(motion_hist[p])
        med = np.median(mh)
        mad = np.median(np.abs(mh - med)) + 1e-3
        qmed = np.median(qual[p]) if qual[p] else None
        for i, (row, hands) in enumerate(per):
            f, mot = row[p]
            b, r = 0.0, ""
            if have_faces and f is None:
                b, r = (1.0, "out of frame / turned away") if solo else (0.6, "face not visible")
            if f is not None:
                fx, fy, fw, fh, yaw, pitch, q = f
                ex, ey = fw * 0.35, fh * 0.5
                if any(fx - ex <= hx <= fx + fw + ex and fy - ey <= hy <= fy + fh + ey for hx, hy in hands):
                    b, r = max(b, 0.9), "hand on face"
                if abs(yaw) > 0.8:
                    b, r = max(b, 0.5), r or "looking away"
                if pitch < -0.45:
                    b, r = max(b, 0.4), r or "looking down"
                if qmed and q >= 0 and q < 0.5 * qmed:
                    b, r = max(b, 0.35), r or "blurred / covered"
                front[p].append(max(0.0, 1 - abs(yaw) / 1.2))
            if (mot - med) / mad > 6 and mot > 6:
                b, r = max(b, 0.5), r or "big movement (fixing mic, moving things)"
            bad[p][i] = b
            why[p][i] = r
        # widen by one sample each side: a scratch or mic fix starts a bit before we see it
        bp = bad[p]
        bad[p] = np.maximum(bp, np.maximum(np.concatenate([[0], bp[:-1]]), np.concatenate([bp[1:], [0]])) * 0.9)
    return bad, why, {p: (float(np.mean(front[p])) if front[p] else 0.5) for p in shows}
