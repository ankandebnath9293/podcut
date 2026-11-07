"""Fast unit checks for the director, silence cuts and sync math."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from podcut_engine import cuts, director as D, sync, export_xml

ANG = [{"id": "solo_h", "kind": "solo", "shows": ["h"]}, {"id": "solo_g", "kind": "solo", "shows": ["g"]},
       {"id": "two", "kind": "two_shot", "shows": ["h", "g"]}, {"id": "wide", "kind": "wide", "shows": ["h", "g"]}]


def scripted():
    n = int(120 / 0.01)
    act = np.zeros((2, n), bool)
    on = lambda i, a, b: act.__setitem__((i, slice(int(a / 0.01), int(b / 0.01))), True)
    on(0, 0, 20); on(1, 10, 10.6); on(1, 21, 40); on(0, 49, 110)
    return act


def run_dir(act, bad=None, **st):
    T = np.arange(0, act.shape[1] * 0.01, 0.1)
    held, group, exch, inv = D.speaker_states(act, None, 0.0, T)
    N = len(T)
    bad = bad or [{p: np.zeros(N) for p in a["shows"]} for a in ANG]
    return D.direct([dict(a) for a in ANG], ["h", "g"], held, group, exch, inv, np.ones((4, N), bool), bad,
                    dict({"min_shot": 2.0, "wide_every": 30}, **st))


def angle_at(shots, t):
    return next(s["angle"] for s in shots if s["start"] <= t < s["end"])


def test_backchannel_ignored_and_speaker_followed():
    shots = run_dir(scripted())
    assert angle_at(shots, 10.3) == "solo_h"      # guest's 'hmm' at 10 s doesn't cut away
    assert angle_at(shots, 30) == "solo_g"
    assert angle_at(shots, 60) in ("solo_h", "two", "wide")
    assert all(s["end"] - s["start"] >= 1.95 for s in shots)  # no flash shots


def test_cut_lands_before_speech():
    shots = run_dir(scripted())
    g = next(s for s in shots if s["angle"] == "solo_g")
    assert 20.5 <= g["start"] <= 21.0              # guest starts at 21 s, cut ~0.2 s earlier


def test_bad_moment_avoided():
    act = scripted()
    N = len(np.arange(0, act.shape[1] * 0.01, 0.1))
    bad = [{p: np.zeros(N) for p in a["shows"]} for a in ANG]
    bad[0]["h"][700:760] = 0.9                     # host scratches face 70-76 s on his solo
    shots = run_dir(act, bad)
    for t in (71, 73, 75):
        assert angle_at(shots, t) != "solo_h"


def test_long_solo_gets_reset():
    shots = run_dir(scripted(), wide_every=30)
    long_solos = [s for s in shots if s["kind"] == "solo" and s["end"] - s["start"] > 45]
    assert not long_solos


def test_kept_ranges_snap_to_frames_and_keep_padding():
    n = 3000
    act = np.zeros((1, n), bool)
    act[0, 100:1000] = True
    act[0, 1300:2900] = True                      # 3 s silence at 10-13 s
    energy = np.where(act[0], -20.0, -70.0).astype(np.float32)
    kept = cuts.kept_ranges(act, energy, 0.0, (0.5, 29.5), 30000 / 1001, min_silence=0.8, pad=0.25)
    assert len(kept) == 2
    fps = 30000 / 1001
    for a, b in kept:
        for x in (a - 0.5, b - 0.5):
            assert abs(x * fps - round(x * fps)) < 1e-6
    assert 10.15 <= kept[0][1] <= 10.35 and 12.65 <= kept[1][0] <= 12.85


def test_sync_roundtrip():
    for off, d in ((5.0, 0.0), (-3.2, 2e-5)):
        T = 1234.5
        assert abs(sync.to_master(sync.to_local(T, off, d), off, d) - T) < 1e-3


def test_rate_of():
    assert export_xml.rate_of(59.94)[:2] == (60, True)
    assert export_xml.rate_of(25.0)[:2] == (25, False)
    assert export_xml.rate_of(23.976)[:2] == (24, True)
