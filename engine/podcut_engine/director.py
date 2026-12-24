"""Shot director: picks a camera angle for every 0.1 s of the final (silence-cut) timeline.

Rules follow how podcast editors cut:
- the person talking gets their solo shot, held at least `min_shot` seconds (no ping-pong);
- quick back-and-forth, talking over each other or laughing -> a two-shot / wide that shows them;
- 'yeah' / 'hmm' while someone else talks (backchannel) never triggers a cut;
- the cut lands a little before the speaker starts (`lead`), not after;
- a long solo gets a short wider 'reset' at a natural pause every `wide_every` seconds;
- a jump cut (removed silence) is a good moment to change angle, because it hides the jump;
- a bad moment (hand on face, fixing the mic, looking away, out of frame) pushes away from that
  angle, toward a wider shot where the gesture is small, or the listener.
The choice is a Viterbi search over angles with a minimum-shot-length state, so it is globally best
rather than greedy."""
import numpy as np

from .speech import HOP_S, _runs

STEP = 0.1
TIGHT = {"solo": 1.0, "two_shot": 0.6, "wide": 0.35}


def speaker_states(active, snr, t0, T, lead=0.2, backchannel_max=1.0, hold=1.5):
    P, n = active.shape
    cam = active.copy()
    win = int(1.5 / HOP_S)
    for i in range(P):
        others = np.delete(active, i, axis=0).any(axis=0) if P > 1 else np.zeros(n, bool)
        for s, e in _runs(active[i]):
            if (e - s) * HOP_S < backchannel_max and others[max(0, s - win):s].any() and others[e:e + win].any():
                cam[i, s:e] = False
    c = np.concatenate([np.zeros((P, 1)), np.cumsum(cam, axis=1)], axis=1)
    idx = np.clip(((T + lead - t0) / HOP_S).astype(np.int64), 0, n - 1)
    idx2 = np.clip(idx + int(STEP / HOP_S), 0, n)
    frac = (c[:, idx2] - c[:, idx]) / np.maximum(idx2 - idx, 1)
    speaking = frac >= 0.4
    N = len(T)
    held = speaking.copy()
    last, last_k = None, -10 ** 9
    hold_steps = int(hold / STEP)
    for k in range(N):
        if speaking[:, k].any():
            last, last_k = speaking[:, k].copy(), k
        elif last is not None and k - last_k <= hold_steps:
            held[:, k] = last
    multi = held.sum(axis=0) >= 2
    group = np.zeros(N, bool)
    for s, e in _runs(multi):
        if (e - s) * STEP >= 0.5:
            group[s:e] = True
    # back-and-forth: >= 3 changes of single speaker within a 6 s window
    dom = np.where(held.sum(axis=0) == 1, np.argmax(held, axis=0), -1)
    change = np.zeros(N, np.float32)
    prev = -1
    for k in range(N):
        if dom[k] >= 0:
            if prev >= 0 and dom[k] != prev:
                change[k] = 1
            prev = dom[k]
    w = int(3.0 / STEP)
    cc = np.concatenate([[0], np.cumsum(change)])
    lo = np.clip(np.arange(N) - w, 0, N)
    hi = np.clip(np.arange(N) + w, 0, N)
    exchange = (cc[hi] - cc[lo]) >= 3
    # who is involved in a back-and-forth around k
    involved = np.zeros_like(held)
    hc = np.concatenate([np.zeros((P, 1)), np.cumsum(held, axis=1)], axis=1)
    involved[:] = (hc[:, hi] - hc[:, lo]) > 0
    return held, group, exchange & ~group, involved


def costs(angles, persons, held, group, exchange, involved, avail, bad, reaction=False):
    """angles: list of {id, kind, shows}; avail: [A, N] bool; bad: list (per angle) of {person: [N]}.
    Returns [A, N] cost and per-angle 'reason' hints."""
    A, N = len(angles), held.shape[1]
    pidx = {p: i for i, p in enumerate(persons)}
    C = np.zeros((A, N), np.float32)
    nspeak = held.sum(axis=0)
    for a, ang in enumerate(angles):
        shows = np.zeros(len(persons), bool)
        for p in ang["shows"]:
            if p in pidx:
                shows[pidx[p]] = True
        covered = (held & shows[:, None]).sum(axis=0)
        missing = nspeak - covered
        kind = ang["kind"]
        c = np.zeros(N, np.float32)
        # silence (after hold ran out): slight preference for wider shots
        c += np.where(nspeak == 0, {"solo": 0.4, "two_shot": 0.2, "wide": 0.1}[kind], 0)
        one = nspeak == 1
        if kind == "solo":
            c += np.where(one & (covered == 1), 0.0, 0)
            c += np.where(one & (covered == 0), 2.5 if reaction else 6.0, 0)
        else:
            base = 1.2 if kind == "two_shot" else 1.8
            c += np.where(one & (covered == 1), base, 0)
            c += np.where(one & (covered == 0), 6.0, 0)
        many = nspeak >= 2
        allc = many & (missing == 0)
        c += np.where(allc, 0.0 if kind == "two_shot" else (0.3 if kind == "wide" else 0.0), 0)
        c += np.where(many & (missing > 0) & (covered > 0), 2.0 + 1.5 * missing, 0)
        c += np.where(many & (covered == 0), 6.0, 0)
        # back-and-forth and group moments favour shots that hold everyone involved
        inv_n = involved.sum(axis=0)
        inv_cov = (involved & shows[:, None]).sum(axis=0)
        if kind == "solo":
            c += np.where(exchange, 0.8, 0) + np.where(group, 2.0, 0)
        else:
            c += np.where(exchange & (inv_cov == inv_n), -0.8, 0)
            c += np.where(group & (inv_cov >= np.maximum(2, inv_n)), -0.5, 0)
        # visual quality: speaker's bad moments count fully, listeners' less; tight shots show it most
        worst = np.zeros(N, np.float32)
        for p, arr in bad[a].items():
            if p not in pidx:
                continue
            w = np.where(held[pidx[p]], 1.0, 0.6)
            worst = np.maximum(worst, w * arr)
        c += 7.0 * TIGHT[kind] * worst
        # tie-break between two-shots: the one where the speaker faces the camera
        fr = ang.get("front", {})
        for p in ang["shows"]:
            if p in pidx and kind != "solo":
                c += np.where(held[pidx[p]] & one, 0.5 * (1 - fr.get(p, 0.5)), 0)
        c = np.where(avail[a], c, np.inf)
        C[a] = c
    return C


def viterbi(C, min_steps, switch_cost=2.5, cut_steps=None, jump_bonus=2.2, jump_penalty=1.5, solo_mask=None):
    """C: [A, N]. Shots shorter than min_steps are allowed only when forced (angle unavailable).
    cut_steps: bool [N] true where a removed silence joins (jump cut) -> switching there is cheap,
    staying on a solo across it is penalised (the jump would show)."""
    A, N = C.shape
    D = max(1, min_steps)
    INF = np.float32(1e18)
    Cf = np.where(np.isfinite(C), C, INF).astype(np.float32)
    Cf[:, ~np.isfinite(C).any(axis=0)] = 0  # no camera rolling: no preference (all-INF would erase the search)
    dp = np.full((A, D + 1), INF, np.float32)
    dp[:, D] = Cf[:, 0]
    bp_kind = np.zeros((N, A, D + 1), np.int16)  # encodes previous (a, d) as a*(D+1)+d
    cut_steps = np.zeros(N, bool) if cut_steps is None else cut_steps
    solo_mask = np.zeros(A, bool) if solo_mask is None else solo_mask
    ar = np.arange(A)
    for k in range(1, N):
        new = np.full((A, D + 1), INF, np.float32)
        bpk = np.zeros((A, D + 1), np.int16)
        # stay: d -> d+1 (capped at D)
        stay_pen = np.where(solo_mask & cut_steps[k], jump_penalty, 0).astype(np.float32)
        new[:, 1:D] = dp[:, 0:D - 1] + stay_pen[:, None]
        bpk[:, 1:D] = ar[:, None] * (D + 1) + np.arange(0, D - 1)[None, :]
        s1 = dp[:, D - 1] + stay_pen
        s2 = dp[:, D] + stay_pen
        take2 = s2 <= s1
        new[:, D] = np.where(take2, s2, s1)
        bpk[:, D] = ar * (D + 1) + np.where(take2, D, D - 1)
        # switch from a finished shot (d == D), or forced early switch at a high price
        sw = switch_cost - (jump_bonus if cut_steps[k] else 0.0)
        fin = dp[:, D] + sw
        early = dp[:, :D].min(axis=1) + 20.0
        early_d = dp[:, :D].argmin(axis=1)
        for b in range(A):
            f = fin.copy()
            f[b] = INF
            e = early.copy()
            e[b] = INF
            i1, i2 = int(np.argmin(f)), int(np.argmin(e))
            if f[i1] <= e[i2]:
                new[b, 0], bpk[b, 0] = f[i1], i1 * (D + 1) + D
            else:
                new[b, 0], bpk[b, 0] = e[i2], i2 * (D + 1) + int(early_d[i2])
        new += Cf[:, k][:, None]
        np.minimum(new, INF, out=new)
        dp = new
        bp_kind[k] = bpk
    a, d = np.unravel_index(int(np.argmin(dp)), dp.shape)
    path = np.zeros(N, np.int64)
    for k in range(N - 1, -1, -1):
        path[k] = a
        if k > 0:
            code = int(bp_kind[k][a, d])
            a, d = divmod(code, D + 1)
    return path


def _segments(path):
    segs = []
    s = 0
    for k in range(1, len(path) + 1):
        if k == len(path) or path[k] != path[s]:
            segs.append([s, k, int(path[s])])
            s = k
    return segs


def insert_resets(path, angles, C, held, wide_every, min_steps, reset_len=3.5):
    """Break solos longer than wide_every with a short wider shot at the best pause."""
    seg = _segments(path)
    L = int(wide_every / STEP)
    rl = int(reset_len / STEP)
    out = path.copy()
    use_two = True
    for s, e, a in seg:
        if angles[a]["kind"] != "solo" or (e - s) <= L:
            continue
        spk = angles[a]["shows"][0]
        opts = [b for b, ang in enumerate(angles) if ang["kind"] != "solo" and spk in ang["shows"]]
        if not opts:
            continue
        m = int((e - s) // L)  # number of resets, spread evenly
        for j in range(m):
            k = s + int((j + 1) * (e - s) / (m + 1)) - rl // 2
            lo, hi = max(s + min_steps, k - int(8 / STEP)), min(e - rl - min_steps, k + int(8 / STEP))
            if hi <= lo:
                continue
            opts.sort(key=lambda b: (angles[b]["kind"] != ("two_shot" if use_two else "wide")))
            best = None
            for kk in range(lo, hi):
                for b in opts[:2]:
                    v = float(np.sum(C[b, kk:kk + rl]))
                    # prefer starting the reset right after a pause in speech
                    pause = -3.0 if not held[:, max(0, kk - 1)].any() else 0.0
                    if np.isfinite(v) and (best is None or v + pause < best[0]):
                        best = (v + pause, kk, b)
            if best is None:
                continue
            _, kk, b = best
            out[kk:kk + rl] = b
            use_two = not use_two
    return out


def open_wide(path, angles, C, seconds=4.0, min_steps=20):
    n = int(seconds / STEP)
    wides = [b for b, a in enumerate(angles) if a["kind"] == "wide" and np.all(np.isfinite(C[b, :n]))]
    if not wides:
        wides = [b for b, a in enumerate(angles) if a["kind"] == "two_shot" and np.all(np.isfinite(C[b, :n]))]
    if wides and len(path) > 3 * n:
        path = path.copy()
        path[:n] = wides[0]
        # don't leave a sliver of the previous shot after the opening wide
        k = n
        while k < len(path) and path[k] == path[n] and path[n] != wides[0]:
            k += 1
        if path[n] != wides[0] and k - n < min_steps:
            path[n:k] = wides[0]
    return path


def snap_to_joins(shots, joins, reach=0.3):
    """The director works on a 0.1 s grid, silence cuts on frames. A switch that lands just beside a cut would
    flash the wrong camera for a few frames, so move it exactly onto the cut."""
    joins = np.asarray(joins)
    if not len(joins):
        return shots
    for prev, sh in zip(shots, shots[1:]):
        j = float(joins[np.argmin(np.abs(joins - sh["start"]))])
        if abs(j - sh["start"]) <= reach and prev["start"] < j < sh["end"]:
            prev["end"] = sh["start"] = j
    return shots


def direct(angles, persons, held, group, exchange, involved, avail, bad, settings, cut_steps=None):
    """Returns list of shots: {start, end (output seconds), angle, kind}."""
    min_steps = int(round(settings.get("min_shot", 2.0) / STEP))
    C = costs(angles, persons, held, group, exchange, involved, avail, bad, settings.get("reaction_cutaways", False))
    if not len(angles) or C.shape[1] == 0:
        return []
    solo_mask = np.array([a["kind"] == "solo" for a in angles])
    path = viterbi(C, min_steps, settings.get("switch_cost", 2.5), cut_steps, solo_mask=solo_mask)
    if settings.get("wide_every", 45) > 0:
        path = insert_resets(path, angles, C, held, settings.get("wide_every", 45), min_steps)
    if settings.get("open_wide", True):
        path = open_wide(path, angles, C, min_steps=min_steps)
    shots = []
    for s, e, a in _segments(path):
        shots.append({"start": round(s * STEP, 3), "end": round(e * STEP, 3), "angle": angles[a]["id"],
                      "kind": angles[a]["kind"]})
    return shots
