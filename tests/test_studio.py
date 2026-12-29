"""Analytic studio tests check physical controls and the actual encoded file."""
import shutil

import numpy as np
import pytest

from src.creation.plan import compile_scene_plan
from src.photoreal import get_render_backend
from src.pipeline import generate_full_video
from src.procedural.generator import ProceduralVideoGenerator


@pytest.fixture
def config(tmp_path):
    return {"render": {"engine": "photoreal", "upgrade_resolution": False},
            "output": {"width": 320, "height": 192, "fps": 24, "dir": str(tmp_path / "output")}}


def render(plan, t=0):
    return get_render_backend("photoreal").render_frame(plan.spec, t, 320, 192, seed=42, t_content=t)


@pytest.mark.parametrize("subject", ["blue cube", "red ball", "green sphere", "yellow square"])
def test_geometry_is_lit_and_repeatable(config, subject):
    plan = compile_scene_plan(f"A {subject}. Fixed camera.", 2, config=config, seed=42)
    assert plan.preview()["studio"]["backend"] == "analytic-studio.v1"
    a = render(plan)
    np.testing.assert_array_equal(render(plan), a)
    assert a.shape == (192, 320, 3) and a.dtype == np.uint8
    assert np.ptp(a[80:110, 140:180].astype(float).mean(2)) > 20


def test_lighting_moves_the_highlight_without_moving_the_subject(config):
    plans = [compile_scene_plan(f"A polished red ball. Light from the {side}. Fixed camera.",
                                2, config=config, seed=42) for side in ("left", "right")]
    assert plans[0].preview()["subjects"] == plans[1].preview()["subjects"]
    # The strongest neutral reflection should move from one side of the red sphere to the other.
    peaks = [np.argmax(render(plan)[76:99, 141:180, 1].max(0)) for plan in plans]
    assert peaks[0] < 19 < peaks[1]


def test_named_colors_materials_and_motion(config):
    config["registry_mappings"] = [{"domain": "color", "key": "berry", "name": "Rose Mist",
                                    "r": 208, "g": 45, "b": 93}]
    plan = compile_scene_plan("A matte Rose Mist ball hits a polished blue ball.", 2, config=config, seed=42)
    assert plan.spec.scene_layers[0]["color"] == [208, 45, 93]
    surfaces = plan.preview()["studio"]["surfaces"]
    assert surfaces["actor0"]["roughness"] > surfaces["actor1"]["roughness"]
    assert np.abs(render(plan, .1).astype(float) - render(plan, 1.9)).mean() > 2
    numeric = compile_scene_plan("A metallic blue cube. Roughness 0.42.", 2, config=config)
    assert numeric.preview()["studio"]["roughness"] == .42


def test_fallback_is_explicit_and_not_used_for_discovery(config):
    forest = compile_scene_plan("A red ball in a forest.", 2, config=config)
    assert forest.preview()["studio"] is None
    assert any("grading" in warning for warning in forest.warnings)
    discovery = compile_scene_plan("A red ball.", 2, config={**config, "generation_mode": "discovery"})
    assert discovery.preview()["studio"] is None


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs muxer")
def test_reflection_is_not_another_subject(config, tmp_path):
    prompt = "A red ball hits a blue ball with an impact sound. Fixed camera."
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    assert plan.preview()["studio"]
    generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "studio.mp4")
    assert generator.last_verification["status"] == "pass", generator.last_verification
