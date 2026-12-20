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


def test_finetune_caption_uses_registry_vocabulary(tmp_path):
    import json as _json

    from scripts.photoreal_finetune_prep import (
        dominant_colors, light_phrase, load_registry_colors, motion_phrase, registry_caption,
    )

    frames = np.zeros((9, 32, 48, 3), np.uint8)
    frames[..., 0] = 230
    frames[..., 1] = 120
    frames[..., 2] = 30  # orange, static, mid-bright
    assert dominant_colors(frames)[0] == (230, 120, 30)
    assert motion_phrase(frames) == "locked-off camera"
    assert light_phrase(frames) == "natural daylight"
    reg = tmp_path / "reg.json"
    reg.write_text(_json.dumps([{"name": "Sunstone", "rgb": [235, 125, 35]}, {"name": "Tidewell", "r": 20, "g": 60, "b": 160}]))
    registry = load_registry_colors(reg)
    cap = registry_caption("A desert at dusk.", frames, registry)
    assert cap.startswith("A desert at dusk,") and "Sunstone" in cap and "orange" in cap


def test_diffsynth_lora_keys_convert_to_diffusers():
    from src.photoreal.model_render import convert_diffsynth_lora

    out = convert_diffsynth_lora({
        "blocks.3.self_attn.q.lora_A.default.weight": 1,
        "blocks.3.cross_attn.o.lora_B.default.weight": 2,
        "vace_blocks.0.ffn.0.lora_A.default.weight": 3,
        "pipe.dit.blocks.1.ffn.2.lora_B.weight": 4,
    })
    assert out == {
        "transformer.blocks.3.attn1.to_q.lora_A.weight": 1,
        "transformer.blocks.3.attn2.to_out.0.lora_B.weight": 2,
        "transformer.vace_blocks.0.ffn.net.0.proj.lora_A.weight": 3,
        "transformer.blocks.1.ffn.net.2.lora_B.weight": 4,
    }


def test_motion_phrase_separates_camera_pan_from_local_motion():
    from scripts.photoreal_finetune_prep import motion_phrase

    rng = np.random.default_rng(3)
    base = (rng.random((160, 240)) * 255).astype(np.float32)
    pan = np.stack([np.roll(base, 3 * i, axis=1) for i in range(17)])[..., None].repeat(3, -1)
    assert motion_phrase(pan) == "fast camera movement"
    still = np.stack([base.copy() for _ in range(17)])
    still[:, 100:, :] = rng.random((17, 60, 240)) * 255  # churning "water" in a static shot
    assert motion_phrase(still[..., None].repeat(3, -1)) == "locked-off camera"


def test_commons_fetch_filters():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "fetch_commons", Path(__file__).resolve().parents[1] / "scripts" / "photoreal_fetch_commons.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    for ok in ("CC0", "Public domain", "PD-USGov", "CC BY 4.0", "CC BY 3.0"):
        assert m.license_ok(ok), ok
    for bad in ("CC BY-SA 4.0", "CC BY-NC 4.0", "CC BY-ND 2.0", "", "Fair use"):
        assert not m.license_ok(bad), bad
    assert m.license_ok("CC BY-SA 4.0", allow_sa=True)
    assert not m.looks_like_footage("File:Blender animation of a fox.webm")
    assert m.looks_like_footage("File:Red fox in snow.webm", "A fox hunting in deep snow")
    derivs = [
        {"type": "video/webm; codecs=vp9", "height": 240, "src": "a"},
        {"type": "video/webm; codecs=vp9", "height": 720, "src": "b"},
        {"type": "video/webm; codecs=vp9", "height": 1080, "src": "c"},
        {"type": "audio/ogg", "height": 0, "src": "d"},
    ]
    assert m.pick_derivative(derivs, "orig") == "b"
    assert m.pick_derivative([], "orig") == "orig"
    cap = m.caption_from("File:Red_fox_in_snow.webm", "<p>A red fox hunting mice in deep snow.</p>", "fox")
    assert cap == "A red fox hunting mice in deep snow"
    assert m.caption_from("File:Waves_2019.webm", "", "ocean waves") == "Waves 2019"


def test_prep_clean_caption():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "prep", Path(__file__).resolve().parents[1] / "scripts" / "photoreal_finetune_prep.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.clean_caption("flowers wind: Tulips moving in the breeze. Music is 'Space Coast' from YouTube's library.") \
        == "Tulips moving in the breeze"
    assert m.clean_caption("In this video, the audio has been removed. Waves break on a pebble beach.") \
        == "Waves break on a pebble beach"
    assert m.clean_caption("Join Open Earth for a flight through the Alps.") == ""


def test_prep_clean_caption_gear_and_ids():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "prep2", Path(__file__).resolve().parents[1] / "scripts" / "photoreal_finetune_prep.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.clean_caption("Deer grazing at dusk (12345678). Filmed with a Sony NEX FS 100.") == "Deer grazing at dusk"
    assert m.clean_caption("Moscow traffic - Shot on DJI Mavic - 4K") == "Moscow traffic"
