"""Synthetic motion and color checks. No network, weights, or GPU required."""

from dataclasses import replace

import numpy as np
import pytest

from src.photoreal.quality import Detections, assess, retry_prompt
from src.photoreal.scene_control import grade_scene, plan_scene
from src.photoreal.verification import associate, track_evidence


def box(x, h=0.3):
    return (x - 0.04, 0.6 - h, x + 0.04, 0.6)


def test_tracks_gap_and_intersection():
    a = associate([[box(0.1 + i * 0.08), box(0.9 - i * 0.08)] if i != 2 else [] for i in range(9)])
    assert len(a) == 2 and all(len(t) == 8 for t in a)
    assert a[0][-1][1] > a[1][-1][1]
    assert len(associate([[box(0.2)], [], [], [box(0.2)]])) == 2


@pytest.mark.parametrize(
    "prompt,setting,action",
    [
        ("Two cars parked outside a diner at night", "diner", "parked"),
        ("A taxi crosses a city street", "street", "cross"),
        ("A hiker walking away in the forest", "forest", "walk_away"),
        ("Two hikers walking in the woods", "forest", "walk"),
        ("A woman standing in a park", "park", "stand"),
        ("A quiet harbour at night", "harbor", ""),
        ("A candle, no forest", "", ""),
    ],
)
def test_request(prompt, setting, action):
    p = plan_scene(prompt, None)
    assert (p.environment, p.action) == (setting, action)


def test_action_direction_and_camera():
    still = [[box(0.3)] for i in range(9)]
    across = [[box(0.2 + i * 0.07)] for i in range(9)]
    away = [[box(0.3, 0.35 - i * 0.02)] for i in range(9)]
    for text, yes, no in [
        ("A taxi crosses a street", across, still),
        ("One parked car", still, across),
        ("Man walks away", away, away[::-1]),
        ("A woman walking", across, still),
        ("A person standing", still, across),
    ]:
        p = plan_scene(text, None)
        assert track_evidence(yes, p)["action_verified"]
        assert not track_evidence(no, p)["action_verified"]
        assert track_evidence(yes, replace(p, camera="pan"))["action_verified"] is None


def test_jump_cannot_pass_track_and_setting():
    p = plan_scene("One parked car outside a diner", None)
    x = np.random.default_rng(3).integers(30, 150, (9, 80, 100, 3), dtype=np.uint8)

    def detect(frames, *args):
        return Detections(
            frames, [[(i * 25, 8, i * 25 + 15, 64)] for i in [0, 1, 2, 3, 0, 1, 2, 3, 0]]
        )

    q = assess(x, p, detect, lambda frames, setting: dict(verified=False))
    assert q["count_evidence"]["verified"]
    assert {"track_interrupted", "environment_unconfirmed"} <= set(q["flags"])
    assert "roadside diner" in retry_prompt(p, q["flags"])[0]


def test_no_checker_reports_missing_evidence():
    x = np.random.default_rng(1).integers(50, 180, (9, 20, 20, 3), dtype=np.uint8)
    q = assess(x, plan_scene("Two parked cars outside a diner", None))
    assert {"environment_unchecked", "action_unchecked", "count_unchecked"} <= set(q["flags"])
    assert q["penalty"] == 0


def test_night_cast_preserves_warm_highlights_and_neutral_grays():
    x = np.full((3, 32, 32, 3), [45, 43, 128], np.uint8)
    x[:, :4] = [232, 164, 78]
    x[:, 4:8] = [90, 90, 90]
    a = grade_scene(x, x, "night")
    b = grade_scene(x, x, "night", balance_night=False)
    assert np.ptp(a[0, -1, 0]) < np.ptp(b[0, -1, 0])
    np.testing.assert_array_equal(a[:, :8], b[:, :8])
    np.testing.assert_array_equal(a[0], a[2])
    np.testing.assert_array_equal(grade_scene(x, x, "night", strength=0), x)
    assert not plan_scene("An indigo blue forest at night", None).balance_night


def test_crossing_rejects_other_car_motion():
    p = plan_scene("A yellow taxi crosses a busy city street", None)
    x = np.random.default_rng(99).integers(10, 60, (9, 80, 100, 3), dtype=np.uint8)
    x[:, 10:30, 10:35] = [210, 190, 30]

    def detect(frames, *args):
        boxes = [[(10, 10, 35, 30), (i * 8, 50, i * 8 + 20, 70)] for i in range(9)]
        return Detections(frames, boxes)

    result = assess(x, p, detect, lambda *_: dict(verified=True))
    assert result["detections"] == [1] * 9
    assert result["tracking"]["verified"]
    assert result["tracking"]["action_verified"] is not True
    assert {"action_unconfirmed", "action_unchecked"} & set(result["flags"])


def test_warm_bias_is_also_toned_down():
    x = np.full((5, 32, 32, 3), [130, 95, 28], np.uint8)
    a = grade_scene(x, x, "night")
    b = grade_scene(x, x, "night", balance_night=False)
    assert np.ptp(a[0, 0, 0]) < np.ptp(b[0, 0, 0])
    assert not plan_scene("An amber street at night", None).balance_night


def test_travel_direction_and_outliers():
    plan = plan_scene("A taxi crosses a street from right to left", None)
    assert plan.direction == "left"
    assert "toward the left" in retry_prompt(plan, ["environment_unconfirmed"])[0]
    assert not plan_scene("Camera pans left to right, a taxi crosses", None).direction
    assert not plan_scene("A taxi crosses, no left to right movement", None).direction
    across = [[box(0.2 + i * 0.07)] for i in range(9)]
    assert not track_evidence(across, plan)["action_verified"]
    assert track_evidence(across[::-1], plan)["action_verified"]
    away = [[box(0.3)] for _ in range(8)] + [[box(0.3, 0.18)]]
    assert not track_evidence(away, plan_scene("Man walks away", None))["action_verified"]
    wobble = [[box(0.4 + (i % 2) * 0.07)] for i in range(9)]
    assert not track_evidence(wobble, plan_scene("A woman walks", None))["action_verified"]


def test_pan_separates_subject_and_background():
    pytest.importorskip("cv2")
    background = np.random.default_rng(2).integers(0, 255, (180, 420, 3), dtype=np.uint8)
    samples = np.stack([background[:, i : i + 320] for i in range(0, 81, 10)])
    fixed = [[box(0.65 - i * 10 / 320)] for i in range(9)]
    centered = [[box(0.5)] for i in range(9)]
    cross = plan_scene("A taxi crosses a street left to right, tracking shot", None)
    park = plan_scene("One parked car, camera pans left to right", None)
    assert park.camera == "pan"
    for boxes, plan, expected in [
        (fixed, park, True),
        (fixed, cross, False),
        (centered, cross, True),
        (centered, park, False),
    ]:
        t = track_evidence(boxes, plan, samples)
        assert t["camera"]["status"] == "compensated"
        assert t["action_verified"] is expected
        assert t["trajectories"][0]["dx"] == pytest.approx(0 if boxes is fixed else 0.25, abs=0.01)


def test_zoom_and_lost_background():
    cv = pytest.importorskip("cv2")
    image = np.random.default_rng(1).integers(0, 255, (200, 320, 3), dtype=np.uint8)
    scales = np.linspace(1, 0.75, 9)
    frames = np.stack(
        [cv.warpAffine(image, cv.getRotationMatrix2D((160, 120), 0, s), (320, 200)) for s in scales]
    )
    boxes = [[box(0.5, 0.3 * s)] for s in scales]
    p = plan_scene("A man walks away, zoom out", None)
    t = track_evidence(boxes, p, frames)
    assert t["action_verified"] is False
    assert t["trajectories"][0]["height_ratio"] == pytest.approx(1, abs=0.03)
    frames[4] = 0
    t = track_evidence(boxes, p, frames)
    assert t["action_verified"] is None and t["camera"]["status"] == "uncertain"


def test_retry_protects_action_unless_unplayable():
    from src.photoreal.quality import selection_key

    def key(action, penalty, *flags):
        return selection_key(
            dict(flags=flags, tracking=dict(action_verified=action), penalty=penalty)
        )

    assert key(True, 18, "environment_unconfirmed") < key(False, 14, "action_unconfirmed")
    assert key(True, 18, "environment_unconfirmed") < key(None, 0, "action_unchecked")
    assert key(True, 0) < key(True, 18, "environment_unconfirmed")
    assert key(False, 14, "action_unconfirmed") < key(True, 70, "blank_frames")


def test_fast_follow_shot_retains_one_track():
    pytest.importorskip("cv2")
    # Large offsets between detector samples, small offsets on adjacent frames.
    background = np.random.default_rng(6).integers(0, 255, (180, 1280, 3), dtype=np.uint8)
    video = np.stack([background[:, i : i + 320] for i in range(0, 801, 10)])
    centered = [[box(0.5)] for _ in range(9)]
    plan = plan_scene("A taxi crosses a street left to right, tracking shot", None)
    t = track_evidence(centered, plan, video[::10], video=video)
    assert t["camera"]["bridged"]
    assert t["action_verified"] and t["persistent"] == 1
    assert t["trajectories"][0]["dx"] == pytest.approx(2.5, abs=0.05)
    assert all(pt[1] == 0.5 for pt in t["tracks"][0])


def test_missing_opencv_keeps_tracks_for_review(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "cv2", None)
    p = plan_scene("A car parked, panning", None)
    boxes = [[box(0.3)] for _ in range(9)]
    t = track_evidence(boxes, p, np.zeros((9, 32, 32, 3), np.uint8))
    assert t["camera"]["status"] == "unavailable"
    assert t["verified"] and t["action_verified"] is None


def test_action_does_not_certify_requested_pan():
    pytest.importorskip("cv2")
    background = np.random.default_rng(3).integers(50, 200, (180, 320, 3), dtype=np.uint8)
    frames = np.repeat(background[None], 9, axis=0)
    frames[:, 0, 0] = np.arange(9)[:, None]
    plan = plan_scene("Camera pans past a parked car", None)

    def detect(frames, *args):
        return Detections(frames, [[(80, 70, 140, 130)]] * 9)

    q = assess(frames, plan, detect)
    assert q["tracking"]["action_verified"]
    assert q["tracking"]["camera"]["consistent"] is False
    assert q["flags"] == ["camera_motion_unconfirmed"]
    assert q["penalty"] == 0
