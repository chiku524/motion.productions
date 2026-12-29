"""Production fidelity is measured on decoded frames, separately from survey diversity."""
import imageio.v2 as imageio
import numpy as np
import pytest

from src.creation.builder import build_spec_from_instruction
from src.interpretation import interpret_user_prompt
from src.procedural.generator import ProceduralVideoGenerator


def render(tmp_path, prompt, mode="production"):
    config = {
        "output": {"dir": str(tmp_path / "output"), "width": 256, "height": 144, "fps": 12},
        "render": {"engine": "procedural"},
        "generation_mode": mode,
    }
    generator = ProceduralVideoGenerator(config=config)
    path = generator.generate_clip(prompt, tmp_path / "sample.mp4", 1, seed=42)
    frames = np.asarray(imageio.mimread(path, format="ffmpeg"), dtype=np.int16)
    assert frames.shape == (12, 144, 256, 3)
    return generator._last_spec, frames


@pytest.mark.parametrize("color,rgb", [("red", (255, 0, 0)), ("blue", (0, 0, 255))])
def test_solid_field_survives_encoding(tmp_path, color, rgb):
    spec, frames = render(tmp_path, f"A solid {color} frame. No motion.")
    assert spec.creation_mode == "solid"
    assert "discovery_values" not in spec.instance
    assert np.mean(np.all(np.abs(frames - rgb) <= 8, axis=-1)) >= 0.99
    assert np.mean(np.abs(np.diff(frames, axis=0))) < 1


def test_color_edit_preserves_visible_bounce(tmp_path, monkeypatch):
    monkeypatch.setenv("LOOP_CAMERA_VARIATION", "1")
    paths = []
    for color, channel in (("red", 0), ("blue", 2)):
        spec, frames = render(tmp_path, f"A {color} ball bounces to the right.")
        assert spec.scene_layers and spec.pure_colors is None
        assert "discovery_values" not in spec.instance
        assert "camera_variation" not in spec.instance
        assert spec.sfx_events
        mask = frames[..., channel] > np.delete(frames, channel, axis=3).max(axis=3) + 40
        assert np.all(mask.sum(axis=(1, 2)) > 100)
        centers = np.array([np.argwhere(frame).mean(axis=0) for frame in mask])
        assert centers[-1, 1] - centers[0, 1] > 0.45 * frames.shape[2]
        assert centers[4, 0] + 25 < min(centers[0, 0], centers[8, 0])
        paths.append(centers)
    assert np.max(np.linalg.norm(paths[0] - paths[1], axis=1)) < 0.02 * 256


def test_discovery_still_samples_and_stamps(tmp_path):
    spec, _ = render(tmp_path, "A red ball bounces to the right.", "discovery")
    assert spec.instance["generation_mode"] == "discovery"
    assert spec.instance["discovery_values"]["colors"]
    assert spec.pure_colors and spec.pure_sounds and not spec.scene_layers


@pytest.mark.parametrize("source", ["color_by_name", "static_colors"])
def test_registry_binding_and_explicit_camera_lock(source):
    knowledge = {source: {"Rose dawn": {"name": "Rose dawn", "r": 232, "g": 116, "b": 100}}}
    spec = build_spec_from_instruction(
        interpret_user_prompt("A solid rose dawn frame."), knowledge=knowledge, generation_mode="production"
    )
    assert spec.palette_colors == [(232, 116, 100)]
    spec = build_spec_from_instruction(
        interpret_user_prompt("A solid red ball bounces to the right. Keep the camera still."),
        generation_mode="production",
    )
    assert spec.creation_mode != "solid"
    assert spec.camera_motion == "static" and spec.camera_steadiness == "locked"
    assert spec.scene_layers


def test_directed_pairing_has_no_novelty_stamp():
    spec = build_spec_from_instruction(
        interpret_user_prompt("A pixel field of red paired with blue"), generation_mode="production"
    )
    assert spec.pure_colors and "discovery_values" not in spec.instance
    with pytest.raises(ValueError, match="generation mode"):
        build_spec_from_instruction(interpret_user_prompt("a ball"), generation_mode="typo")
