"""Offline checks, no downloads or GPU."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.photoreal_bakeoff import render_auto
from src.photoreal.quality import assess
from src.photoreal.scene_control import plan_scene


@pytest.mark.parametrize(
    "prompt,scale",
    [
        ("A cyclist in an alley", 0.30),
        ("Wide shot of a waterfall in the forest", 0),
        ("Wide forest path", 0.25),
        ("A forest trail in snow", 0),
        ("City street in rain", 0),
        ("Taxi crossing a narrow alley", 0),
        ("Slow pan along a woodland path", 0),
        ("Aerial view of a forest trail", 0),
        ("A woman walking through woods", 0.25),
    ],
)
def test_route(prompt, scale):
    assert plan_scene(prompt, None).depth_scale == scale


def test_action_count_and_exclusions():
    p = plan_scene("Two hikers walking away from the camera, no cars", None)
    assert (p.subject, p.count) == ("person", 2)
    assert "rear view" in p.prompt and "cars" not in p.prompt
    assert "lateral movement" in plan_scene("Pedestrians crossing a road", None).prompt
    assert "handlebar" in plan_scene("Close-up of a bicycle bell", None).prompt


def clip():
    return np.random.default_rng(1).integers(60, 200, (9, 128, 192, 3), dtype=np.uint8)


def test_detector_and_exposure():
    x = clip()
    p = plan_scene("Two hikers", None)
    unchecked = assess(x, p)
    assert unchecked["flags"] == ["count_unchecked"] and unchecked["penalty"] == 0
    assert "subject_unconfirmed" in assess(x, p, lambda *a: [0, 1, 1])["flags"]
    assert not assess(x, p, lambda *a: [0, 2, 2])["flags"]
    x //= 20
    assert "underexposed" in assess(x, p)["flags"]
    assert "underexposed" not in assess(x, plan_scene("Low-key room", None))["flags"]
    assert "overexposed" in assess(255 - x // 2, p)["flags"]


def test_artifacts():
    x = clip()
    p = plan_scene("Waterfall", None)
    x[:, ::8] = 255
    assert "banding" in assess(x, p)["flags"]
    assert "repetition" in assess(x.transpose(0, 2, 1, 3), p)["flags"]
    x[:] = 0
    assert {"frozen", "blank_frames"} <= set(assess(x, p)["flags"])
    x[3] = 255
    assert "brightness_jump" in assess(x, p)["flags"]


@pytest.mark.parametrize(
    "retry,selected",
    [
        ("good", 43),
        ("tie", 42),
        ("error", 42),
        ("off", 42),
        ("preview", 43),
        ("preserve", 42),
        ("recover", 43),
    ],
)
def test_attempt_selection(tmp_path, monkeypatch, retry, selected):
    monkeypatch.setattr("scripts.photoreal_bakeoff.write_video", lambda *a: None)
    if retry in ("preserve", "recover"):
        reports = [
            dict(
                flags=["environment_unconfirmed"], penalty=18, tracking=dict(action_verified=True)
            ),
            dict(flags=["action_unconfirmed"], penalty=14, tracking=dict(action_verified=False)),
        ]
        if retry == "recover":
            reports.reverse()
        monkeypatch.setattr("src.photoreal.quality.assess", lambda *args: reports.pop(0))
    calls = []

    class Runner:
        cand = SimpleNamespace(mode="depth")

        def render(self, prompt, control, **kwargs):
            calls.append((kwargs["seed"], self.cand.mode, kwargs["steps"]))
            if retry == "error" and len(calls) > 1:
                raise RuntimeError("test")
            good = retry in ("good", "preview") and kwargs["seed"] == 43
            return clip() if good else clip() * 0, dict(render_seconds=2, peak_vram_gb=3)

    args = SimpleNamespace(
        steps=30,
        width=192,
        height=128,
        seed=42,
        fps=16,
        fidelity=0,
        match=0,
        subject_check="off",
        scene_check="off",
        preview_seeds=2 if retry == "preview" else 1,
        retries=int(retry != "off"),
    )
    x = clip()
    runner = Runner()
    _, _, stats = render_auto(
        runner,
        SimpleNamespace(mode="t2v"),
        plan_scene(
            "A taxi crosses a street" if retry in ("preserve", "recover") else "An alley", None
        ),
        dict(depth_scale=0.3, frames=9),
        x,
        x,
        tmp_path,
        args,
        None,
    )
    data = json.loads((tmp_path / "plan.json").read_text())
    assert data["seed"] == selected == stats["selected_seed"]
    assert data["mode"] == runner.cand.mode
    assert len(calls) == (3 if retry == "preview" else 1 if retry == "off" else 2)
    if retry == "preview":
        assert calls == [(42, "depth", 12), (43, "depth", 12), (43, "depth", 30)]
    else:
        assert calls[-1][1] == ("depth" if retry == "off" else "t2v")
    assert stats["quality_status"] == (
        "passed" if selected == 43 and retry != "recover" else "review"
    )


@pytest.mark.parametrize(
    "prompt,category,n,exact",
    [
        ("Two parked cars outside a diner at night", "car", 2, True),
        ("2 friends in a park", "person", 2, True),
        ("Three people standing together", "person", 3, True),
        ("A man walks past four white taxis", "car", 4, True),
        ("One cyclist, no cars", "person", 1, True),
        ("A forest, no people", "", 1, False),
        ("At least two adult hikers", "person", 2, False),
        ("A cyclist rides for two hours", "person", 1, False),
    ],
)
def test_subject_binding(prompt, category, n, exact):
    p = plan_scene(prompt, None)
    assert (p.subject, p.count, p.exact_count) == (category, n, exact)


def test_exact_counts_require_persistence():
    from src.photoreal.quality import count_evidence

    assert not count_evidence([0] * 8 + [2], 2, True)["verified"]
    assert not count_evidence([2] * 7 + [3] * 2, 2, True)["verified"]
    assert count_evidence([2] * 6 + [1, 0, 3], 2, True)["verified"]
    assert count_evidence([2] * 6 + [3] * 3, 2, False)["verified"]
    assert not count_evidence([0] * 8 + [1], 1, False)["verified"]


def test_merge_crop_detections_once_per_frame():
    from src.photoreal.quality import count_views

    # Two people seen in separate views, first also present in full frame.
    predictions = iter(
        [
            [[(0.95, 10, 8, 45, 110)], []],
            [[(0.85, 12, 9, 44, 108)], []],
            [[(0.91, 0, 10, 12, 100)], []],
            [[(0.9, 75, 8, 120, 110)], []],
        ]
    )
    assert count_views(clip()[:2], lambda images: next(predictions)) == [2, 0]


def test_count_retry_uses_exact_noun():
    from src.photoreal.quality import retry_prompt

    p = plan_scene("Three friends at night", None)
    prompt, _ = retry_prompt(p, ["subject_unconfirmed"])
    assert "exactly 3 people" in prompt and "two clearly" not in prompt
    assert "at night" in prompt


def test_night_preserves_black_and_highlights():
    from src.photoreal.scene_control import grade_scene

    ramp = np.broadcast_to(
        np.arange(256, dtype=np.uint8)[None, None, :, None], (3, 40, 256, 3)
    ).copy()
    ramp[:, :36] = 8
    result = grade_scene(ramp, ramp, "night")
    curve = result[0, -1, :, 0].astype(int)
    assert curve[0] == 0 and curve[-1] >= 254 and curve[20] > 35
    assert np.diff(curve).min() >= 0
    np.testing.assert_array_equal(result[0], result[-1])
    assert plan_scene("Silhouette at night", None).exposure == "low-key"
    assert not np.any(grade_scene(ramp * 0, ramp, "night"))


def test_night_plan_preserves_intentional_darkness():
    ambient = plan_scene("A man walking through a forest at night with a lantern", None)
    assert "Moonlit" in ambient.prompt and "lantern" in ambient.prompt
    for prompt in [
        "Low-key forest at night",
        "Silhouette of a woman in the woods at night",
        "A forest at night, no moonlight",
    ]:
        assert "Moonlit" not in plan_scene(prompt, None).prompt


def test_staging_and_count_record():
    plan = plan_scene("Three people side by side in a park", None)
    assert "one in the center" in plan.prompt

    def detect(x, subject, count):
        assert len(x) == 9 and subject == "person" and count == 3
        return [5] * 9

    q = assess(clip(), plan, detect)
    assert q["count_evidence"] == dict(matched=0, samples=9, excess=9, verified=False)
    assert "subject_unconfirmed" in q["flags"]


def test_night_quality_gate_does_not_flag_a_deliberate_silhouette():
    x = clip()
    x[:, :96] //= 20
    assert "underexposed" in assess(x, plan_scene("Forest at night", None))["flags"]
    assert "underexposed" not in assess(x, plan_scene("Low-key forest at night", None))["flags"]
