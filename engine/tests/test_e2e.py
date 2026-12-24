"""End to end: synthetic 3-person podcast in mixed formats -> analyze -> build -> verify the XML frame by frame."""
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET

import numpy as np
import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import synth  # noqa: E402
from podcut_engine import cuts  # noqa: E402

SR = synth.SR
FPS = 30


def run(cmd, project):
    r = subprocess.run([sys.executable, "-m", "podcut_engine", cmd, project], cwd=os.path.join(HERE, ".."),
                       capture_output=True, text=True)
    events = [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]
    err = [e for e in events if e["event"] == "error"]
    assert not err, err[0].get("message") + "\n" + (err[0].get("detail") or "")
    assert r.returncode == 0, r.stderr
    return events


def test_full_pipeline(footage, tmp_path):
    f = footage["files"]
    proj = {"id": "t1", "name": "Test Episode", "mode": "podcast", "quality": "precise", "performance": "balanced",
            "people": [{"id": "host", "name": "Host", "role": "host", "mics": [{"path": f["host_mic"]}], "camera": [f["host_a"], f["host_b"]]},
                       {"id": "guest1", "name": "Guest 1", "role": "guest", "mics": [{"path": f["guest1_mic"]}], "camera": [f["guest1_cam"]]},
                       {"id": "guest2", "name": "Guest 2", "role": "guest", "mics": [{"path": f["guest2_mic"]}], "camera": []}],
            "angles": [{"id": "wide", "name": "Wide", "kind": "wide", "shows": ["host", "guest1", "guest2"], "files": [f["wide"]]}],
            "cache_dir": str(tmp_path / "cache"), "export_dir": str(tmp_path / "export")}
    pj = tmp_path / "p.json"
    pj.write_text(json.dumps(proj))

    ev = run("analyze", str(pj))
    stages = [e["stage"] for e in ev if e["event"] == "stage"]
    assert stages == ["probe", "extract", "sync", "speech", "show"]
    an = json.load(open(tmp_path / "cache" / "analysis.json"))
    truth = footage["truth"]
    ref_path = next(s["path"] for s in an["sources"] if s["id"] == an["reference"])
    for s in an["sources"]:
        tr = truth[s["path"]]
        expect = tr["start"] - truth[ref_path]["start"]
        got = s["sync"]["offset"] + s["sync"]["drift"] * 100  # compare at T=100 s
        want = expect + tr["drift"] * (100 - expect)
        assert abs(got - want) < 0.004, (s["label"], got, want)  # < 4 ms, a quarter of a 60p frame
    show = an["show"]
    true_start = footage["turns"][0][0] - truth[ref_path]["start"]
    assert abs(show["start"] - true_start) < 2.0, (show, true_start)

    ev = run("build", str(pj))
    res = json.load(open(tmp_path / "cache" / "result.json"))
    assert os.path.exists(res["xml"])
    assert res["final_duration"] < res["original_duration"] - 1  # silences were removed
    # every shot is at least min_shot unless forced; shots tile the timeline
    shots = res["shots"]
    assert shots[0]["start"] == 0
    for a, b in zip(shots, shots[1:]):
        assert abs(a["end"] - b["start"]) < 1e-6
    short = [s for s in shots[1:-1] if s["end"] - s["start"] < 1.95]
    assert len(short) <= max(1, len(shots) // 10), short

    # verify XML frame math against ground truth for every enabled video clip and every audio clip
    tree = ET.parse(res["xml"])
    seq = tree.getroot().find("sequence")
    assert seq.find("rate/timebase").text == "30"
    files = {}
    for fe in tree.iter("file"):
        if fe.find("pathurl") is not None:
            files[fe.get("id")] = fe.find("pathurl").text.replace("file://localhost", "")
    km = cuts.out_to_master([tuple(k) for k in res["kept"]])
    from urllib.parse import unquote
    checked = 0
    for track in list(seq.find("media/video").findall("track")) + list(seq.find("media/audio").findall("track")):
        for ci in track.findall("clipitem"):
            start, cin = int(ci.find("start").text), int(ci.find("in").text)
            path = unquote(files[ci.find("file").get("id")])
            out_t = start / FPS
            T, _ = cuts.master_at(np.array([out_t + 1e-6]), km)
            if "PodCut Media" in path:  # Premiere-safe rewrap of an MKV/FLAC: same timeline as the original
                stem = os.path.splitext(os.path.basename(path))[0].rsplit("_", 1)[0]
                path = next(k for k in truth if os.path.splitext(os.path.basename(k))[0] == stem)
            tr = truth[path]
            master_true = T[0] + truth[ref_path]["start"]
            local_true = (master_true - tr["start"]) / (1 + tr["drift"])
            clip_fps = FPS if ci.find("rate/timebase").text == "30" else None
            assert abs(cin / clip_fps - local_true) <= 1.5 / FPS, (path, cin / clip_fps, local_true)
            checked += 1
    assert checked > 20
    # stacked: exactly one enabled video clip at any time
    vt = seq.find("media/video").findall("track")
    assert len(vt) == 3  # host solo, guest1 solo, wide
    frames = int(seq.find("duration").text)
    cover = np.zeros(frames, int)
    for t in vt:
        for ci in t.findall("clipitem"):
            if ci.find("enabled").text == "TRUE":
                cover[int(ci.find("start").text):int(ci.find("end").text)] += 1
    assert cover.max() == 1 and (cover == 1).mean() > 0.97, ((cover == 0).sum(), cover.max())


def test_resume_uses_cache(footage, tmp_path):
    """Second analyze must reuse extracted audio and sync (crash/resume path) and be much faster."""
    import time
    f = footage["files"]
    proj = {"id": "t2", "name": "Resume", "people": [{"id": "h", "name": "H", "mics": [{"path": f["host_mic"]}], "camera": [f["host_a"]]}],
            "angles": [{"id": "w", "name": "Wide", "kind": "wide", "shows": ["h"], "files": [f["wide"]]}],
            "cache_dir": str(tmp_path / "c"), "export_dir": str(tmp_path / "e")}
    pj = tmp_path / "p.json"
    pj.write_text(json.dumps(proj))
    t = time.time()
    run("analyze", str(pj))
    first = time.time() - t
    t = time.time()
    run("analyze", str(pj))
    assert time.time() - t < first * 0.7


def test_bad_file_gives_readable_error(tmp_path):
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(b"not a video at all")
    proj = {"id": "t3", "people": [{"id": "h", "name": "H", "mics": [{"path": str(bad)}], "camera": []}],
            "cache_dir": str(tmp_path / "c")}
    pj = tmp_path / "p.json"
    pj.write_text(json.dumps(proj))
    r = subprocess.run([sys.executable, "-m", "podcut_engine", "analyze", str(pj)], cwd=os.path.join(HERE, ".."),
                       capture_output=True, text=True)
    ev = [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]
    assert r.returncode == 1 and ev[-1]["event"] == "error" and "broken.mp4" in ev[-1]["message"]
