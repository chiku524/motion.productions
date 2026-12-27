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
    assert "action_unconfirmed" in result["flags"]


def test_warm_bias_is_also_toned_down():
    x = np.full((5, 32, 32, 3), [130, 95, 28], np.uint8)
    a = grade_scene(x, x, "night")
    b = grade_scene(x, x, "night", balance_night=False)
    assert np.ptp(a[0, 0, 0]) < np.ptp(b[0, 0, 0])
    assert not plan_scene("An amber street at night", None).balance_night
