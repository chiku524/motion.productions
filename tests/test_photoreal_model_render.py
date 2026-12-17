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
    p = build_model_prompt("A fox in the snow.", spec)
    assert p.startswith("A fox in the snow,")
    assert "wide establishing shot" in p and "slow lateral pan" in p and "golden hour" in p
    assert "green" in p and "orange" in p and "photorealistic" in p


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
        assert c.mode in ("t2v", "layout", "v2v")
        assert c.model_id.startswith("Wan-AI/")
