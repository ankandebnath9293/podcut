"""Silence removal on the master clock. Cut points snap to the quietest 10 ms near the pause edge and
then to the sequence frame grid, so no cut lands mid-syllable or between frames."""
import numpy as np

from .speech import HOP_S, _runs


def snap_frames(T, origin, fps):
    return origin + np.round((T - origin) * fps) / fps


def kept_ranges(active, energy, t0, show, fps, cut_silences=True, min_silence=0.8, pad=0.25, cut_breaks=(),
                min_keep=0.4):
    """active: [P, n] bool (raw voice activity, backchannels included); energy: [n] summed mic dB;
    show: (start, end) master seconds. Returns list of (start, end) master seconds to keep."""
    start, end = show
    s_snap = snap_frames(np.array([start]), start, fps)[0]
    removed = [(float(b["start"]), float(b["end"])) for b in cut_breaks]
    if cut_silences:
        any_ = np.any(active, axis=0)
        k0 = max(0, int((start - t0) / HOP_S))
        k1 = min(len(any_), int((end - t0) / HOP_S))
        for a, b in _runs(~any_[k0:k1]):
            if (b - a) * HOP_S < min_silence:
                continue
            ca = k0 + a + int(pad / HOP_S)
            cb = k0 + b - int(pad / HOP_S)
            if cb - ca < 3:
                continue
            removed.append((t0 + _quietest(energy, ca, 4) * HOP_S, t0 + _quietest(energy, cb, 4) * HOP_S))
    removed.sort()
    keep = []
    cur = start
    for a, b in removed:
        a, b = max(a, start), min(b, end)
        if b <= cur:
            continue
        if a > cur:
            keep.append([cur, a])
        cur = max(cur, b)
    if cur < end:
        keep.append([cur, end])
    out = []
    for a, b in keep:
        a, b = snap_frames(np.array([a, b]), s_snap, fps)
        if out and a - out[-1][1] < 1.0 / fps + 1e-9:
            out[-1][1] = b  # gap vanished after snapping
        elif b - a >= min_keep:
            out.append([float(a), float(b)])
        elif out:
            out[-1][1] = float(b)  # too short to stand alone: keep the pause instead of a flash frame
    return [tuple(x) for x in out]


def _quietest(energy, k, radius):
    lo, hi = max(0, k - radius), min(len(energy), k + radius + 1)
    if hi <= lo:
        return k
    return lo + int(np.argmin(energy[lo:hi]))


def out_to_master(kept):
    """Helper arrays for mapping output time <-> master time."""
    starts = np.array([a for a, _ in kept])
    lens = np.array([b - a for a, b in kept])
    out_starts = np.concatenate([[0.0], np.cumsum(lens)[:-1]]) if len(lens) else np.zeros(0)
    return starts, lens, out_starts


def master_at(out_t, kept_maps):
    starts, lens, out_starts = kept_maps
    i = np.clip(np.searchsorted(out_starts, out_t, side="right") - 1, 0, max(0, len(starts) - 1))
    return starts[i] + (out_t - out_starts[i]), i
