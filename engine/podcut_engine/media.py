"""ffprobe / ffmpeg wrappers. ffmpeg reads practically every container and codec,
so the engine never depends on AVFoundation for decoding."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from fractions import Fraction

import numpy as np

AUDIO_SR = 16000  # analysis rate; exports always point at the original files
ACTIVE = set()  # running ffmpeg processes, killed if the app stops the engine


class MediaError(Exception):
    pass


def tool(name):
    """Bundled binary first (app Resources/bin), then PODCUT_<NAME>, then PATH."""
    env = os.environ.get("PODCUT_" + name.upper())
    if env and os.path.exists(env):
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (os.path.join(here, "..", "..", "bin", name), os.path.join(here, "..", "bin", name)):
        if os.path.exists(cand):
            return os.path.abspath(cand)
    found = shutil.which(name)
    if not found:
        raise MediaError(f"{name} not found. Reinstall PodCut or set PODCUT_{name.upper()}.")
    return found


def _fps(s):
    try:
        f = Fraction(s)
        return float(f) if f > 0 else None
    except (ValueError, ZeroDivisionError, TypeError):
        return None


def probe(path):
    if not os.path.exists(path):
        raise MediaError(f"File not found: {path}")
    cmd = [tool("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise MediaError(f"Reading file info timed out (drive asleep or disconnected?): {path}")
    if r.returncode != 0:
        raise MediaError(f"Can't read {os.path.basename(path)}: {r.stderr.strip()[:300] or 'unknown format or damaged file'}")
    info = json.loads(r.stdout or "{}")
    fmt = info.get("format", {})
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    durs = [float(x) for x in [fmt.get("duration")] + [s.get("duration") for s in streams] if x not in (None, "N/A")]
    out = {
        "path": path,
        "container": fmt.get("format_name", ""),
        "size": int(fmt.get("size") or os.path.getsize(path)),
        "duration": max(durs) if durs else 0.0,
        "start_time": float(fmt.get("start_time") or 0.0),
        "has_video": v is not None,
        "has_audio": a is not None,
        "timecode": (fmt.get("tags", {}) or {}).get("timecode") or ((v or {}).get("tags", {}) or {}).get("timecode"),
    }
    if v:
        rf, af = _fps(v.get("r_frame_rate")), _fps(v.get("avg_frame_rate"))
        out.update(video_codec=v.get("codec_name"), width=int(v.get("width") or 0), height=int(v.get("height") or 0),
                   fps=rf or af or 30.0, fps_str=v.get("r_frame_rate"),
                   vfr=bool(rf and af and abs(rf - af) / rf > 0.01))
        turn = next((float(x["rotation"]) for x in v.get("side_data_list", []) if "rotation" in x), 0)
        if round(turn) % 180:  # filmed upright: ffmpeg and Premiere both show it turned
            out["width"], out["height"] = out["height"], out["width"]
    # where audio starts relative to the picture (AAC priming in MKV, late audio on some cameras)
    vs = float((v or {}).get("start_time") or 0.0) if v else None
    as_ = float((a or {}).get("start_time") or 0.0) if a else None
    out["audio_shift"] = round(as_ - vs, 6) if (vs is not None and as_ is not None) else 0.0
    if a:
        if out["container"] not in ("mp3", "aac") and a.get("duration") not in (None, "N/A"):  # those two only estimate it
            out["audio_duration"] = float(a["duration"])
        out.update(audio_codec=a.get("codec_name"), sample_rate=int(a.get("sample_rate") or 0),
                   channels=int(a.get("channels") or 0))
    if out["duration"] <= 0:
        raise MediaError(f"{os.path.basename(path)} has no readable duration (damaged or still recording?)")
    return out


def fingerprint(path):
    """Cheap identity: size + mtime + hash of first/last MB. Used for cache keys and relinking."""
    st = os.stat(path)
    h = hashlib.sha1(str(st.st_size).encode())
    with open(path, "rb") as f:
        h.update(f.read(1 << 20))
        if st.st_size > 2 << 20:
            f.seek(-(1 << 20), os.SEEK_END)
            h.update(f.read(1 << 20))
    return h.hexdigest()[:16]


def _channel_filter(channel):
    if channel == "left":
        return ["-af", "pan=mono|c0=c0"]
    if channel == "right":
        return ["-af", "pan=mono|c0=c1"]
    return ["-ac", "1"]


def _hwaccel_args():
    return ["-hwaccel", "videotoolbox"] if sys.platform == "darwin" else []


def extract(path, audio_out, info, frames_fps=0.0, frame_w=640, channel="mix", threads=0, on_frame=None, on_progress=None):
    """One read of the file: writes 16 kHz mono float32 audio to audio_out and, if frames_fps > 0, streams
    small RGB frames to on_frame(index, time_sec, ndarray HxWx3). Audio is written to a temp file then renamed,
    so an interrupted run never leaves a half file that looks complete."""
    want_audio = info.get("has_audio") and audio_out
    if want_audio and channel == "right" and info.get("channels", 2) < 2:
        raise MediaError(f"{os.path.basename(path)} has only one channel. Set this mic to Both or Left.")
    want_frames = frames_fps > 0 and info.get("has_video") and on_frame is not None
    if not want_audio and not want_frames:
        return
    cmd = [tool("ffmpeg"), "-nostdin", "-v", "error", "-y"]
    if threads:
        cmd += ["-threads", str(threads)]
    if want_frames:
        cmd += _hwaccel_args()
    cmd += ["-i", path]
    tmp = audio_out + ".part" if want_audio else None
    if want_audio:
        cmd += ["-map", "0:a:0", "-vn"] + _channel_filter(channel) + ["-ar", str(AUDIO_SR), "-f", "f32le", tmp]
    fh = 0
    if want_frames:
        w, h = info.get("width") or 16, info.get("height") or 9
        fh = max(2, int(round(frame_w * h / w / 2)) * 2)
        cmd += ["-map", "0:v:0", "-an", "-vf", f"fps={frames_fps},scale={frame_w}:{fh}", "-pix_fmt", "rgb24",
                "-f", "rawvideo", "pipe:1"]
    log = open(os.devnull if not audio_out else audio_out + ".log", "w")
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE if want_frames else subprocess.DEVNULL, stderr=log)
    ACTIVE.add(p)
    try:
        dur = info.get("duration") or 1
        if want_frames:
            size = frame_w * fh * 3
            i = 0
            while True:
                buf = p.stdout.read(size)
                if len(buf) < size:
                    break
                t = i / frames_fps
                on_frame(i, t, np.frombuffer(buf, np.uint8).reshape(fh, frame_w, 3))
                if on_progress and i % 20 == 0:
                    on_progress(min(1.0, t / dur))
                i += 1
        rc = p.wait()
    except BaseException:
        p.kill()
        p.wait()
        raise
    finally:
        ACTIVE.discard(p)
        log.close()
    if rc != 0:
        msg = open(audio_out + ".log").read()[-400:] if audio_out and os.path.exists(audio_out + ".log") else ""
        raise MediaError(f"Decoding failed for {os.path.basename(path)}: {msg.strip() or 'ffmpeg error ' + str(rc)}")
    if want_audio:
        # an unplugged drive or half-copied file can end early without an ffmpeg error; never cache that as complete
        want, got = info.get("audio_duration") or 0, os.path.getsize(tmp) / 4 / AUDIO_SR
        if got < want * 0.99 - 2:
            raise MediaError(f"{os.path.basename(path)} stopped after {got:.0f} s of {want:.0f} s. Is the drive still "
                             "connected? If so, copy the file again.")
        os.replace(tmp, audio_out)
    if on_progress:
        on_progress(1.0)


def load_audio(f32_path):
    """Memory-mapped so a 3-hour track doesn't sit in RAM."""
    if not os.path.exists(f32_path) or os.path.getsize(f32_path) == 0:
        return np.zeros(0, np.float32)
    return np.memmap(f32_path, dtype=np.float32, mode="r")


# Containers Premiere imports badly or not at all; we rewrap them (no re-encode) for the XML.
PREMIERE_UNSAFE = {"matroska", "webm", "ogg", "flac"}


def premiere_unsafe(info):
    names = set((info.get("container") or "").split(","))
    return bool(names & PREMIERE_UNSAFE)


def rewrap_for_premiere(path, out_dir, info, fp=""):
    """Stream-copy into MOV (video) or WAV (audio-only). Returns new path. Picture is copied, sound becomes PCM.
    fp (file fingerprint) keeps two cards that both hold a C0001 from sharing one copy."""
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(path))[0] + ("_" + fp[:6] if fp else "")
    if info.get("has_video"):
        out = os.path.join(out_dir, base + ".mov")
        cmd = [tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", path, "-map", "0:V:0", "-map", "0:a?",
               "-c:v", "copy", "-c:a", "pcm_s24le", out + ".part.mov"]
    else:
        out = os.path.join(out_dir, base + ".wav")
        cmd = [tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", path, "-map", "0:a", "-c:a", "pcm_s24le", out + ".part.wav"]
    if os.path.exists(out):
        return out
    if info.get("video_codec") in ("vp8", "vp9", "av1"):
        raise MediaError(f"Premiere can't open {os.path.basename(path)} ({info['video_codec'].upper()} video). "
                         "Convert it to H.264 or ProRes and add that file instead.")
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        if os.path.exists(cmd[-1]):
            os.remove(cmd[-1])
        raise MediaError(f"Couldn't make a Premiere-friendly copy of {os.path.basename(path)}: {r.stderr[-300:]}")
    os.replace(cmd[-1], out)
    return out
