"""Who is talking, from each person's own mic, on the master clock (10 ms grid).

Mic bleed is handled by learning, per pair of mics, how loud person A sounds in person B's mic
(e.g. -20 dB). B only counts as talking when B's level is clearly above what A's bleed explains.
Short non-voice noises (mug clinks, taps) are dropped with a voicing check."""
import numpy as np

from .media import AUDIO_SR
from .sync import to_local

HOP_S = 0.01
HOP = int(AUDIO_SR * HOP_S)


def levels_db(x, chunk_frames=200000):
    n = len(x) // HOP
    out = np.empty(n, np.float32)
    for s in range(0, n, chunk_frames):
        e = min(n, s + chunk_frames)
        seg = np.asarray(x[s * HOP:e * HOP], np.float32).reshape(-1, HOP)
        out[s:e] = 10 * np.log10(np.mean(seg * seg, axis=1) + 1e-10)
    return out


def to_master_grid(local_frames, t0, n, sync):
    """Sample a local-time 10 ms series onto master frames t0 + k*HOP_S. Outside the file -> NaN."""
    T = t0 + np.arange(n) * HOP_S
    idx = np.round(to_local(T, sync["offset"], sync["drift"]) / HOP_S).astype(np.int64)
    ok = (idx >= 0) & (idx < len(local_frames))
    out = np.full(n, np.nan, np.float32)
    out[ok] = local_frames[idx[ok]]
    return out


def _runs(mask):
    """Start/end indices (end exclusive) of True runs."""
    if not len(mask):
        return np.zeros((0, 2), np.int64)
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return np.stack([np.flatnonzero(d == 1), np.flatnonzero(d == -1)], axis=1)


def close_gaps(mask, max_gap):
    m = mask.copy()
    r = _runs(~m)
    for s, e in r:
        if s > 0 and e < len(m) and e - s <= max_gap:
            m[s:e] = True
    return m


def drop_short(mask, min_len):
    m = mask.copy()
    for s, e in _runs(m):
        if e - s < min_len:
            m[s:e] = False
    return m


def periodicity(x):
    """Voicing strength 0..1 of a short clip: normalised autocorrelation peak for pitch 60-400 Hz."""
    x = np.asarray(x, np.float32)
    if len(x) < 640:
        return 0.0
    win = 640  # 40 ms
    vals = []
    for s in range(0, len(x) - win, 320):
        f = x[s:s + win] - x[s:s + win].mean()
        e = float(np.dot(f, f))
        if e < 1e-8:
            continue
        lo, hi = AUDIO_SR // 400, AUDIO_SR // 60
        ac = np.array([np.dot(f[:-k], f[k:]) for k in range(lo, min(hi, win - 1), 2)])
        vals.append(float(ac.max() / e))
        if len(vals) >= 60:
            break
    return float(np.median(vals)) if vals else 0.0


def detect(persons, mic_audio, syncs, t0, n, margin_db=6.0, on_progress=None):
    """One mic per person (convenience wrapper used by tests)."""
    return detect_parts(persons, {p: [(mic_audio[p], syncs[p])] for p in persons}, t0, n, margin_db, on_progress)


def detect_parts(persons, parts, t0, n, margin_db=6.0, on_progress=None):
    """parts: person -> [(local audio, sync)] (several files per person are merged on the master clock).
    Returns dict(active bool [P, n], snr float16 [P, n], energy float32 [n] summed dB, bleed, notes)."""
    P = len(persons)
    L = np.full((P, n), np.nan, np.float32)
    for i, p in enumerate(persons):
        for x, sy in parts[p]:
            g = to_master_grid(levels_db(x), t0, n, sy)
            L[i] = np.where(np.isnan(L[i]), g, np.fmax(L[i], g))
        if on_progress:
            on_progress(0.4 * (i + 1) / P)
    present = ~np.isnan(L)
    Lf = np.where(present, L, -120.0)

    floor = np.array([np.percentile(Lf[i][present[i]], 10) if present[i].any() else -100 for i in range(P)])
    loud = np.array([np.percentile(Lf[i][present[i]], 97) if present[i].any() else -100 for i in range(P)])
    span = np.maximum(loud - floor, 1.0)
    snr = Lf - floor[:, None]
    on = np.maximum(9.0, 0.33 * span)[:, None]
    cand = np.zeros((P, n), bool)
    for i in range(P):
        hi_ = snr[i] > on[i]
        lo_ = snr[i] > on[i] - 4.0
        # hysteresis: extend "on" regions while above the lower threshold
        c = close_gaps(hi_, 3)
        for s, e in _runs(c):
            a = s
            while a > 0 and lo_[a - 1]:
                a -= 1
            b = e
            while b < n and lo_[b]:
                b += 1
            c[a:b] = True
        cand[i] = c & present[i]

    # learn bleed: when i alone is clearly talking, how loud is it in j's mic (relative)?
    bleed = np.full((P, P), -15.0)
    for i in range(P):
        strong = cand[i] & (snr[i] > 0.6 * span[i])
        for j in range(P):
            if i == j:
                continue
            others = np.delete(snr, i, axis=0)
            alone = strong & ~np.any(np.delete(cand, i, axis=0) & (others > np.delete(on, i, axis=0) + 6), axis=0)
            sel = alone & present[j]
            if sel.sum() <= 200:  # strong bleed: nobody ever looks "quiet", so take frames where i is clearly the closest mic
                sel = strong & np.all(snr[i] - others > 4, axis=0) & present[j]
            if sel.sum() > 200:
                bleed[i, j] = float(np.percentile(Lf[j][sel] - Lf[i][sel], 80))
    active = cand.copy()
    for j in range(P):
        for i in range(P):
            if i != j:
                explained = cand[i] & (Lf[j] <= Lf[i] + bleed[i, j] + margin_db)
                active[j] &= ~explained
    if on_progress:
        on_progress(0.6)

    # tidy up: bridge tiny gaps inside words, drop blips, then drop short unvoiced bursts
    notes = {"dropped_noises": 0}
    for i, p in enumerate(persons):
        a = drop_short(close_gaps(active[i], 25), 12)
        for s_, e_ in _runs(a):
            if e_ - s_ < 60:  # < 0.6 s: check it is a voice, not a clink/tap
                Tm = t0 + s_ * HOP_S
                for x, sy in parts[p]:
                    tl = to_local(Tm, sy["offset"], sy["drift"])
                    if 0 <= tl < len(x) / AUDIO_SR:
                        i0 = int(tl * AUDIO_SR)
                        if periodicity(x[i0:i0 + (e_ - s_) * HOP]) < 0.3:
                            a[s_:e_] = False
                            notes["dropped_noises"] += 1
                        break
        active[i] = a
        if on_progress:
            on_progress(0.6 + 0.4 * (i + 1) / P)
    energy = 10 * np.log10(np.sum(10 ** (np.where(present, L, -120.0) / 10), axis=0) + 1e-12).astype(np.float32)
    return {"active": active, "snr": np.clip(snr, -20, 80).astype(np.float16), "energy": energy, "bleed": bleed.tolist(),
            "floor": floor.tolist(), "notes": notes}


def turns(active, persons, t0):
    out = []
    for i, p in enumerate(persons):
        for s, e in _runs(active[i]):
            out.append({"person": p, "start": t0 + s * HOP_S, "end": t0 + e * HOP_S})
    out.sort(key=lambda d: d["start"])
    return out


def show_range(active, t0, coverage, min_density=0.3, window_s=15.0, break_s=45.0):
    """Suggest where the real conversation starts/ends inside `coverage` (start, end) and flag long breaks."""
    any_ = np.any(active, axis=0)
    n = len(any_)
    k0 = int(max(0, (coverage[0] - t0) / HOP_S))
    k1 = int(min(n, (coverage[1] - t0) / HOP_S))
    if k1 - k0 < 100:
        return {"start": coverage[0], "end": coverage[1], "breaks": []}
    w = int(window_s / HOP_S)
    seg = any_[k0:k1].astype(np.float32)
    c = np.cumsum(np.concatenate([[0], seg]))
    dens = (c[w:] - c[:-w]) / w if len(seg) > w else np.array([seg.mean()])
    good = np.flatnonzero(dens >= min_density)
    if not len(good):
        return {"start": coverage[0], "end": coverage[1], "breaks": []}
    first = k0 + good[0]
    last = k0 + good[-1] + w
    sp = np.flatnonzero(any_[first:last])
    s = first + (sp[0] if len(sp) else 0)
    e = first + (sp[-1] if len(sp) else last - first)
    start = max(coverage[0], t0 + s * HOP_S - 1.0)
    end = min(coverage[1], t0 + e * HOP_S + 1.0)
    breaks = []
    for a, b in _runs(~any_[s:e]):
        if (b - a) * HOP_S >= break_s:
            breaks.append({"start": t0 + (s + a) * HOP_S, "end": t0 + (s + b) * HOP_S})
    return {"start": float(start), "end": float(end), "breaks": breaks}
