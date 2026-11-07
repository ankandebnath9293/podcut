import os
import subprocess
import sys

import numpy as np
import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import synth  # noqa: E402

SR = synth.SR
FPS = 30


@pytest.fixture(scope="session")
def footage(tmp_path_factory):
    d = tmp_path_factory.mktemp("footage")
    rng = np.random.default_rng(11)
    people = ("host", "guest1", "guest2")
    clean, turns, total = synth.make_podcast(seed=11, people=people, show=240, pre=25, post=20)
    mics = {p: synth.mic_mix(clean, p, rng, bleed_db=-18) for p in people}
    cam = synth.cam_mix(clean, rng)
    truth = {}

    def add(name, master, start, length, writer, drift=0.0, **kw):
        x = synth.render(master, start, length, drift=drift)
        path = str(d / name)
        writer(path, x, **kw) if kw else writer(path, x)
        truth[path] = {"start": start, "drift": drift}
        return path

    vid = lambda path, x, label="", **kw: synth.write_video(path, x, label, fps=FPS, **kw)
    files = {
        "wide": add("wide.mp4", cam, 0.0, total, lambda p, x: vid(p, x, "WIDE")),
        # host camera ran 40 s longer than everyone (extra footage) and split into two files
        "host_a": add("C0001.MOV", synth.cam_mix(clean, rng), 3.0, 120.0, lambda p, x: vid(p, x, "HOST A")),
        "host_b": add("C0002.MOV", synth.cam_mix(clean, rng), 123.0, total - 123.0, lambda p, x: vid(p, x, "HOST B")),
        "guest1_cam": add("guest1.mkv", synth.cam_mix(clean, rng), 6.5, total - 12, lambda p, x: vid(p, x, "G1")),
        "host_mic": add("host.wav", mics["host"], 1.25, total - 3, synth.write_wav),
        "guest1_mic": add("guest1.mp3", mics["guest1"], 8.0, total - 15, lambda p, x: _enc(p, x, "libmp3lame")),
        "guest2_mic": add("guest2.flac", mics["guest2"], 4.4, total - 10, lambda p, x: _enc(p, x, "flac"), drift=3e-5),
    }
    return {"dir": str(d), "files": files, "truth": truth, "turns": turns, "total": total}


def _enc(path, x, codec):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "pipe:0",
                    "-c:a", codec, path], input=np.asarray(x, np.float32).tobytes(), check=True)




def _enc(path, x, codec):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "pipe:0",
                    "-c:a", codec, path], input=np.asarray(x, np.float32).tobytes(), check=True)
