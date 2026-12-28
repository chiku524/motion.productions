"""Offline tests for native-width video framing and shot checks."""

import numpy as np
import pytest

from src.photoreal.motion import (
    exposure_residual,
    frame_video,
    path_evidence,
    source_width,
    steady_exposure,
)
from src.photoreal.quality import Detections
from src.photoreal.scene_control import plan_scene
from src.photoreal.verification import camera_request


@pytest.mark.parametrize(
    "text,mode",
    [
        ("Camera pans slowly past two parked cars", "pan_right"),
        ("Pan right to left past a parked car", "pan_left"),
        ("Panning to the left past a woman standing", "pan_left"),
        ("A taxi crosses a city street", "cross"),
        ("A woman walks right to left, tracking shot", "follow"),
        ("Two hikers walking in a forest", ""),
        ("A woman walks toward the camera, close-up", ""),
        ("Aerial view of a taxi crossing a street", ""),
        ("A dog runs in the park", ""),
    ],
)
def test_motion_routes(text, mode):
    p = plan_scene(text, None)
    assert p.motion == mode
    if mode and mode != "cross":
        assert p.depth_scale == 0
    assert not plan_scene(text, None, motion_control=False).motion


def ramp(n=81):
    video = np.zeros((n, 12, 128, 3), np.uint8)
    video[:, :, :, 0] = np.arange(128)
    video[:, :, :, 1] = np.arange(n)[:, None, None]
    return video


def test_pan_uses_real_pixels_and_preserves_time():
    video = ramp()
    p = plan_scene("Pan left past a parked car", None)
    assert source_width(832, p.motion) == 896
    assert source_width(832, "cross") == 832
    x, info = frame_video(video, 96, p, None)
    assert x.shape == (81, 12, 96, 3)
    assert np.array_equal(x[0], video[0, :, 32:])
    assert np.array_equal(x[-1], video[-1, :, :96])
    assert np.array_equal(x[:, 0, 0, 1], np.arange(81))
    delta = np.diff(info["left_pixels"])
    assert delta.max() <= 0 and delta[0] > delta[40] and delta[-1] > delta[40]
    assert camera_request(p, dict(horizontal_travel=0.1)) == ("pan", False)
    assert camera_request(p, dict(horizontal_travel=-0.1)) == ("pan", True)
    frozen, info = frame_video(np.repeat(video[:1], 81, axis=0), 96, p, None)
    assert info["frozen_source"] and not np.any(np.diff(frozen, axis=0))


def test_follow_smooths_tracking_and_does_not_switch_subject():
    def detect(frames, *args):
        return Detections(
            frames,
            [[(x, 2, x + 10, 10), (100, 3, 102, 5)] if x != 54 else [] for x in range(38, 103, 8)],
        )

    p = plan_scene("A woman walks left to right, tracking shot", None)
    video = ramp()
    x, info = frame_video(video, 96, p, detect)
    offsets = np.asarray(info["left_pixels"])
    assert info["tracked"] and offsets[0] < 5 and offsets[-1] > 29
    assert np.min(np.diff(offsets)) >= 0 and np.max(np.diff(offsets)) < 1
    assert np.array_equal(x[:, 0, 0, 1], np.arange(81))
    x, info = frame_video(video, 96, p, None)
    assert not info["tracked"] and np.array_equal(x, video[:, :, 16:112])


def test_screen_path_independent_of_background_motion():
    p = plan_scene("A taxi crosses left to right", None)

    def evidence(xs):
        track = [(i, x, 0.5, 0.1, 0.2) for i, x in enumerate(xs)]
        return path_evidence(dict(tracks=[track], trajectories=[dict(matches=True, dx=0.6)]), p)

    assert not evidence([0.5] * 9)["framed"]
    assert evidence(np.linspace(0.2, 0.8, 9))["framed"]
    assert not evidence(np.linspace(0.8, 0.2, 9))["framed"]
    assert evidence([0.2, 0.25, 0.3, 0.65, 0.7])["max_velocity_change"] > 0.19


def test_luma_correction_is_bounded_and_preserves_flash_and_cuts():
    p = plan_scene("A taxi crosses the road", None)
    v = np.full((21, 40, 50, 3), 100, np.uint8)
    v[::2] += 4
    v[:, 1] = 255
    v[:, 2] = 0
    result = steady_exposure(v, p.structure_prompt)
    assert np.abs(exposure_residual(result)).mean() < np.abs(exposure_residual(v)).mean()
    assert np.max(np.abs(v.astype(int) - result)) <= 3
    assert np.array_equal(result[:, 1:3], v[:, 1:3])
    assert np.array_equal(steady_exposure(v, "taxi crosses in flashing lights"), v)
    v[10:] += 50
    assert np.array_equal(steady_exposure(v, p.structure_prompt), v)


def test_parked_appearance_rejects_turn_and_tolerates_uniform_light():
    from src.photoreal.motion import parked_similarity

    x = np.random.default_rng(3).integers(0, 180, (80, 100, 3), dtype=np.uint8)
    video = np.repeat(x[None], 9, axis=0)
    track = [(i, 0.5, 0.5, 0.6, 0.7) for i in range(9)]
    video[5:] += 25
    assert parked_similarity(video, track) > 0.99
    video[5:] = video[5:, :, ::-1].copy()
    assert parked_similarity(video, track) < 0.45
    assert parked_similarity(video * 0, track) is None


def test_vehicle_path_and_scope():
    from src.photoreal.vehicle_path import vehicle_path

    prompt = "A yellow taxi crosses a city street right to left"
    p = plan_scene(prompt, None)
    assert p.depth_scale == 0.45 and p.direction == "left"
    assert plan_scene(prompt, None, vehicle_control=False).mode == "t2v"
    assert plan_scene(prompt, None, motion_control=False).mode == "t2v"
    for text in [
        "Two taxis crossing a street",
        "A taxi crosses a street, tracking shot",
        "A woman crosses the street",
    ]:
        assert plan_scene(text, None, vehicle_control=True).depth_scale == 0
    x = vehicle_path(320, 192, 9, p.direction)
    assert x.shape == (9, 192, 320, 3) and x.dtype == np.uint8
    assert np.array_equal(x[0, :70], x[-1, :70])
    assert x[0, 117, 250, 0] > x[-1, 117, 250, 0]
    right = vehicle_path(320, 192, 9, "right")
    assert right[0, 117, 70, 0] > right[-1, 117, 70, 0]
    assert np.array_equal(x[..., 0], x[..., 2])


def test_side_profile_blocks_false_lateral_walk(monkeypatch):
    from src.photoreal.quality import assess

    p = plan_scene("A woman walks left to right, tracking shot", None)
    track = [(i, 0.5, 0.5, 0.2, 0.4) for i in range(9)]

    def tracking(*args):
        return dict(
            action_verified=True,
            verified=True,
            tracks=[track],
            trajectories=[dict(matches=True, dx=0.4)],
            camera=dict(consistent=True),
        )

    monkeypatch.setattr("src.photoreal.quality.track_evidence", tracking)

    def detector(samples, *args):
        return Detections(samples, [[(20, 5, 40, 35)]] * 9)

    def check(crops, setting):
        assert setting == "side_profile" and len(crops) == 9 and crops[0].width == crops[0].height
        return dict(verified=False)

    frames = np.random.default_rng(42).integers(20, 180, (9, 64, 96, 3), np.uint8)
    q = assess(frames, p, detector, check)
    assert q["tracking"]["action_verified"] is False
    assert "side_view_unconfirmed" in q["flags"] and q["penalty"] > 0
    assert "side_view_unchecked" in assess(frames, p, detector)["flags"]


def test_crossing_rejects_background_overtaking_subject():
    plan = plan_scene("A taxi crosses the street", None)
    track = [(i, 0.8 - 0.075 * i, 0.5, 0.1, 0.1) for i in range(9)]
    t = dict(tracks=[track], trajectories=[dict(matches=True, dx=0.3)])
    assert path_evidence(t, plan)["framed"] is False


def test_auto_renders_extra_pixels_but_exports_requested_width(tmp_path):
    import json
    from types import SimpleNamespace
    from scripts.photoreal_bakeoff import render_auto

    class Runner:
        cand = SimpleNamespace(mode="t2v")

        def render(self, prompt, control, **kwargs):
            assert kwargs["width"] == 128
            return ramp(9), dict(render_seconds=1, peak_vram_gb=0)

    p = plan_scene("Camera pans right past a parked car", None)
    args = SimpleNamespace(
        width=112,
        height=12,
        fps=16,
        seed=1,
        steps=3,
        subject_check="off",
        scene_check="off",
        match=None,
        fidelity=0,
        retries=0,
        preview_seeds=1,
    )
    guide = ramp(9)[:, :, :112]
    runner = Runner()
    raw, graded, _ = render_auto(
        runner, runner.cand, p, dict(depth_scale=0, frames=9), guide, guide, tmp_path, args, None
    )
    record = json.loads((tmp_path / "plan.json").read_text())
    assert record["framing"]["left_pixels"][-1] == 16
    assert record["framing"]["source_width"] == 128
    assert raw.shape == graded.shape == (9, 12, 112, 3)
