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
    assert not assess(x, p)["flags"]
    assert "subject_unconfirmed" in assess(x, p, lambda *a: [0, 1, 1])["flags"]
    assert not assess(x, p, lambda *a: [0, 2, 1])["flags"]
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
    "retry,selected", [("good", 43), ("tie", 42), ("error", 42), ("off", 42), ("preview", 43)]
)
def test_attempt_selection(tmp_path, monkeypatch, retry, selected):
    monkeypatch.setattr("scripts.photoreal_bakeoff.write_video", lambda *a: None)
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
        preview_seeds=2 if retry == "preview" else 1,
        retries=int(retry != "off"),
    )
    x = clip()
    runner = Runner()
    _, _, stats = render_auto(
        runner,
        SimpleNamespace(mode="t2v"),
        plan_scene("An alley", None),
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
    assert stats["quality_status"] == ("passed" if selected == 43 else "review")


def test_square_crops_never_add_overlapping_detections():
    from src.photoreal.quality import check_crops

    widths = []

    def detect(batch):
        widths.append(batch.shape[2])
        return [int(batch.shape[2] == 128)] * len(batch)

    assert check_crops(clip(), 2, detect) == [1] * 9
    assert widths == [192, 128, 128, 128]
    widths.clear()
    assert check_crops(clip(), 1, detect) == [1] * 9
    assert widths == [192, 128]
