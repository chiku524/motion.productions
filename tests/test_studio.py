"""Analytic studio tests check physical controls and the actual encoded file."""
import shutil
import subprocess

import imageio.v2 as io
import numpy as np
import pytest

from src.analysis.verification import verify_output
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


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("scene", ["A red ball left of a blue cube", "A blue cube follows a red ball to the right"])
def test_pair_needs_matching_light_on_both_shapes(config, tmp_path, scene):
    config["output"].update(width=256, height=144)
    prompt = scene + " with centers 40% apart. Cool light from the left. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "lit.mp4")
    result = gen.last_verification
    assert result["status"] == "pass", result
    contrasts = result["checks"]["light_side"]["observed"]["medianRightMinusLeft"]
    assert len(contrasts) == 2 and max(contrasts) <= -12
    for old, new, key in [("Cool", "Warm", "light_cast"), ("from the left", "from the right", "light_side")]:
        wrong = verify_output(path, prompt.replace(old, new), 2)
        assert wrong["checks"][key]["status"] == "fail"
    soft = verify_output(path, prompt.replace("Cool", "Soft cool"), 2)
    assert soft["checks"]["shadow_softness"]["status"] == "pass"
    assert len(soft["checks"]["shadow_softness"]["observed"]["medianWidthRatio"]) == 2
    hard = verify_output(path, prompt.replace("Cool", "Hard cool"), 2)
    assert hard["checks"]["shadow_softness"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("key,controls", [
    ("light_side", ("Warm light from the left", "Warm light from the right")),
    ("shadow_softness", ("Warm hard light from the right", "Warm soft light from the right")),
])
def test_paired_light_requires_both_subjects(config, tmp_path, key, controls):
    paths = []
    for i, control in enumerate(controls):
        prompt = f"A red ball left of a blue cube with centers 40% apart. {control}. Fixed camera."
        gen = ProceduralVideoGenerator(config=config)
        gen.prepare(prompt, 2, seed=42)
        paths.append(generate_full_video(prompt, 2, generator=gen, config=config, seed=42,
                                         output_path=tmp_path / f"{i}.mp4"))
        assert gen.last_verification["status"] == "pass"
    altered = tmp_path / "split.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(paths[0]), "-i", str(paths[1]), "-filter_complex",
                    "[0:v]crop=160:192:0:0[a];[1:v]crop=160:192:160:0[b];[a][b]hstack[v]",
                    "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-c:a", "copy", str(altered)], check=True)
    for control in controls:
        checks = verify_output(altered, prompt.replace(controls[-1], control), 2)["checks"]
        assert checks["two_subjects"]["status"] == checks["light_cast"]["status"] == "pass"
        assert checks[key]["status"] == "fail"
        assert checks[key]["observed"]["matches"] == 0


def test_shadow_profile_obscured_by_neighbor():
    from src.analysis.verification import _shadow_width

    frame = np.full((120, 160, 3), 180, dtype=np.uint8)
    frame[62:76, 70:90] = 80
    assert _shadow_width(frame, (30, 30, 40, 40), "left") > .26
    assert np.isnan(_shadow_width(frame, (30, 30, 40, 40), "left", neighbor=(78, 30, 40, 40)))
    # Four of the five columns remain. Exclude the red neighbor at the edge.
    frame[:, 80:] = (240, 10, 10)
    assert _shadow_width(frame, (30, 30, 40, 42), "left", neighbor=(80, 30, 40, 40)) > .26


@pytest.mark.parametrize("hidden,bad,expected", [(4, 0, True), (5, 0, None), (5, 5, False), (48, 0, None)])
def test_partial_shadow_evidence_across_windows(hidden, bad, expected):
    import json

    from src.analysis.verification import _check_lighting

    rows = [[.15, .18] for _ in range(48)]
    # A moving neighbor obscures one profile across the boundary between
    # seconds. A visible wrong shadow on the other side must still count.
    start = 24-hidden//2
    for row in rows[start:start+hidden]:
        row[0] = np.nan
    for row in rows[start:start+bad]:
        row[1] = .34

    def check(key, ok, observed, target):
        assert key == "shadow_softness" and bool(ok) == bool(expected)
        assert (ok is None) == (expected is None)
        assert observed["obscuredFrames"] == min(hidden, 24)
        json.dumps(observed, allow_nan=False)

    wants = {"shadow_softness": "hard", "pair_boxes": [False, False]}
    _check_lighting({"shadow_softness": rows}, wants, True, 24, 48, check)


@pytest.mark.parametrize("width,expected", [(.15, None), (.34, False)])
def test_clipped_shadow_cannot_pass_or_hide_failure(width, expected):
    from src.analysis.verification import _check_lighting

    rows = [[width, .18] for _ in range(24)]
    rows[0][0] = None
    evidence = {}

    def check(key, ok, observed, target):
        evidence[key] = ok, observed["clippedOrSmallFrames"]

    wants = {"shadow_softness": "hard", "pair_boxes": [False, False]}
    _check_lighting({"shadow_softness": rows}, wants, True, 24, 24, check)
    assert evidence["shadow_softness"] == (expected, 1)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
def test_decoded_light_direction_across_second_boundary(config, tmp_path):
    config["registry_mappings"] = [dict(domain="color", key="ember", name="Bright Ember", r=240, g=48, b=18)]
    prompt = "A Bright Ember ball. Light from the right. Fixed camera."
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "key.mp4")
    assert generator.last_verification["status"] == "pass"
    assert generator.last_verification["checks"]["light_side"]["observed"]["medianRightMinusLeft"] >= 12
    reversed_light = verify_output(path, prompt.replace("the right", "the left"), 2, bindings=plan.bindings)
    assert reversed_light["checks"]["light_side"]["status"] == "fail"

    # Four wrong frames in each second pass the aligned windows. The
    # moving one-second check must catch all eight in the same window.
    frames = np.asarray(io.mimread(path, format="ffmpeg"))
    frames[20:28, 64:128, 128:192] = frames[20:28, 64:128, 128:192][:, :, ::-1].copy()
    altered = tmp_path / "flipped.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "320x192", "-framerate", "24", "-i", "-", "-i", str(path),
                    "-map", "0:v", "-map", "1:a", "-c:v", "libx264rgb", "-crf", "0",
                    "-c:a", "copy", str(altered)], input=frames.tobytes(), check=True)
    checks = verify_output(altered, prompt, 2, bindings=plan.bindings)["checks"]
    assert {k for k, v in checks.items() if v["status"] != "pass"} == {"light_side"}
    assert checks["light_side"]["status"] == "fail"
    assert checks["light_side"]["observed"]["matches"] == 16


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("width,height", [(320, 192), (256, 144)])
def test_registry_cube_light_tracks_moving_faces(config, tmp_path, side, width, height):
    config["output"].update(width=width, height=height)
    config["registry_mappings"] = [dict(domain="color", key="c434", name="Deep Ocean Blue", r=14, g=70, b=121)]
    prompt = f"A Deep Ocean Blue cube moves right. Light from the {side}. Fixed camera."
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "box.mp4")
    result = generator.last_verification
    assert result["status"] == "pass", result
    assert result["checks"]["box_hue_shape"]["observed"] == 48
    contrast = result["checks"]["light_side"]["observed"]["medianRightMinusLeft"]
    assert contrast >= 12 if side == "right" else contrast <= -12
    other = "left" if side == "right" else "right"
    reversed_light = prompt.replace("from the " + side, "from the " + other)
    checks = verify_output(path, reversed_light, 2, bindings=plan.bindings)["checks"]
    assert {k for k, v in checks.items() if v["status"] != "pass"} == {"light_side"}
    assert checks["light_side"]["status"] == "fail"
    swapped = verify_output(path, prompt.replace("cube", "ball"), 2, bindings=plan.bindings)
    assert swapped["checks"]["ball_hue_shape"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("shape,cast", [("ball", "cool"), ("cube", "warm")])
@pytest.mark.parametrize("width,height,seed", [(320, 192, 42), (256, 144, 8)])
def test_studio_light_cast_is_measured_independently(config, tmp_path, shape, cast, width, height, seed):
    config["output"].update(width=width, height=height)
    config["registry_mappings"] = [dict(domain="color", key="c434", name="Deep Ocean Blue", r=14, g=70, b=121)]
    prompt = f"A Deep Ocean Blue {shape} moves right. {cast} light from the right. Fixed camera."
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=seed)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "cast.mp4")
    result = generator.last_verification
    assert result["status"] == "pass", result
    assert result["checks"]["light_cast"]["observed"]["matches"] == 24
    other = "cool" if cast == "warm" else "warm"
    checks = verify_output(path, prompt.replace(cast, other), 2, bindings=plan.bindings)["checks"]
    assert checks["light_cast"]["status"] == "fail"
    assert checks["light_side"]["status"] == "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("shape,modifiers", [("cube", "warm hard"), ("ball", "soft cool"),
                                             ("ball", "hard cool"), ("cube", "warm soft")])
def test_shadow_softness_tracks_moving_subject(config, tmp_path, shape, modifiers):
    config["registry_mappings"] = [dict(domain="color", key="c434", name="Deep Ocean Blue", r=14, g=70, b=121)]
    prompt = f"A Deep Ocean Blue {shape} moves right. {modifiers} light from the right. Fixed camera."
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    hard = "hard" in modifiers
    assert plan.preview()["studio"]["lightSize"] == (.15 if hard else .54)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "shadow.mp4")
    result = generator.last_verification
    assert result["status"] == "pass", result
    swapped = prompt.replace("hard", "soft") if hard else prompt.replace("soft", "hard")
    checks = verify_output(path, swapped, 2, bindings=plan.bindings)["checks"]
    assert checks["shadow_softness"]["status"] == "fail"
    assert all(checks[k]["status"] == "pass" for k in ("light_cast", "light_side", "direction"))


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("shape,light,seed", [
    ("cube", "Warm hard light from the right", 8),
    ("cube", "Hard cool light from the left", 8),
    ("ball", "Hard cool light from the right", 8),
    ("cube", "Cool soft light from the right", 42),
])
def test_small_dark_subjects_under_combined_lighting(config, tmp_path, shape, light, seed):
    config["output"].update(width=256, height=144)
    config["registry_mappings"] = [dict(domain="color", key="c434", name="Deep Ocean Blue", r=14, g=70, b=121)]
    prompt = f"A Deep Ocean Blue {shape} moves right. {light}. Fixed camera."
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=seed)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "small.mp4")
    result = generator.last_verification
    assert result["status"] == "pass", result
    key = "box_hue_shape" if shape == "cube" else "ball_hue_shape"
    assert result["checks"][key]["observed"] == 48
    wrong = prompt.replace(shape, "ball" if shape == "cube" else "cube")
    assert verify_output(path, wrong, 2, bindings=plan.bindings)["status"] == "fail"


@pytest.mark.parametrize("side", ["left", "right"])
def test_small_box_shadow_resists_three_corrupted_columns(side):
    from src.analysis.verification import _shadow_width

    y = np.arange(144)[:, None, None]
    image = np.full((144, 256, 3), 135., dtype=float)
    box = (108, 52, 40, 40)
    dip = 50*np.exp(-((y-90)/6)**2)
    damaged = slice(150, 153) if side == "left" else slice(103, 106)
    image[:, damaged] -= dip
    assert _shadow_width(image, box, side, angular=True) == 0
    image[:] = 135.-dip
    image[:, damaged] = 135.
    assert .23 < _shadow_width(image, box, side, angular=True) < .27
    # Retain the original seven-pixel reach if the extra floor is clipped.
    edge = 209 if side == "left" else 7
    assert .23 < _shadow_width(image, (edge, 52, 40, 40), side, angular=True) < .27
    clipped = 210 if side == "left" else 6
    assert _shadow_width(image, (clipped, 52, 40, 40), side, angular=True) is None


def test_shadow_needs_an_isolated_dip_opposite_the_light():
    from src.analysis.verification import _shadow_width

    y = np.arange(144)[:, None, None]
    image = np.full((144, 256, 3), 135., dtype=float)
    box = (108, 52, 40, 40)
    assert _shadow_width(image, box, "left") == 0
    assert _shadow_width(image, (0, 52, 40, 40), "right") is None
    image[:, 148:] -= 50*np.exp(-((y-90)/5)**2)
    assert .18 < _shadow_width(image, box, "left") < .24
    assert _shadow_width(image, box, "right") == 0
    image[:, 148:] -= 50*np.exp(-((y-104)/4)**2)
    assert _shadow_width(image, box, "left") == 0


def test_light_cast_excludes_color_alias(config):
    config["registry_mappings"] = [dict(domain="color", key="ember", name="Warm Ember", r=240, g=48, b=18)]
    for light, expected in [("Light", 0), ("Cool light", -1), ("Warm light", 1)]:
        prompt = f"A Warm Ember cube. {light} from the left. Fixed camera."
        plan = compile_scene_plan(prompt, 2, config=config, seed=42)
        assert plan.preview()["studio"]["warmth"] == expected


def test_light_cast_needs_neutral_midtone_scenery():
    from src.analysis.verification import _light_cast

    image = np.full((144, 256, 3), [255, 15, 20], dtype=np.int16)
    rect = (108, 52, 40, 40)
    assert _light_cast(image, rect) is None
    image[:] = [120, 120, 120]
    image[:72, :128] = [125, 120, 115]
    assert np.count_nonzero(np.asarray(_light_cast(image, rect)) > .035) == 1


def test_box_light_requires_a_step_in_surface_color():
    from src.analysis.verification import _box_light_contrast

    image = np.zeros((48, 48, 3), dtype=np.int16)
    rect = (0, 0, 48, 48)
    image[..., 0] = np.linspace(80, 200, 48)
    assert _box_light_contrast(image, rect) == 0
    image[:, :12] = [150, 110, 110]
    image[:, 12:] = [145, 20, 20]
    assert _box_light_contrast(image, rect) > 12
    assert _box_light_contrast(image[:, ::-1], rect) < -12
    assert _box_light_contrast(image, (0, 0, 20, 20)) is None
    assert _box_light_contrast(image, (0, 0, 21, 24)) is None
    assert _box_light_contrast(image, (0, 0, 24, 21)) is None
    assert _box_light_contrast(image, (0, 0, 22, 22)) > 12
    image[:] = 100
    assert _box_light_contrast(image, rect) == 0


def test_flat_or_tiny_disk_has_no_light_evidence():
    from src.analysis.verification import _light_contrast

    uniform = np.full((24, 24, 3), (32, 120, 160), dtype=np.int16)
    assert _light_contrast(uniform, (0, 0, 24, 24)) == 0
    assert _light_contrast(uniform, (0, 0, 12, 12)) is None


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("finish,wrong", [("matte", "glossy"), ("polished", "matte"), ("glossy", "matte")])
def test_encoded_surface_finish_is_independent_of_plan(config, tmp_path, finish, wrong):
    config["registry_mappings"] = [dict(domain="color", key="ember", name="Bright Ember", r=240, g=48, b=18)]
    prompt = f"A {finish} Bright Ember ball moves right. Light from the left. Fixed camera."
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "finish.mp4")
    report = generator.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["finish"]["observed"]["matches"] == 24
    checks = verify_output(path, prompt.replace(finish, wrong), 2, bindings=plan.bindings)["checks"]
    assert {k for k, v in checks.items() if v["status"] != "pass"} == {"finish"}
    assert checks["finish"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("relation", ["left of", "follows"])
def test_paired_finishes_follow_prompt_order(config, tmp_path, relation):
    config["registry_mappings"] = [dict(domain="color", key="ember", name="Bright Ember", r=240, g=48, b=18)]
    prompt = (f"A glossy Bright Ember ball {relation} a matte blue ball with centers 40% apart. "
              "Warm light from the right. Fixed camera.")
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=generator, config=config, seed=42, output_path=tmp_path / "pair.mp4")
    assert generator.last_verification["status"] == "pass", generator.last_verification
    for i, (old, new) in enumerate([("glossy", "matte"), ("matte", "glossy")], 1):
        checks = verify_output(path, prompt.replace(old, new), 2, bindings=plan.bindings[::-1])["checks"]
        assert {k for k, v in checks.items() if v["status"] == "fail"} == {f"finish_{i}"}
        assert checks[f"finish_{3-i}"]["status"] == "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("center", ["matte blue ball", "mirror white ball", "blue cube"])
def test_orbit_checks_finish_independently_of_motion(config, tmp_path, center):
    config["registry_mappings"] = [dict(domain="color", key="ember", name="Bright Ember", r=240, g=48, b=18)]
    prompt = (f"A glossy Bright Ember ball orbits a {center} twice counterclockwise "
              "with a radius of 27%. Fixed camera.")
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=generator, config=config, seed=42, output_path=tmp_path / "orbit.mp4")
    assert generator.last_verification["status"] == "pass", generator.last_verification
    swaps = [("glossy", "matte")]
    if center.startswith("matte"):
        swaps.append(("matte", "glossy"))
    for index, (word, replacement) in enumerate(swaps, 1):
        checks = verify_output(path, prompt.replace(word, replacement), 2, bindings=plan.bindings[::-1])["checks"]
        assert {k for k, v in checks.items() if v["status"] != "pass"} == {f"finish_{index}"}
        assert checks[f"finish_{index}"]["status"] == "fail"
        assert checks["orbit_distance"]["status"] == checks["orbit_turns"]["status"] == "pass"
        if center.startswith("mirror"):
            assert checks["moving_reflection"]["status"] == "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("action,light", [
    ("glossy red ball moves right while a matte blue ball moves left", "warm hard"),
    ("matte red ball moves from (20%, 25%) to (80%, 25%), then at 0.75 seconds "
     "a glossy blue ball moves from (80%, 70%) to (20%, 70%)", "cool soft"),
    ("glossy red ball orbits a matte blue ball twice clockwise", "warm hard"),
    ("glossy red ball orbits a matte blue ball twice clockwise", "cool soft"),
])
def test_lit_motion_pair(config, tmp_path, action, light):
    prompt = f"A {action}. {light} light from the left. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "lit.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    edits = [("the left", "the right", "light_side"),
             ("glossy", "matte", "finish_1" if action.startswith("glossy") else "finish_2")]
    if "soft" in light or "hard" in light:
        edits.append(("soft", "hard", "shadow_softness") if "soft" in light else ("hard", "soft", "shadow_softness"))
    for old, new, key in edits:
        checks = verify_output(path, prompt.replace(old, new), 2, bindings=plan.bindings[::-1])["checks"]
        assert checks[key]["status"] == "fail", checks
        assert checks["two_subjects"]["status"] == "pass"
    if "orbits" in action:
        evidence = gen.last_verification["checks"]["shadow_softness"]["observed"]
        assert 0 < evidence["obscuredFrames"] <= 4
        assert 20 <= evidence["matches"] <= 24 - evidence["obscuredFrames"]


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("pair", ["red cube orbits a blue ball", "red ball orbits a blue cube"])
@pytest.mark.parametrize("softness", ["hard", "soft"])
def test_rotated_cube_orbit_leaves_floor_for_shadows(config, tmp_path, pair, softness):
    config["output"].update(width=256, height=144)
    prompt = (f"A {pair} twice clockwise with a radius of 27%. "
              f"Warm {softness} light from the left. Fixed camera.")
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "lit.mp4")
    checks = gen.last_verification["checks"]
    assert gen.last_verification["status"] == "pass", checks
    assert checks["shadow_softness"]["observed"]["clippedOrSmallFrames"] == 0
    assert checks["orbit_distance"]["expected"] == .27
    other = "soft" if softness == "hard" else "hard"
    altered = verify_output(path, prompt.replace(softness, other), 2, bindings=plan.bindings)
    assert altered["checks"]["shadow_softness"]["status"] == "fail"


def test_finish_in_color_label_does_not_change_material(config):
    config["registry_mappings"] = [dict(domain="color", key="ember", name="Matte Ember", r=240, g=48, b=18)]
    plan = compile_scene_plan("A Matte Ember ball.", 2, config=config, seed=42)
    assert plan.preview()["studio"]["material"] == "ceramic"
    assert plan.spec.scene_layers[0]["color"] == [240, 48, 18]
    assert not any(b["key"] == "material" for b in plan.bindings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("action,key", [
    ("polished red cube moves right", "finish"),
    ("glossy red cube orbits a matte blue ball once clockwise", "finish_1"),
    ("matte red ball follows a glossy blue cube with centers 40% apart", "finish_2"),
    ("matte red cube left of a glossy blue cube", "finish_1"),
])
def test_decoded_box_finish(config, tmp_path, action, key):
    prompt = f"A {action}. Light from the right. Fixed camera."
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=generator, config=config, seed=42, output_path=tmp_path / "box.mp4")
    assert generator.last_verification["status"] == "pass", generator.last_verification
    old = "glossy" if key == "finish_2" else action.split()[0]
    changed = prompt.replace(old, "glossy" if old == "matte" else "matte", 1)
    checks = verify_output(path, changed, 2, bindings=plan.bindings[::-1])["checks"]
    assert {k for k, v in checks.items() if v["status"] != "pass"} == {key}
    assert checks[key]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("action,side,key", [
    ("glossy Bright Ember cube moves right", "right", "finish"),
    ("matte red cube left of a polished blue cube", "right", "finish_1"),
    ("polished red cube orbits a blue ball once clockwise", "left", "finish_1"),
])
def test_small_box_finish_and_light(config, tmp_path, action, side, key):
    config["output"].update(width=160, height=96)
    config["registry_mappings"] = [dict(domain="color", key="ember", name="Bright Ember", r=240, g=48, b=18)]
    prompt = f"A {action}. Light from the {side}. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "small.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    finish = action.split()[0]
    altered = prompt.replace(finish, "glossy" if finish == "matte" else "matte", 1)
    checks = verify_output(path, altered, 2, bindings=plan.bindings)["checks"]
    assert checks[key]["status"] == "fail"
    assert checks["light_side"]["status"] == "pass"
    opposite = prompt.replace("from the " + side, "from the " + ("left" if side == "right" else "right"))
    checks = verify_output(path, opposite, 2, bindings=plan.bindings)["checks"]
    assert checks["light_side"]["status"] == "fail"
    assert checks[key]["status"] == "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("action,side", [("blue cube follows a red ball", "left"),
                                         ("red cube orbits a blue ball once clockwise", "right")])
def test_small_box_on_cool_floor(config, tmp_path, action, side):
    config["output"].update(width=160, height=96)
    prompt = f"A glossy {action}. Cool light from the {side}. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "cool.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    wrong = verify_output(path, prompt.replace("cube", "ball"), 2, bindings=plan.bindings)
    assert wrong["checks"]["two_subjects"]["status"] == "fail"


def test_small_box_rejects_lateral_chroma():
    from src.analysis.verification import _lit_box

    image = np.zeros((72, 72, 3), dtype=np.int16)
    image[20:44, 20:44, 2] = 140
    image[44:52, 20:44, 2] = 55
    assert _lit_box(image, np.nonzero(image[..., 2])[::-1])[2] == (20, 20, 24, 24)
    image[44:52, 20:44] = 0
    image[20:44, 44:52, 2] = 55
    assert _lit_box(image, np.nonzero(image[..., 2])[::-1]) is None


def test_box_finish_requires_faces_and_a_sustained_highlight():
    from src.analysis.verification import _box_surface_sample

    pixels = np.full((48, 48, 3), [170, 35, 35], dtype=np.int16)
    assert _box_surface_sample(pixels, (0, 0, 20, 20)) is None
    assert _box_surface_sample(pixels, (0, 0, 48, 48)) == (0, 0)
    pixels[:, :12] = [100, 30, 30]
    pixels[24, 29] = 255
    pixels[:, 30] = 255
    lift, shading = _box_surface_sample(pixels, (0, 0, 48, 48))
    assert lift == 0 and shading > 12


def test_flat_surface_and_isolated_glint_do_not_establish_finish():
    from src.analysis.verification import _surface_sample, _check_finish

    frame = np.full((32, 32, 3), (200, 50, 30), dtype=np.uint8)
    frame[16, 16] = 255
    sample = _surface_sample(frame, (0, 0, 32, 32))
    assert sample == (0, 0)
    assert _surface_sample(frame, (0, 0, 12, 12)) is None
    results = []

    def check(name, result, *args):
        results.append(result)

    for finish in ("matte", "glossy"):
        _check_finish([sample]*48, finish, 24, 48, check)
        _check_finish([None]*48, finish, 24, 48, check)
    _check_finish([(6, 80)]*20 + [(80, 80)]*8 + [(6, 80)]*20, "matte", 24, 48, check)
    assert results == [False, None, False, None, False]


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


@pytest.mark.parametrize("weather", ["rain", "snow"])
def test_weather_is_behind_the_studio_subject(config, weather):
    plan = compile_scene_plan(f"A glossy red ball in the {weather}. Fixed camera.", 2, config=config, seed=42)
    assert plan.preview()["studio"]["weather"] == weather
    wet = render(plan)
    later = render(plan, .25)
    plan.spec.instance["studio"].pop("weather")
    dry = render(plan)
    inside = dry[:, :, 0].astype(int) - dry[:, :, 1] > 80
    assert inside.sum() > 500
    assert np.array_equal(wet[inside], dry[inside])
    assert np.count_nonzero(np.any(wet != later, axis=2)) > 100


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("setting,domain,shape,travel,fps", [
    ("rain", "semantic", "ball", "left", 24),
    ("snow", "interpretation", "cube", "right", 60),
    ("snow", "interpretation", "cube", "down", 24),
])
def test_decoded_studio_weather(config, tmp_path, setting, domain, shape, travel, fps):
    config["output"].update(width=256, height=144, fps=fps)
    config["registry_mappings"] = [
        dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18),
        dict(domain=domain, key="private", target="setting", name="Private Vale", value=setting)]
    prompt = f"A glossy Private Ember {shape} moves {travel} in the Private Vale. Warm light from the right. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=8)
    assert plan.preview()["studio"]["weather"] == setting
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=8, output_path=tmp_path / "wet.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    for key in ("falling_" + setting, "direction", "finish", "light_cast", "light_side", "fixed_background"):
        assert report["checks"][key]["status"] == "pass"
    other = "rain" if setting == "snow" else "snow"
    wrong = verify_output(path, prompt.replace("Private Vale", other), 2, bindings=plan.bindings)
    assert wrong["checks"]["falling_" + other]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_paired_motion_cannot_supply_precipitation(config, tmp_path):
    config["output"].update(width=256, height=144)
    config["registry_mappings"] = [
        dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18),
        dict(domain="interpretation", target="setting", key="private", name="Private Vale", value="snow")]
    prompt = ("A glossy Private Ember cube moves down, while a matte blue ball moves up in the Private Vale. "
              "Warm light from the right. Fixed camera.")
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=8)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=8, output_path=tmp_path / "snow.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    request = report["trackRequest"]
    assert request["colors"][0] == [240, 48, 18]
    assert request["boxes"] == [True, False]
    assert request["weather"] == "snow" and request["directions"] == ["down", "up"]
    wrong = verify_output(path, prompt.replace("Private Vale", "rain"), 2, bindings=plan.bindings)
    assert wrong["checks"]["two_subjects"]["status"] == "pass"
    assert wrong["checks"]["falling_rain"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("shape,finish,travel,fps", [
    ("cube", "matte", "right", 24), ("ball", "glossy", "down", 12), ("ball", "matte", "up", 60),
])
def test_studio_starfield_with_bright_registry_subject(config, tmp_path, shape, finish, travel, fps):
    config["output"].update(width=256, height=144, fps=fps)
    config["registry_mappings"] = [
        dict(domain="color", key="ember", name="Private Ember", r=255, g=185, b=20),
        dict(domain="interpretation" if shape == "cube" else "semantic", key="private",
             target="setting", name="Private Vale", value="space")]
    label = "Diameter" if shape == "ball" else "Width"
    prompt = (f"A {finish} Private Ember {shape} moves {travel} in the Private Vale. "
              f"Light from the right. Fixed camera. {label} 26% of frame width.")
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=8)
    assert plan.preview()["studio"]["starfield"]
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=8, output_path=tmp_path / "space.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["starfield"]["status"] == "pass"
    if shape == "cube":
        unmeasurable = verify_output(path, prompt.replace("Light", "Warm soft light"), 2, bindings=plan.bindings)
        for control in ("light_cast", "shadow_softness"):
            assert unmeasurable["checks"][control]["status"] == "unsupported"
    wrong = verify_output(path, prompt.replace("Private Vale", "rain"), 2, bindings=plan.bindings)
    assert wrong["checks"]["falling_rain"]["status"] == "fail"


def test_fallback_is_explicit_and_not_used_for_discovery(config):
    cube = compile_scene_plan("A red cube in the snow.", 2, config=config, seed=42)
    assert cube.preview()["studio"]["weather"] == "snow"
    tree = compile_scene_plan("A red ball and a tree in the rain.", 2, config=config, seed=42)
    assert tree.preview()["studio"] is None
    assert any(layer["kind"] == "tree" for layer in tree.spec.scene_layers)
    forest = compile_scene_plan("A red ball in a forest.", 2, config=config)
    assert forest.preview()["studio"] is None
    assert any("grading" in warning for warning in forest.warnings)
    discovery = compile_scene_plan("A red ball.", 2, config={**config, "generation_mode": "discovery"})
    assert discovery.preview()["studio"] is None


def test_reflected_ray_uses_nearest_forward_hit_regardless_of_order():
    from src.photoreal.studio import _reflected_objects

    zero = np.zeros((1, 1), np.float32)
    one = np.ones_like(zero)
    normal = (zero, zero, one)
    near = ("circle", 0, 0, 4, 1, np.array([1, 0, 0]), 1)
    far = ("circle", 0, 0, 8, 1, np.array([0, 1, 0]), 1)
    behind = ("circle", 0, 0, -3, 1, np.array([0, 0, 1]), 1)
    for neighbors in ([near, far, behind], [behind, far, near]):
        light = _reflected_objects(normal, normal, neighbors, (0, 0, -1), np.ones(3), .06, zero)
        red, green, blue = light[0, 0]
        assert red > .8 and green == blue == 0


def test_secondary_box_rays_respect_parallel_slabs_and_face_direction():
    from src.photoreal.studio import _BOX_AXES, _box_hit

    # Two parallel rays, one inside the face boundary and one outside.
    for sign in (-1, 1):
        axis = sign * _BOX_AXES[0]
        ray = tuple(np.full(2, a) for a in axis)
        centers = 4 * axis[:, None] + _BOX_AXES[1, :, None] * np.array([.95, 1.05])
        near, far, face = _box_hit(centers, ray, 1.)
        assert near[0] == pytest.approx(3.)
        assert far[0] == pytest.approx(5.)
        assert face[0] == -sign
        assert far[1] < near[1]


def test_nearest_mixed_reflection_is_independent_of_layer_iteration():
    from src.photoreal.studio import _reflected_objects

    zero = np.zeros((1, 1), np.float32)
    normal = (zero, zero, np.ones_like(zero))
    for front, back in [("rect", "circle"), ("circle", "rect")]:
        near = (front, 0, 0, 4, 1, np.array([1, 0, 0]), 1)
        far = (back, 0, 0, 8, 1, np.array([0, 1, 0]), 1)
        behind = ("rect", 0, 0, -4, 1, np.array([0, 0, 1]), 1)
        for neighbors in ([near, far, behind], [behind, far, near]):
            rgb = _reflected_objects(normal, normal, neighbors, (0, 0, -1), np.ones(3), .06, zero)
            assert rgb[0, 0, 0] > .7 and not rgb[0, 0, 1:].any()


def test_reflected_box_corner_extends_beyond_an_inscribed_sphere():
    from src.photoreal.studio import _reflected_objects

    zero = np.zeros((1, 1), np.float32)
    normal = (zero, zero, np.ones_like(zero))
    # The vertical ray misses a sphere at this offset but hits the rotated box.
    for kind in ("circle", "rect"):
        neighbor = (kind, 1.08, 0., 5., 1., np.array([1, 0, 0]), 1.)
        rgb = _reflected_objects(normal, normal, [neighbor], (0, 0, -1), np.ones(3), .06, zero)
        assert (rgb[0, 0, 0] > .02) == (kind == "rect")


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
def test_box_mirror_has_independently_measured_moving_image(config, tmp_path):
    config["output"].update(width=768, height=432, fps=12)
    config["registry_mappings"] = [dict(domain="color", key="ember", name="Bright Ember", r=240, g=48, b=18)]
    prompt = "A Bright Ember ball passes in front of a mirror white cube. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    assert plan.preview()["studio"]["reflectors"] == ["actor1"]
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "face.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report["checks"]
    assert report["checks"]["moving_reflection"]["observed"]["frames"] >= 3
    assert verify_output(path, prompt.replace("Bright Ember", "blue"), 2)["status"] == "fail"
    # Keep the exact same mirror material, geometry, lighting and motion.
    # Disable only secondary object rays and score the resulting encoded file.
    plan = gen.prepare(prompt, 2, seed=42)
    plan.spec.instance["studio"]["reflectors"] = []
    generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "empty.mp4")
    checks = gen.last_verification["checks"]
    assert checks["foreground_pass"]["status"] == "pass", checks
    assert checks["moving_reflection"]["status"] == "fail", checks


def test_matte_and_numeric_surface_controls(config):
    for finish in ("matte", "mirror"):
        plan = compile_scene_plan(f"A red ball orbits a {finish} white ball.", 2, config=config, seed=42)
        central = render(plan)[80:112, 144:176].astype(int)
        red = central[..., 0] - central[..., 1]
        assert (red > 40).any() == (finish == "mirror")
    rough = compile_scene_plan("A red ball orbits a mirror white ball. Roughness 0.7.", 2, config=config)
    assert rough.preview()["studio"]["reflectors"] == []


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("shape", ["ball", "cube"])
def test_reflected_subject_follows_orbit_after_encoding(config, tmp_path, shape):
    config["output"].update(width=768, height=432, fps=12)
    generator = ProceduralVideoGenerator(config=config)
    prompt = f"A red {shape} orbits a mirror white ball once clockwise. Fixed camera."
    plan = generator.prepare(prompt, 2, seed=42)
    assert plan.preview()["studio"]["reflectors"] == ["actor1"]
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "mirror.mp4")
    assert generator.last_verification["status"] == "pass", generator.last_verification["checks"]
    frames = io.mimread(path, format="ffmpeg")
    assert len(frames) == 24
    for i, (dx, dy) in zip((0, 6, 12, 18), [(1, 0), (0, 1), (-1, 0), (0, -1)]):
        # Only look inside the central sphere. The moving object is outside this disk.
        center = frames[i][172:260, 340:428].astype(int)
        yy, xx = np.indices(center.shape[:2]) - 44
        mask = (xx**2 + yy**2 < 42**2) & (center[..., 0] - center[..., 1] > 40)
        assert mask.sum() > 10
        assert (xx[mask] * dx + yy[mask] * dy).mean() > 23

    # Preserve the true orbit and reflective surface but freeze the reflected image.
    frozen = tmp_path / "frozen.mp4"
    for frame in frames[1:]:
        frame[172:260, 340:428] = frames[0][172:260, 340:428]
    # A second lossy encode can change the outer silhouette. Preserve the
    # decoded pixels exactly and remux the original AAC for this control.
    subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "768x432", "-framerate", "12", "-i", "-", "-i", str(path),
                    "-map", "0:v", "-map", "1:a", "-c:v", "libx264rgb", "-crf", "0",
                    "-c:a", "copy", str(frozen)], input=np.asarray(frames).tobytes(), check=True)
    assert np.array_equal(io.mimread(frozen, format="ffmpeg"), frames)
    checks = verify_output(frozen, prompt, 2)["checks"]
    assert checks["two_subjects"]["status"] == "pass", checks
    assert checks["audio_duration"]["status"] == "pass", checks
    assert checks["orbit_turns"]["status"] == "pass", checks
    assert checks["moving_reflection"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
def test_registry_box_reflection_does_not_distort_the_outer_track(config, tmp_path):
    config["registry_mappings"] = [dict(domain="color", key="ember", name="Bright Ember", r=240, g=48, b=18)]
    config["output"].update(width=1280, height=720, fps=24)
    prompt = "A Bright Ember cube orbits a mirror white ball once clockwise. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "ember.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    wrong = verify_output(path, prompt.replace("cube", "ball"), 2, bindings=plan.bindings)
    assert wrong["checks"]["two_subjects"]["status"] == "fail"
    unsupported = verify_output(path, prompt.replace("white ball", "white box"), 2, bindings=plan.bindings)
    assert unsupported["status"] == "unsupported"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("shape", ["ball", "box"])
def test_matte_disk_fails_mirror_requirement(config, tmp_path, shape):
    prompt = f"A red {shape} orbits a matte white ball clockwise."
    generator = ProceduralVideoGenerator(config=config)
    generator.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "matte.mp4")
    checks = verify_output(path, prompt.replace("matte", "mirror"), 2)["checks"]
    assert checks["moving_reflection"]["status"] == "fail"


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs muxer")
def test_reflection_is_not_another_subject(config, tmp_path):
    prompt = "A red ball hits a blue ball with an impact sound. Fixed camera."
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    assert plan.preview()["studio"]
    generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "studio.mp4")
    assert generator.last_verification["status"] == "pass", generator.last_verification
