"""CPU-only checks for the route A helpers (no torch / diffusers needed)."""
from types import SimpleNamespace

import numpy as np

from src.photoreal.model_render import (
    CANDIDATES,
    _lab_to_srgb,
    _srgb_to_lab,
    build_model_prompt,
    color_match,
    guide_to_layout,
    mean_lab_distance,
    palette_phrase,
    snap_num_frames,
)


def test_prompt_keeps_user_words_and_adds_registry_values():
    spec = SimpleNamespace(shot_type="wide", camera_motion="pan", lighting_preset="golden_hour",
                           palette_colors=[(20, 80, 40), (230, 130, 40)])
    p = build_model_prompt("A fox in the snow.", spec, palette_words=True)
    assert p.startswith("A fox in the snow,")
    assert "wide establishing shot" in p and "slow lateral pan" in p and "golden hour" in p
    assert "green" in p and "orange" in p and "photorealistic" in p


def test_prompt_leaves_colour_words_out_by_default():
    spec = SimpleNamespace(shot_type="wide", camera_motion="pan", lighting_preset="golden_hour",
                           palette_colors=[(130, 70, 190)])
    assert "purple" not in build_model_prompt("A street", spec)


def test_prompt_without_spec():
    assert build_model_prompt("ocean", None).startswith("ocean, photorealistic")


def test_palette_phrase_dedupes_and_handles_bad_entries():
    assert palette_phrase([(200, 48, 48), (201, 50, 50), "bad"]) == "red colour palette"
    assert palette_phrase(None) == ""


def test_lab_roundtrip():
    rgb = np.random.default_rng(0).integers(0, 256, (64, 64, 3), dtype=np.uint8)
    back = _lab_to_srgb(_srgb_to_lab(rgb))
    assert np.abs(back.astype(int) - rgb.astype(int)).max() <= 2


def test_color_match_moves_toward_reference():
    rng = np.random.default_rng(1)
    src = np.clip(rng.normal(60, 20, (4, 32, 32, 3)), 0, 255).astype(np.uint8)
    src[..., 2] = 200  # bluish
    ref = np.zeros_like(src)
    ref[..., 0] = 220  # reddish
    ref[..., 1] = 90
    ref[..., 2] = 40
    before = mean_lab_distance(src, ref)
    after = mean_lab_distance(color_match(src, ref, strength=0.8), ref)
    assert after < before * 0.6
    assert np.array_equal(color_match(src, ref, strength=0), src)


def test_layout_blur_keeps_shape_and_smooths():
    f = np.zeros((2, 48, 64, 3), np.uint8)
    f[:, :, 32:] = 255
    out = guide_to_layout(f)
    assert out.shape == f.shape and out.dtype == np.uint8
    assert 0 < out[0, 24, 32, 0] < 255  # edge softened


def test_frames_snap_to_4k_plus_1():
    assert snap_num_frames(81) == 81
    assert snap_num_frames(80) == 77
    assert all((snap_num_frames(n) - 1) % 4 == 0 for n in range(1, 200))


def test_candidates_well_formed():
    for c in CANDIDATES.values():
        assert c.mode in ("t2v", "layout", "depth", "v2v")
        assert c.model_id.startswith("Wan-AI/")


def test_structure_guide_layouts():
    from src.photoreal.structure_guide import layout_from_prompt, render_structure_guide

    spec = SimpleNamespace(camera_motion="static", shot_type="medium", setting=None)
    fox = layout_from_prompt("A red fox trotting across fresh snow", spec)
    assert fox.subject["kind"] == "quadruped" and fox.moving and fox.horizon is not None
    assert layout_from_prompt("Underwater coral reef", spec).horizon is None
    assert layout_from_prompt("Neon city street, slow pan", spec).camera == "pan"
    v = render_structure_guide("A woman walks through a forest", spec, width=96, height=64, num_frames=9)
    assert v.shape == (9, 64, 96, 3) and v.dtype == np.uint8
    assert v[0, 2].mean() < v[0, -2].mean()  # sky far (dark), ground near (bright)
    assert not np.array_equal(v[0], v[-1])  # the walking subject moves


def test_fidelity_slider_moves_colour_further():
    from src.photoreal.model_render import palette_words_for_fidelity

    rng = np.random.default_rng(2)
    src = np.clip(rng.normal(120, 30, (4, 32, 32, 3)), 0, 255).astype(np.uint8)
    src[..., 0] = 230  # warm gold
    src[..., 1] = 170
    src[..., 2] = 60
    ref = np.zeros_like(src)
    ref[..., 0], ref[..., 1], ref[..., 2] = 190, 150, 200  # pink/purple registry sunset
    d0 = mean_lab_distance(color_match(src, ref, fidelity=0.0), ref)
    d5 = mean_lab_distance(color_match(src, ref, fidelity=0.5), ref)
    d1 = mean_lab_distance(color_match(src, ref, fidelity=1.0), ref)
    assert d1 < d5 < d0
    assert d1 < 6
    assert not palette_words_for_fidelity(0.0) and palette_words_for_fidelity(1.0)
