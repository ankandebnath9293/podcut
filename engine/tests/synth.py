"""Synthetic podcast generator for tests: speech-like voices with known turns, bleed, room echo,
offsets, clock drift, split camera files and extra footage. Ground truth comes back with the audio."""
import os
import subprocess

import numpy as np

SR = 16000


def voice(rng, dur, f0, sr=SR):
    """Syllable bursts with harmonics + formant noise; fills `dur` seconds."""
    out = np.zeros(int(dur * sr), np.float32)
    t = 0.0
    while t < dur - 0.3:
        L = rng.uniform(0.08, 0.28)
        n = int(L * sr)
        tt = np.arange(n) / sr
        f = f0 * (1 + 0.08 * np.sin(2 * np.pi * rng.uniform(2, 5) * tt) + rng.uniform(-0.1, 0.1))
        ph = 2 * np.pi * np.cumsum(f) / sr
        s = sum(np.sin(k * ph) / k for k in range(1, 8))
        s += 0.3 * rng.standard_normal(n)
        env = np.sin(np.pi * np.arange(n) / n) ** 0.7
        i = int(t * sr)
        out[i:i + n] += (0.25 * s * env).astype(np.float32)[: len(out) - i]
        t += L + rng.uniform(0.02, 0.12)
    return out


def make_podcast(seed=1, people=("host", "guest1"), show=180.0, pre=20.0, post=15.0):
    """Returns master-clock tracks: clean voice per person and turn list [(start, end, person)]."""
    rng = np.random.default_rng(seed)
    total = pre + show + post
    n = int(total * SR)
    clean = {p: np.zeros(n, np.float32) for p in people}
    turns = []
    t = pre
    f0s = {p: f for p, f in zip(people, (115, 210, 160, 135))}
    cur = 0
    while t < pre + show - 2:
        p = people[cur % len(people)]
        L = min(rng.uniform(3, 14), pre + show - t)
        v = voice(rng, L, f0s[p])
        i0 = int(t * SR)
        m = min(len(v), n - i0)
        clean[p][i0:i0 + m] += v[:m]
        turns.append((t, t + L, p))
        t += L + rng.uniform(0.3, 2.5)
        if rng.random() < 0.15:  # long silence that should be cut
            t += rng.uniform(1.5, 3.0)
        cur += 1 if rng.random() < 0.85 else 2
    # pre-show chatter at low level from host only
    v = 0.3 * voice(rng, 7, f0s[people[0]])
    clean[people[0]][int(5 * SR):int(5 * SR) + len(v)] += v
    return clean, turns, total


def room(x, rng, rt=0.25):
    ir_n = int(rt * SR)
    ir = rng.standard_normal(ir_n) * np.exp(-np.arange(ir_n) / (ir_n / 6))
    ir[0] = 4.0
    ir /= np.abs(ir).sum() / 3
    nfft = 1 << (len(x) + ir_n).bit_length()
    y = np.fft.irfft(np.fft.rfft(x, nfft) * np.fft.rfft(ir, nfft), nfft)[: len(x)]
    return y.astype(np.float32)


def render(master, start, length, offset_extra=0.0, drift=0.0):
    """Cut a source from master clock: source local t maps to master T = start + t*(1+drift)."""
    n = int(length * SR)
    t = np.arange(n) / SR
    T = start + offset_extra + t * (1 + drift)
    return np.interp(T * SR, np.arange(len(master)), master, left=0, right=0).astype(np.float32)


def mic_mix(clean, owner, rng, bleed_db=-20.0, noise_db=-55.0):
    g = 10 ** (bleed_db / 20)
    x = clean[owner].copy()
    for p, v in clean.items():
        if p != owner:
            x += g * np.roll(v, 40)
    x += 10 ** (noise_db / 20) * rng.standard_normal(len(x)).astype(np.float32)
    return x


def cam_mix(clean, rng, noise_db=-45.0):
    x = sum(clean.values())
    x = room(x, rng)
    x += 10 ** (noise_db / 20) * rng.standard_normal(len(x)).astype(np.float32)
    return 0.5 * x


def write_wav(path, x, sr=SR):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", "pipe:0", path],
                   input=np.asarray(x, np.float32).tobytes(), check=True)


def write_video(path, audio, label, fps=30, size="320x180", vcodec="libx264", extra=()):
    dur = len(audio) / SR
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={fps}:duration={dur}",
           "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "pipe:0", "-shortest",
           "-vf", f"drawtext=text='{label}':fontsize=20:x=10:y=10:fontcolor=white" if _has_drawtext() else "null",
           "-c:v", vcodec, "-preset", "ultrafast", "-g", str(fps), "-c:a", "aac", "-b:a", "96k", *extra, path]
    subprocess.run(cmd, input=np.asarray(audio, np.float32).tobytes(), check=True)


_dt = None


def _has_drawtext():
    global _dt
    if _dt is None:
        r = subprocess.run(["ffmpeg", "-v", "error", "-filters"], capture_output=True, text=True)
        _dt = " drawtext " in r.stdout
    return _dt
