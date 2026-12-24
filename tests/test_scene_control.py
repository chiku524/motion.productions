"""CPU-only coverage for the automatic Wan base candidate."""
import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from scripts import photoreal_bakeoff as bake
from src.photoreal import model_render
from src.photoreal.scene_control import grade_scene, plan_scene


def spec(**kwargs):
    return SimpleNamespace(**({"shot_type": "medium", "lighting_preset": "golden_hour",
                               "camera_motion": "static"} | kwargs))


@pytest.mark.parametrize("prompt,exposure,expected", [
    ("A lighthouse in a storm, wide shot", "overcast", "clouds"),
    ("Underwater reef with tropical fish", "underwater", "swimming"),
    ("City street at night in the rain", "night", "wet pavement"),
    ("A person in silhouette", "low-key", "natural textures"),
])
def test_prompt_overrides_lighting_defaults(prompt, exposure, expected):
    plan = plan_scene(prompt, spec())
    assert plan.exposure == exposure and plan.prompt.startswith(prompt)
    assert "golden hour" not in plan.prompt and expected in plan.prompt


@pytest.mark.parametrize("prompt,depth", [
    ("Neon city street at night", 0),
    ("A woman walks in a forest", .25),
    ("Wide shot of a forest", 0),
    ("A fox trotting in a pine forest", 0),
    ("Close-up of a cafe on a street", 0),
    ("Aerial view of city streets", 0),
    ("Tracking shot of a runner on a road", 0),
    ("A market without streets", 0),
    ("A lighthouse on a cliff", 0),
])
def test_selective_background_depth(prompt, depth):
    plan = plan_scene(prompt, spec())
    assert plan.depth_scale == depth
    assert (plan.mode == "depth") == bool(depth)


def test_motion_and_framing():
    for p in ("Aerial view of a valley", "Tracking shot of a fox", "City street, slow pan"):
        assert "locked-off" not in plan_scene(p, spec()).prompt
    close = plan_scene("Close-up of coffee being poured into a cup", spec())
    assert "medium shot" not in close.prompt and "rim" in close.prompt
    assert "moving legs visible" in plan_scene("A fox running", spec()).prompt
    assert "foot contact" in plan_scene("A woman walking", spec()).prompt
    assert "street-level" not in plan_scene("Close-up portrait on a street", spec()).prompt


def test_tone_is_clip_stable_and_preserves_endpoints():
    frame = np.full((24, 32, 3), 25, np.uint8)
    frame[0, :2] = [[0, 0, 0], [255, 255, 255]]
    clip = np.stack([frame, frame + np.uint8(1), frame])
    ref = np.full_like(clip, [255, 180, 50])
    result = grade_scene(clip, ref, "night")
    assert result.shape == clip.shape and result.dtype == np.uint8
    assert np.array_equal(result[0], result[-1])
    np.testing.assert_allclose(result[0, 0, :2], frame[0, :2], atol=1)
    assert result[0, 1].mean() > 25
    assert np.ptp(result[0, 1, 0].astype(int)) < 15
    assert np.array_equal(grade_scene(clip, ref, "night", strength=0), clip)
    assert np.array_equal(grade_scene(clip, ref, "night", fidelity=1),
                          model_render.color_match(clip, ref, fidelity=1))
    assert grade_scene(clip, ref, "night", fidelity=.5).dtype == np.uint8


def test_neutral_shadows_and_highlights():
    for gray, exposure, direction in [(210, "natural", -1), (22, "night", 1), (22, "low-key", 0)]:
        x = np.full((2, 16, 16, 3), gray, np.uint8)
        assert np.sign(grade_scene(x, x, exposure).mean() - gray) == direction


def test_auto_resets_depth_for_following_clip(monkeypatch, tmp_path):
    prompts = tmp_path / "prompts.txt"
    prompts.write_text("Neon alley at night\nClose-up of a cup\n", encoding="utf-8")
    calls = []

    class Runner:
        def __init__(self, cand, **kw):
            assert kw["lora_path"] is None
            self.cand = cand

        def render(self, prompt, control, **kw):
            calls.append((self.cand.mode, self.cand.kwargs.get("conditioning_scale")))
            return np.random.default_rng(3).integers(0,200,control.shape,dtype=np.uint8), {"render_seconds": 1, "peak_vram_gb": 1}

        def close(self):
            pass

    monkeypatch.setattr(model_render, "ModelRunner", Runner)
    monkeypatch.setattr(bake, "read_video", lambda path: np.full((5, 32, 48, 3), 80, np.uint8))
    monkeypatch.setattr(bake, "write_video", lambda *args: None)
    monkeypatch.setattr(bake, "render_guide", lambda *a, **kw: spec(setting=None, palette_colors=[]))
    monkeypatch.setattr(sys, "argv", ["bake", "--prompts", str(prompts), "--out", str(tmp_path),
                                     "--frames", "5", "--width", "48", "--height", "32"])
    assert bake.main() == 0
    assert calls == [("depth", .30), ("t2v", None)]
    assert len(json.loads((tmp_path / "results.json").read_text())) == 2
    assert len(list(tmp_path.glob("*/plan.json"))) == 2


def test_exclusions_do_not_trigger_scene_cues():
    plan = plan_scene("Lighthouse in a storm, no rain, avoid birds", spec())
    assert plan.exclusions == "rain, birds"
    assert "rain" not in plan.prompt and "birds" not in plan.prompt
    country = plan_scene("Country road at night, no buildings", spec())
    assert country.mode == "t2v" and "storefront" not in country.prompt
    assert "full body" not in plan_scene("Running water in a kitchen", spec()).prompt


def test_broad_highlights_roll_off_monotonically():
    ramp = np.arange(256, dtype=np.uint8)
    x = np.broadcast_to(ramp[None, None, :, None], (3, 16, 256, 3)).copy()
    x[:, :8] = 255
    result = grade_scene(x, x, "natural")
    curve = result[0, -1, :, 0].astype(int)
    assert 225 < curve[-1] < 250
    assert curve[0] == 0 and np.diff(curve).min() >= 0
    np.testing.assert_array_equal(result[0], result[-1])


def test_adaptive_grade_keeps_color_order_and_interpolates():
    x = np.full((2, 32, 32, 3), [220, 70, 25], np.uint8)
    y = np.full_like(x, [90, 170, 205])
    v = grade_scene(x, y, "natural")
    assert v[0, 0, 0, 0] > v[0, 0, 0, 1] > v[0, 0, 0, 2]
    full = grade_scene(x, y, "natural", fidelity=1)
    half = grade_scene(x, y, "natural", fidelity=.5)
    np.testing.assert_allclose(half, (v.astype(float) + full) / 2, atol=1)


def test_depth_uses_positive_environment_only():
    from src.photoreal.structure_guide import layout_from_prompt

    for prompt, expected in [("An alley, no pan", "street"), ("Wide shot of a woodland trail, no streets", "forest")]:
        plan = plan_scene(prompt, spec())
        layout = layout_from_prompt(plan.structure_prompt, spec())
        assert plan.mode == "depth" and layout.ground == expected and layout.camera == "static"


def test_auto_preview_uses_recorded_exposure(monkeypatch, tmp_path):
    from scripts import photoreal_regrade

    for name in ["guide.mp4", "vace13_auto_raw.mp4"]:
        (tmp_path / name).touch()
    (tmp_path / "plan.json").write_text(json.dumps({"exposure": "night"}), encoding="utf-8")
    sample = np.full((5, 32, 48, 3), 20, np.uint8)
    video = []
    monkeypatch.setattr(bake, "read_video", lambda _: sample)
    monkeypatch.setattr(bake, "write_video", lambda path, frames, fps: video.append(frames))
    monkeypatch.setattr(sys, "argv", ["regrade", str(tmp_path), "--levels", "0"])
    assert photoreal_regrade.main() == 0
    np.testing.assert_array_equal(video[0][:, :, 48:], grade_scene(sample, sample, "night"))
