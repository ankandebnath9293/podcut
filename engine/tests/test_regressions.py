"""Bugs found in v1.0.0, kept here so they stay fixed."""
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from urllib.parse import unquote

import numpy as np
import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import synth  # noqa: E402
from podcut_engine import cuts, director, gemini, shorts  # noqa: E402
from podcut_engine.project import Job  # noqa: E402


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    d = tmp_path_factory.mktemp("reg")
    rng = np.random.default_rng(3)
    clean, _, _ = synth.make_podcast(seed=3, people=("host", "guest"), show=70, pre=6, post=5)
    left, right = (synth.mic_mix(clean, p, rng) for p in ("host", "guest"))
    f = {"stereo": str(d / "recorder.wav"), "a": str(d / "a.mp4"), "b": str(d / "b.mp4")}
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(synth.SR), "-ac", "2", "-i", "pipe:0", f["stereo"]],
                   input=np.stack([left, right], 1).astype(np.float32).tobytes(), check=True)
    for k in "ab":
        synth.write_video(f[k], synth.cam_mix(clean, rng), k)
    return f


def edit(tmp_path, people, **kw):
    p = {"id": "r", "name": "R", "people": people, "cache_dir": str(tmp_path / "c"), "export_dir": str(tmp_path / "e"), **kw}
    (tmp_path / "p.json").write_text(json.dumps(p))
    job = Job(str(tmp_path / "p.json"), lambda *a, **k: None)
    job.analyze()
    return job, job.build()


def test_stereo_recorder_keeps_people_apart(clips, tmp_path):
    """Host on the left, guest on the right: v1.0.0 exported the guest's side for both."""
    _, res = edit(tmp_path, [
        {"id": "h", "name": "H", "mics": [{"path": clips["stereo"], "channel": "left"}], "camera": [clips["a"]]},
        {"id": "g", "name": "G", "mics": [{"path": clips["stereo"], "channel": "right"}], "camera": [clips["b"]]}])
    root = ET.parse(res["xml"]).getroot()
    url = {f.get("id"): unquote(f.find("pathurl").text) for f in root.iter("file") if f.find("pathurl") is not None}
    tracks = [{url[c.find("file").get("id")] for c in t.findall("clipitem")} for t in root.findall("sequence/media/audio/track")]
    assert ["recorder_left" in "".join(tracks[0]), "recorder_right" in "".join(tracks[1])] == [True, True], tracks


def test_camera_file_can_also_be_the_mic(clips, tmp_path):
    _, res = edit(tmp_path, [{"id": k, "name": k, "mics": [{"path": clips[k]}], "camera": [clips[k]]} for k in "ab"])
    assert {a["id"] for a in res["angles"]} == {"solo_a", "solo_b"}


def test_no_flash_frames_at_silence_cuts(clips, tmp_path):
    _, res = edit(tmp_path, [
        {"id": "h", "name": "H", "mics": [{"path": clips["stereo"], "channel": "left"}], "camera": [clips["a"]]},
        {"id": "g", "name": "G", "mics": [{"path": clips["stereo"], "channel": "right"}], "camera": [clips["b"]]}])
    joins = cuts.out_to_master(res["kept"])[2][1:]
    off = [round(float(np.min(np.abs(joins - s["start"]))) * 30) for s in res["shots"][1:]]
    assert len(off) > 3 and not [x for x in off if 0 < x <= 8], off


def test_snap_keeps_order():
    shots = [{"start": 0.0, "end": 4.1}, {"start": 4.1, "end": 6.2}, {"start": 6.2, "end": 9.0}]
    director.snap_to_joins(shots, [4.0, 8.0])
    assert [(s["start"], s["end"]) for s in shots] == [(0.0, 4.0), (4.0, 6.2), (6.2, 9.0)]


def test_word_after_break_does_not_restore_the_break():
    act = np.zeros((1, 20000), bool)
    act[0, 100:3000] = act[0, 9000:9020] = act[0, 12000:19000] = True
    kept = cuts.kept_ranges(act, np.zeros(20000), 0.0, (0, 200), 30, True, 0.8, 0.0, [{"start": 30.0, "end": 90.0}])
    assert sum(b - a for a, b in kept) < 105 and any(a < 90.1 < b for a, b in kept), kept


def test_shorts_follow_the_words_after_a_rebuild(clips, tmp_path):
    people = [{"id": k, "name": k, "mics": [{"path": clips[k]}], "camera": [clips[k]]} for k in "ab"]
    job, res = edit(tmp_path, people)
    job.save("shorts.json", {"items": [{"n": 1, "status": "approved", "start": 20.0, "end": 32.0, "duration": 12.0}]})
    before = float(cuts.master_at(np.array([20.0]), cuts.out_to_master(res["kept"]))[0][0])
    job.p["trim"] = {"start": res["kept"][0][0] + 8, "end": res["kept"][-1][1]}
    res = job.build()
    it = job.load("shorts.json")["items"][0]
    after = float(cuts.master_at(np.array([it["start"]]), cuts.out_to_master(res["kept"]))[0][0])
    assert it["start"] < 15 and abs(after - before) < 0.05
    job.p["trim"] = {"start": before + 15, "end": res["kept"][-1][1]}  # now the clip itself is trimmed away
    job.build()
    assert job.load("shorts.json")["items"] == []


def test_split_channel_and_rewraps_do_not_collide(clips, tmp_path):
    from podcut_engine import media
    out = []
    for i, src in enumerate((clips["a"], clips["b"])):
        d = tmp_path / f"card{i}"
        d.mkdir()
        mkv = str(d / "C0001.mkv")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-c", "copy", mkv], check=True)
        out.append(media.rewrap_for_premiere(mkv, str(tmp_path / "m"), media.probe(mkv), media.fingerprint(mkv)))
    assert out[0] != out[1] and all(os.path.exists(p) for p in out)


def test_srt_time_rounds_into_the_next_second():
    assert shorts._srt_time(59.9996) == "00:01:00,000"
    assert shorts._srt_time(3661.25) == "01:01:01,250"


@pytest.mark.parametrize("code,body,want", [
    (404, '{"error":{"message":"models/x is not found"}}', "isn't available to your key"),
    (400, '{"error":{"message":"API key not valid"}}', "rejected the API key"),
    (403, '{"error":{"message":"User location is not supported"}}', "location is not supported")])
def test_gemini_errors_say_what_is_wrong(monkeypatch, code, body, want):
    import io
    import urllib.error

    def fail(req, timeout):
        raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(body.encode()))
    monkeypatch.setattr(gemini.urllib.request, "urlopen", fail)
    with pytest.raises(gemini.GeminiError, match=want):
        gemini.Gemini("k").test()


def test_dropped_connection_is_retried(monkeypatch):
    import http.client
    calls = []

    def drop(req, timeout):
        calls.append(1)
        raise http.client.RemoteDisconnected("gone")
    monkeypatch.setattr(gemini.urllib.request, "urlopen", drop)
    monkeypatch.setattr(gemini.time, "sleep", lambda s: None)
    with pytest.raises(gemini.GeminiError, match="Can't reach Gemini"):
        gemini.Gemini("k").test()
    assert len(calls) == 2


def test_bangla_names_keep_their_vowel_signs():
    from podcut_engine.project import _safe
    assert _safe("বাংলা পডকাস্ট: ১") == "বাংলা পডকাস্ট_ ১"
    assert shorts._slug("সেরা মুহূর্ত?") == "সেরা মুহূর্ত"


# ---------- found in the v1.0.1 audit ----------
def long_audio(seconds, seed=3):
    rng = np.random.default_rng(seed)
    env, i = np.zeros(int(seconds * 100), np.float32), 0
    while i < len(env):
        n = int(rng.integers(8, 30))
        env[i:i + n] = rng.uniform(.05, .4)
        i += n + int(rng.integers(2, 40))
    return rng.standard_normal(len(env) * 160).astype(np.float32) * np.repeat(env, 160)


def recorded(master, start, length, ppm=0.0, seed=1):
    """The master heard by a recorder that starts at `start` and whose clock runs `ppm` off."""
    out, rng = np.empty(int(length * 16000), np.float32), np.random.default_rng(seed)
    for s in range(0, len(out), 960000):
        e = min(len(out), s + 960000)
        idx = (start + np.arange(s, e) / 16000 * (1 + ppm * 1e-6)) * 16000
        a, b = max(0, int(idx[0]) - 2), min(len(master), int(idx[-1]) + 3)
        out[s:e] = np.interp(idx, np.arange(a, b), master[a:b]) + 0.002 * rng.standard_normal(e - s)
    return out


@pytest.mark.parametrize("ppm", [50, 100])
def test_clock_drift_is_found_on_long_shows(ppm):
    from podcut_engine import sync
    dur, start = 4500.0, 7.3
    m = long_audio(dur + 40)
    ref, src = recorded(m, 0, dur + 40), recorded(m, start, dur, ppm, 2)
    _, s = sync.sync_all([{"id": "cam", "duration": dur + 40, "kind": "camera", "angle_kind": "wide"},
                          {"id": "mic", "duration": dur, "kind": "mic"}], {"cam": ref, "mic": src})
    y = s["mic"]
    err = [(sync.to_local(T, y["offset"], y["drift"]) - (T - start) / (1 + ppm * 1e-6)) * 1000 for T in (40, dur / 2, dur - 30)]
    assert max(map(abs, err)) < 3 and y["confidence"] >= 8, (err, y)


def test_split_files_wait_for_the_file_that_overlaps_them():
    from podcut_engine import sync
    m = long_audio(620)
    spec = {"wideA": (0, 310, "camera", "wide"), "wideB": (310, 290, "camera", "wide"), "solo": (1, 598, "camera", "solo"),
            "micA": (2, 298, "mic", None), "micB": (330, 268, "mic", None)}
    ref, s = sync.sync_all([{"id": k, "duration": v[1], "kind": v[2], "angle_kind": v[3]} for k, v in spec.items()],
                           {k: recorded(m, v[0], v[1], 0, i) for i, (k, v) in enumerate(spec.items())})
    for k, v in spec.items():
        assert abs(s[k]["offset"] - (v[0] - spec[ref][0])) < 0.01, (k, s[k])


def test_moment_without_any_camera_does_not_freeze_the_edit():
    angles = [{"id": "solo_h", "kind": "solo", "shows": ["h"]}, {"id": "solo_g", "kind": "solo", "shows": ["g"]}]
    n, active = 1200, np.zeros((2, 12000), bool)
    for k in range(12):
        active[k % 2, k * 1000:k * 1000 + 950] = True
    held, group, ex, inv = director.speaker_states(active, None, 0.0, np.arange(n) * 0.1, lead=0.0)
    avail = np.ones((2, n), bool)
    avail[:, 0] = avail[:, 300] = False
    shots = director.direct(angles, ["h", "g"], held, group, ex, inv, avail, [{"h": np.zeros(n)}, {"g": np.zeros(n)}],
                            {"wide_every": 0, "open_wide": False})
    assert len(shots) >= 10, shots


def test_keep_break_really_keeps_it():
    act = np.zeros((1, 30000), bool)
    for s in [*range(0, 100, 5), *range(160, 300, 5)]:
        act[0, s * 100:s * 100 + 450] = True
    br = [{"start": 99.5, "end": 160.0}]
    energy = np.where(act[0], -20, -60).astype(np.float32)
    kept = cuts.kept_ranges(act, energy, 0.0, (0, 300), 30.0, True, 0.8, 0.25, (), keep_breaks=br)
    assert any(a < 101 and b > 159 for a, b in kept)


def test_loud_bleed_does_not_make_everyone_talk():
    from podcut_engine import speech
    people, rng = ("host", "guest1", "guest2"), np.random.default_rng(9)
    clean, turns, total = synth.make_podcast(seed=9, people=people, show=200)
    mics = {p: synth.mic_mix(clean, p, rng, bleed_db=-8) for p in people}
    act = speech.detect(people, mics, {p: {"offset": 0, "drift": 0} for p in people}, 0.0, int(total / 0.01))["active"]
    for i, p in enumerate(people):
        others = np.zeros(act.shape[1], bool)
        for a, b, q in turns:
            others[int(a * 100):int(b * 100)] |= q != p
        assert act[i][others].mean() < 0.15, (p, act[i][others].mean())


def _timeline(cam, mic, kept, **kw):
    import re
    from podcut_engine import export_xml
    info = {"duration": 300.0, "fps": 30.0, "has_video": True, "has_audio": True, "width": 3840, "height": 2160}
    media = {p[0]: dict(info, duration=p[2]) for p in cam + mic}
    xml, total = export_xml.build_xml("x", 30.0, 1920, 1080, media, kept, [{"start": 0, "end": 1e4, "angle": "a"}],
                                      {"a": {"name": "a", "parts": cam}}, [("m", mic)], **kw)
    video, audio = xml.split("</video><audio><numOutputChannels>")
    clips = [[tuple(int(x) for x in c) for c in re.findall(r"<start>(\d+)</start><end>(\d+)</end><in>(\d+)</in><out>(\d+)</out>", t)]
             for t in (video, audio)]
    return clips, xml


def test_gap_between_split_files_keeps_the_rest_of_the_track():
    z = {"offset": 0.0, "drift": 0.0}
    (video, audio), xml = _timeline([("/a.mov", z, 10.0), ("/b.mov", {"offset": 10.005, "drift": 0.0}, 290.0)],
                                    [("/m.wav", {"offset": 2.0, "drift": 0.0}, 288.0)], [(0.0, 290.0)])
    assert sum(e - s for s, e, *_ in video) >= 8699 and sum(e - s for s, e, *_ in audio) == 8640
    assert "<value>50.00</value>" in xml  # 4K camera fitted into the 1080p sequence


def test_long_uncut_clip_does_not_drift():
    (_, audio), _ = _timeline([("/a.mov", {"offset": 0.0, "drift": 0.0}, 3600.0)], [("/m.wav", {"offset": 0.0, "drift": 1e-4}, 3600.0)],
                              [(0.0, 3500.0)])
    assert all(abs(o - e * (1 - 1e-4)) <= 1.1 for _, e, _, o in audio), audio


def test_one_camera_stopping_early_does_not_end_the_show(clips, tmp_path):
    short = str(tmp_path / "short.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", clips["b"], "-t", "25", "-c", "copy", short], check=True)
    job, _ = edit(tmp_path, [
        {"id": "h", "name": "H", "mics": [{"path": clips["stereo"], "channel": "left"}], "camera": [clips["a"]]},
        {"id": "g", "name": "G", "mics": [{"path": clips["stereo"], "channel": "right"}], "camera": [short]}])
    an = job.load("analysis.json")
    assert an["show"]["end"] - an["show"]["start"] > 55
    job.p["people"][1]["camera"] = [clips["b"]]  # files changed without re-analyzing: say so, don't drop them
    with pytest.raises(ValueError, match="Re-analyze"):
        job.build()


def test_pause_stops_every_stage(clips, tmp_path):
    import threading
    import time
    p = {"id": "p", "people": [], "cache_dir": str(tmp_path / "c")}
    (tmp_path / "p.json").write_text(json.dumps(p))
    job = Job(str(tmp_path / "p.json"), lambda *a, **k: None)
    (tmp_path / "c" / "PAUSE").write_text("")
    t = threading.Thread(target=job.progress, args=("sync", 0.5))
    t.start()
    time.sleep(0.8)
    assert t.is_alive()
    os.remove(tmp_path / "c" / "PAUSE")
    t.join(3)
    assert not t.is_alive()


def test_unreadable_inputs_are_explained(clips, tmp_path):
    from podcut_engine import media
    info = media.probe(clips["a"])
    with pytest.raises(media.MediaError, match="only one channel"):
        media.extract(clips["a"], str(tmp_path / "x.f32"), info, channel="right")
    with pytest.raises(media.MediaError, match="stopped after"):
        media.extract(clips["a"], str(tmp_path / "x.f32"), dict(info, audio_duration=500.0))
    assert not os.path.exists(tmp_path / "x.f32")


def test_stop_also_stops_ffmpeg(tmp_path):
    import signal
    import time
    pidfile = tmp_path / "pid"
    code = ("import signal, subprocess; from podcut_engine.__main__ import _on_term; signal.signal(signal.SIGTERM, _on_term); "
            f"subprocess.run(['sh', '-c', 'echo $$ > {pidfile}; exec sleep 60'])")
    p = subprocess.Popen([sys.executable, "-c", code], cwd=os.path.join(HERE, ".."), stdout=subprocess.DEVNULL)
    for _ in range(100):
        if pidfile.exists() and pidfile.read_text().strip():
            break
        time.sleep(0.05)
    child = int(pidfile.read_text())
    p.send_signal(signal.SIGTERM)
    assert p.wait(10) == 143
    time.sleep(0.3)
    import psutil
    assert not psutil.pid_exists(child) or psutil.Process(child).status() == psutil.STATUS_ZOMBIE
