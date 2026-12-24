"""Sync every source to one reference clock by sound.

Coarse: cross-correlate 10 ms log-energy envelopes over the whole file (finds offsets of hours).
Fine: GCC-PHAT on raw 16 kHz audio in windows spread over the overlap (sub-millisecond, robust to
room echo and different mics), then a straight-line fit of lag vs time gives clock drift.

Convention: an event at reference time T is at local time t = T - (offset + drift * T) in the source.
"""
import numpy as np

from .media import AUDIO_SR

HOP = 160  # 10 ms at 16 kHz
ENV_SR = AUDIO_SR // HOP


def envelope(x, chunk=HOP * 200000):
    """High-passed log energy in 10 ms frames, computed in chunks (input may be a memmap)."""
    n = len(x) // HOP
    out = np.empty(n, np.float32)
    for s in range(0, n, chunk // HOP):
        e = min(n, s + chunk // HOP)
        seg = np.asarray(x[s * HOP:e * HOP], np.float32).reshape(-1, HOP)
        out[s:e] = 10 * np.log10(np.mean(seg * seg, axis=1) + 1e-10)
    if n == 0:
        return out
    # remove slow loudness changes (1 s moving average) so mics with different gain correlate
    k = ENV_SR
    c = np.cumsum(np.concatenate([[0], out.astype(np.float64)]))
    lo = np.clip(np.arange(n) - k // 2, 0, n)
    hi = np.clip(np.arange(n) + k // 2 + 1, 0, n)
    out = out - ((c[hi] - c[lo]) / np.maximum(hi - lo, 1)).astype(np.float32)
    return np.clip(out, -30, 30)


def _xcorr(a, b):
    """c[k] = sum_n a[n+k] * b[n], k in [-(len(b)-1), len(a)-1]; returns (lags, c)."""
    n = len(a) + len(b) - 1
    nfft = 1 << (n - 1).bit_length()
    c = np.fft.irfft(np.fft.rfft(a, nfft) * np.conj(np.fft.rfft(b, nfft)), nfft)
    c = np.concatenate([c[nfft - (len(b) - 1):], c[:len(a)]]) if len(b) > 1 else c[:len(a)]
    lags = np.arange(-(len(b) - 1), len(a))
    return lags, c


def coarse(env_ref, env_src):
    """Return (lag_seconds, confidence). confidence ~ peak z-score; > 8 is solid."""
    if len(env_ref) < ENV_SR * 2 or len(env_src) < ENV_SR * 2:
        return 0.0, 0.0
    a = env_ref - env_ref.mean()
    b = env_src - env_src.mean()
    lags, c = _xcorr(a, b)
    # normalise by overlap length so tiny overlaps at the edges don't win
    ov = np.minimum(len(a), lags + len(b)) - np.maximum(0, lags)
    valid = ov >= min(len(a), len(b)) * 0.15
    c = np.where(valid, c / np.maximum(ov, 1), -np.inf)
    i = int(np.argmax(c))
    peak = c[i]
    finite = c[np.isfinite(c)]
    far = np.abs(lags - lags[i]) > ENV_SR  # second-best peak at least 1 s away
    second = np.max(np.where(far & np.isfinite(c), c, -np.inf))
    z = (peak - np.median(finite)) / (np.std(finite) + 1e-9)
    sharp = (peak - np.median(finite)) / (second - np.median(finite) + 1e-9)
    conf = float(z * min(1.0, max(0.0, sharp - 1.0)))
    return lags[i] / ENV_SR, conf


def gcc_phat(ref_seg, src_seg, max_lag):
    """Lag (samples) of ref relative to src within +-max_lag, with sub-sample peak, and peak sharpness."""
    n = len(ref_seg) + len(src_seg)
    nfft = 1 << (n - 1).bit_length()
    R = np.fft.rfft(ref_seg, nfft)
    S = np.fft.rfft(src_seg, nfft)
    X = R * np.conj(S)
    X /= np.abs(X) + 1e-9
    c = np.fft.irfft(X, nfft)
    c = np.concatenate([c[-max_lag:], c[:max_lag + 1]])
    i = int(np.argmax(c))
    q = float(c[i] / (np.mean(np.abs(c)) + 1e-9))
    frac = 0.0
    if 0 < i < len(c) - 1:
        y0, y1, y2 = c[i - 1], c[i], c[i + 1]
        d = y0 - 2 * y1 + y2
        frac = 0.5 * (y0 - y2) / d if d != 0 else 0.0
    return (i - max_lag) + frac, q


def refine(ref, src, lag0, windows=15, win_s=20.0, search_s=1.5):
    """Measure precise lag at several points; fit lag = a + b*T. Returns dict."""
    sr = AUDIO_SR
    lo_T = max(0.0, lag0) + 1.0
    hi_T = min(len(ref) / sr, len(src) / sr + lag0) - win_s - 1.0
    pts = []
    if hi_T > lo_T:
        centers = np.linspace(lo_T, hi_T, max(1, windows)) if hi_T - lo_T > win_s else [lo_T]
        pad = int(search_s * sr)
        for T in centers:
            r0 = int(T * sr)
            r = np.asarray(ref[r0:r0 + int(win_s * sr)], np.float32)
            s0 = int((T - lag0) * sr) - pad
            s0 = max(0, s0)
            s = np.asarray(src[s0:s0 + len(r) + 2 * pad], np.float32)
            if len(s) < len(r) or np.sqrt(np.mean(r * r)) < 1e-4 or np.sqrt(np.mean(s * s)) < 1e-4:
                continue
            # peak k means ref[r0+n+k] ~ src[s0+n], so lag = T_ref - t_src = (r0 - s0 + k)/sr; expected k ~ -pad
            k, q = gcc_phat(r, s, int(2 * pad))
            lag = (r0 - s0 + k) / sr
            pts.append((T + win_s / 2, lag, q))
    good = [p for p in pts if p[2] > 6.0]
    res = {"offset": float(lag0), "drift": 0.0, "points": len(pts), "good": len(good), "residual_ms": None}
    if not good:
        return res
    t = np.array([p[0] for p in good])
    l = np.array([p[1] for p in good])
    fit = len(l) >= 4 and (t.max() - t.min()) > 120
    if fit:  # Theil-Sen first: drift makes the lag a sloped line, so reject outliers around the line
        i, j = np.triu_indices(len(l), 1)
        slope = np.median((l[j] - l[i]) / (t[j] - t[i]))
        slope = float(np.clip(slope, -3e-4, 3e-4))
    else:
        slope = 0.0
    off = l - slope * t
    keep = np.abs(off - np.median(off)) < 0.03  # drop windows that locked onto an echo or another sound
    t, l = t[keep], l[keep]
    a, b = float(np.median(l)), 0.0
    if len(l) >= 4 and (t.max() - t.min()) > 120:
        bb, aa = np.polyfit(t, l, 1)
        r = l - (aa + bb * t)
        se = np.sqrt(np.sum(r ** 2) / (len(l) - 2) / np.sum((t - t.mean()) ** 2) + 1e-30)
        if abs(bb) / se > 6 and abs(bb) < 3e-4:
            a, b = float(aa), float(bb)
    resid = l - (a + b * t)
    res.update(offset=float(a), drift=float(b), good=int(len(l)),
               residual_ms=float(np.sqrt(np.mean(resid ** 2)) * 1000) if len(l) else None)
    return res


def sync_all(sources, audio, on_progress=None):
    """sources: list of dicts with id, duration, kind ('camera'|'mic'), angle_kind; audio: id -> array.
    Returns (ref_id, {id: {offset, drift, confidence, method}})."""
    with_audio = [s for s in sources if len(audio.get(s["id"], [])) > AUDIO_SR]
    if not with_audio:
        raise ValueError("No file has usable audio, so nothing can be synced by sound.")

    # A wide/two-shot camera hears everyone; it is the best bridge between lav mics.
    def rank(s):
        return (s["kind"] == "camera", s.get("angle_kind") in ("wide", "two_shot"), s["duration"])

    envs = {s["id"]: envelope(audio[s["id"]]) for s in with_audio}
    # a dead or muted track (flat envelope) must never become the clock everything else is matched to
    ref = max([s for s in with_audio if envs[s["id"]].std() > 1.0] or with_audio, key=rank)
    out = {ref["id"]: {"offset": 0.0, "drift": 0.0, "confidence": 99.0, "method": "reference", "residual_ms": 0.0}}
    pending = [s for s in with_audio if s["id"] != ref["id"]]
    kinds = {s["id"]: s["kind"] for s in with_audio}
    seen = {}

    def matches(s):
        for anchor_id in out:
            if (anchor_id, s["id"]) not in seen:
                seen[anchor_id, s["id"]] = coarse(envs[anchor_id], envs[s["id"]])
        return sorted([(seen[a, s["id"]][1], a, seen[a, s["id"]][0]) for a in out], reverse=True)

    total = len(pending)
    while pending:
        # best connected first (mics first among solid matches), so a file that only overlaps a later part waits for it
        def order(s):
            best = matches(s)[0][0]
            return (best > 8, best > 8 and s["kind"] == "mic", s["duration"] if best > 8 else best)
        s = max(pending, key=order)
        pending.remove(s)
        cands = matches(s)
        n = total - len(pending) - 1
        best_conf = cands[0][0]
        # lav mics carry direct sound, so they are the most precise anchors for mics and cameras alike
        mics = [c for c in cands if kinds[c[1]] == "mic" and c[0] > max(8.0, best_conf * 0.5)]
        conf, via, lag_rel = mics[0] if mics else cands[0]
        A = out[via]
        fine = refine(audio[via], audio[s["id"]], lag_rel)
        if fine["good"] >= 2:
            a2, b2, method = fine["offset"], fine["drift"], "fine"
        else:
            a2, b2, method = lag_rel, 0.0, "coarse"
        # compose anchor mapping with source-vs-anchor mapping (see module docstring)
        a = A["offset"] + a2 - b2 * A["offset"]
        b = A["drift"] + b2 - b2 * A["drift"]
        # honest confidence: many windows agreeing to a few ms is proof; a coarse match alone never is
        if method == "coarse":
            conf = min(conf, 5.0)
        elif fine["good"] >= 5 and fine["residual_ms"] is not None and fine["residual_ms"] < 5:
            conf = max(conf, 20.0)
        out[s["id"]] = {"offset": float(a), "drift": float(b), "confidence": float(conf), "method": method,
                        "via": via, "residual_ms": fine["residual_ms"], "windows": fine["good"]}
        if on_progress:
            on_progress((n + 1) / max(1, total))
    return ref["id"], out


def to_local(T, offset, drift):
    return T - (offset + drift * T)


def to_master(t, offset, drift):
    return (t + offset) / (1.0 - drift)
