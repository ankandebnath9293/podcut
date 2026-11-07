"""Bad-moment scoring logic (runs everywhere) and Apple Vision availability (macOS only)."""
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from podcut_engine import vision  # noqa: E402


def sample(faces, hands=(), motion=0.0):
    return {"faces": faces, "hands": list(hands), "motion_map": np.full((9, 16), motion, np.float32)}


def face(x=0.4, y=0.2, w=0.2, h=0.3, yaw=0.0, pitch=0.0, q=0.6):
    return [x, y, w, h, yaw, pitch, q]


def test_hand_on_face_is_bad():
    s = [sample([face()]) for _ in range(20)]
    s[10] = sample([face()], hands=[(0.5, 0.35)])  # hand inside the face box
    bad, why, _ = vision.person_badness(s, ["h"], solo=True)
    assert bad["h"][10] >= 0.85 and why["h"][10] == "hand on face"
    assert bad["h"][2] == 0.0


def test_out_of_frame_and_looking_away():
    s = [sample([face()]) for _ in range(20)]
    s[5] = sample([])                       # left the frame / turned around
    s[15] = sample([face(yaw=1.1)])         # looking away
    bad, why, _ = vision.person_badness(s, ["h"], solo=True)
    assert bad["h"][5] == 1.0
    assert 0.4 <= bad["h"][15] < 0.9


def test_big_movement_flagged():
    s = [sample([face()], motion=1.0) for _ in range(40)]
    s[20] = sample([face()], motion=40.0)    # fixing the mic / moving a mug
    bad, why, _ = vision.person_badness(s, ["h"], solo=True)
    assert bad["h"][20] >= 0.5 and "movement" in why["h"][20]


def test_two_shot_maps_faces_left_to_right():
    left, right = face(x=0.15), face(x=0.65)
    s = [sample([left, right]) for _ in range(20)]
    s[8] = sample([left, right], hands=[(0.75, 0.35)])  # right person touches face
    bad, _, _ = vision.person_badness(s, ["a", "b"], solo=False)
    assert bad["b"][8] >= 0.85 and bad["a"][8] < 0.2


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision is macOS only")
def test_apple_vision_runs():
    assert vision.HAVE_VISION
    fa = vision.FrameAnalyzer()
    rng = np.random.default_rng(0)
    for _ in range(3):
        r = fa.analyze((rng.random((360, 640, 3)) * 255).astype(np.uint8))
        assert set(r) == {"faces", "hands", "motion_map"}
