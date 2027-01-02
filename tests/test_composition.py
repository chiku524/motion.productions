"""Verify independent actor trajectories and contacts on the actual delivery."""
import shutil
import subprocess

import imageio.v2 as io
import numpy as np
import pytest

from src.analysis.verification import verify_output
from src.creation.plan import compile_scene_plan
from src.creation.scene_graph import sample_layer_at
from src.pipeline import generate_full_video
from src.procedural.generator import ProceduralVideoGenerator
from src.procedural.renderer import render_frame


@pytest.fixture
def config(tmp_path):
    return {"output": {"dir": str(tmp_path / "output"), "width": 320, "height": 192, "fps": 24},
            "render": {"engine": "procedural"}}


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("verb,span", [("Cut", ""), ("Dissolve", " over 0.5 seconds")])
def test_timed_color_edit(config, tmp_path, verb, span):
    config["registry_mappings"] = [
        dict(domain="color", name="Deep Ocean Blue", key="sea", r=14, g=70, b=121),
        dict(domain="color", name="Bright Ember", key="ember", r=240, g=48, b=18),
        dict(domain="sound", name="Glass Chime", key="s2.08-4-0-1-0"),
    ]
    prompt = (f"A solid Bright Ember frame. {verb} to solid Deep Ocean Blue at 0.75 seconds{span}. "
              "Sound named Glass Chime.")
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    assert not plan.warnings
    assert plan.preview()["actions"][0]["verb"] == verb.lower()
    colors = [b for b in plan.bindings if b["domain"] == "color"]
    assert [prompt[slice(*b["span"])] for b in colors] == ["Bright Ember", "Deep Ocean Blue"]
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "edit.mp4")
    result = generator.last_verification
    assert result["status"] == "pass", result
    assert result["checks"]["sound_window"]["status"] == "pass"
    timing = result["checks"]["color_edit_timing"]
    assert timing["status"] == "pass"
    if verb == "Cut":
        assert timing["observed"] == {"firstChangedFrame": 18, "lastUnfinishedFrame": 17}
    alternate = prompt.replace("Dissolve", "Cut").replace(span, "") if span else (
        prompt.replace("Cut", "Dissolve").replace("0.75 seconds", "0.75 seconds over 0.5 seconds"))
    for wrong in [prompt.replace("0.75", "0.5"), prompt.replace("Deep Ocean Blue", "green"), alternate]:
        checks = verify_output(path, wrong, 2, bindings=plan.bindings)["checks"]
        assert checks["color_edit"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("side,opposite", [("left", "right"), ("right", "left"), ("up", "down"), ("down", "up")])
def test_color_edit_wipe(config, tmp_path, side, opposite):
    config["registry_mappings"] = [
        dict(domain="color", name="Deep Ocean Blue", key="sea", r=14, g=70, b=121),
        dict(domain="sound", name="Glass Chime", key="s2.08-4-0-1-0")]
    prompt = (f"A solid red frame. Wipe {side} to solid Deep Ocean Blue at 0.37 seconds over 1.2 seconds. "
              "Sound named Glass Chime.")
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    assert not plan.warnings
    action, = plan.preview()["actions"]
    assert action["verb"] == "wipe" and action["direction"] == side
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "wipe.mp4")
    result = generator.last_verification
    assert result["status"] == "pass", result
    assert result["checks"]["wipe_fields"]["status"] == "pass"
    assert result["checks"]["sound_window"]["status"] == "pass"
    with io.get_reader(str(path)) as reader:
        middle = reader.get_data(24)
    for row, col in ((20, 20), (20, 300), (170, 20), (170, 300)):
        incoming = {"right": col < 160, "left": col > 160, "down": row < 96, "up": row > 96}
        expected = (14, 70, 121) if incoming[side] else (255, 0, 0)
        assert np.allclose(middle[row, col], expected, atol=8)
    reversed_edit = verify_output(path, prompt.replace(side, opposite), 2, bindings=plan.bindings)
    assert reversed_edit["checks"]["color_edit"]["status"] == "pass"
    assert reversed_edit["checks"]["wipe_fields"]["status"] == "fail"
    late = verify_output(path, prompt.replace("0.37", "0.41"), 2, bindings=plan.bindings)
    assert late["checks"]["color_edit_timing"]["status"] == "fail"
    blended = verify_output(path, prompt.replace(f"Wipe {side}", "Dissolve"), 2, bindings=plan.bindings)
    assert blended["checks"]["field_uniformity"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_color_edit_dissolve_timing_within_rgb_tolerance(config, tmp_path):
    config["registry_mappings"] = [
        dict(domain="color", name="Dark Ember", key="ember", r=215, g=0, b=0)]
    prompt = "A solid red frame. Dissolve to solid Dark Ember at 0.25 seconds over 1.5 seconds. No sound."
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "slow.mp4")
    assert generator.last_verification["status"] == "pass"
    for start in ("0.125", "0.375"):
        wrong = verify_output(path, prompt.replace("0.25", start), 2, bindings=plan.bindings)
        assert wrong["checks"]["color_edit"]["status"] == "pass"
        assert wrong["checks"]["color_edit_timing"]["status"] == "fail"
        assert wrong["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps", [12, 24, 30, 60])
def test_color_sequence_with_returning_alias(config, tmp_path, fps):
    config["output"].update(fps=fps, width=160, height=96)
    config["registry_mappings"] = [
        dict(domain="color", name="Bright Ember", key="ember", r=240, g=48, b=18),
        dict(domain="color", name="Deep Ocean Blue", key="sea", r=14, g=70, b=121),
        dict(domain="sound", name="Glass Chime", key="s2.08-4-0-1-0"),
    ]
    prompt = ("A solid Bright Ember frame. Dissolve to solid Deep Ocean Blue at 0.25s over 0.5s. "
              "Cut to solid green at 1s. Dissolve to solid Bright Ember at 1.25s over 0.5s. Sound named Glass Chime.")
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=42)
    assert not plan.warnings
    assert [action["verb"] for action in plan.preview()["actions"]] == ["dissolve", "cut", "dissolve"]
    labels = [prompt[slice(*b["span"])] for b in plan.bindings if b["domain"] == "color"]
    assert labels == ["Bright Ember", "Deep Ocean Blue", "green", "Bright Ember"]
    path = generate_full_video(prompt, 2, generator=generator, config=config, seed=42, output_path=tmp_path / "edits.mp4")
    report = generator.last_verification
    assert report["status"] == "pass", report
    timing = report["checks"]["color_sequence_timing"]["observed"]
    assert len(timing) == 3 and timing[1]["firstChangedFrame"] == fps
    for old, new in [("at 1s", "at 0.85s"), ("at 1.25s", "at 1.4s")]:
        checks = verify_output(path, prompt.replace(old, new), 2, bindings=plan.bindings[::-1])["checks"]
        assert checks["color_sequence_timing"]["status"] == checks["color_sequence"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_six_cuts_and_unobservable_intermediate_hold(config, tmp_path):
    prompt = "A solid red frame." + "".join(
        f" Cut to solid {color} at {i*.25}s." for i, color in enumerate(["blue", "red"]*3, 1))
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    assert len(plan.preview()["actions"]) == 6
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "cuts.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    unseen = prompt.replace("at 0.25s", "at 0.499s")
    assert verify_output(path, unseen, 2)["checks"]["color_sequence"]["status"] == "unsupported"
    invalid = compile_scene_plan(prompt + " Cut to solid blue at 1.75s.", 2, config=config)
    assert invalid.warnings and not invalid.spec.instance.get("color_sequence")


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("middle", ["Cut", "Dissolve", "Wipe left"])
def test_color_sequence_wipe_order(config, tmp_path, middle):
    span = "" if middle == "Cut" else " over 0.25s"
    prompt = ("A solid red frame. Wipe right to solid blue at 0.25s over 0.5s. "
              f"{middle} to solid green at 0.875s{span}. "
              "Wipe up to solid red at 1.25s over 0.5s. No sound.")
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    assert not plan.warnings
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "mixed.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["wipe_fields"]["status"] == "pass"
    for old, new in [("right", "left"), ("up", "down")]:
        checks = verify_output(path, prompt.replace(old, new), 2, bindings=plan.bindings)["checks"]
        assert checks["color_sequence"]["status"] == checks["color_sequence_timing"]["status"] == "pass"
        assert checks["wipe_fields"]["status"] == "fail"
    for old, new, key in [("Wipe up", "Dissolve", "field_uniformity"), ("1.25s", "1.375s", "color_sequence_timing")]:
        checks = verify_output(path, prompt.replace(old, new), 2, bindings=plan.bindings)["checks"]
        assert checks[key]["status"] == "fail"


@pytest.mark.parametrize("last", ["Cut to solid unknown at 1s", "Cut to solid blue at 1s",
                                  "Cut to solid red at 0.6s", "Wipe up to solid green at 1s over 0s",
                                  "Dissolve to solid green at 1s"])
def test_bad_sequence_does_not_commit_partial_edits(config, last):
    prompt = f"A solid red frame. Dissolve to solid blue at 0.25s over 0.5s. {last}."
    plan = compile_scene_plan(prompt, 2, config=config)
    assert plan.warnings and not plan.spec.instance.get("color_sequence")
    assert not any(b["domain"] == "transition" for b in plan.bindings)


@pytest.mark.parametrize("edit", ["Cut to solid red at 1s", "Cut to solid blue at 2s",
                                  "Dissolve to solid green at 1s", "Wipe right to solid blue at 1s",
                                  "Cut to solid Unknown Shade at 1s"])
def test_invalid_color_edit(config, edit):
    plan = compile_scene_plan(f"A solid red frame. {edit}.", 2, config=config)
    assert plan.warnings
    assert not plan.spec.instance.get("color_edit")


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_color_edit_rejects_a_split_frame_with_matching_mean(tmp_path):
    import subprocess
    import imageio_ffmpeg

    path = tmp_path / "split.mp4"
    values = np.clip((np.arange(48)-12)/24, 0, 1)
    frames = np.zeros((48, 96, 160, 3), dtype=np.uint8)
    frames[..., 0] = np.rint(255*(1-values[:, None, None]))
    frames[..., 2] = np.rint(255*values[:, None, None])
    frames[24, :, :80] = (255, 0, 0)
    frames[24, :, 80:] = (0, 0, 255)
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "160x96", "-r", "24", "-i", "-", "-f", "lavfi", "-i", "anullsrc=d=2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)],
                   input=frames.tobytes(), check=True)
    prompt = "A solid red frame. Dissolve to solid blue at 0.5 seconds over 1 second."
    checks = verify_output(path, prompt, 2)["checks"]
    assert checks["color_edit"]["status"] == "pass"
    assert checks["field_uniformity"]["status"] == "fail"


def test_independent_identity_and_explicit_boundary(config):
    prompt = "A red ball moves right, then at 1.5 seconds a blue ball moves right."
    plan = compile_scene_plan(prompt, 3.5, config=config, seed=42)
    first, second = plan.spec.scene_layers
    assert plan.preview()["actions"][1]["start"] == 1.5
    assert first["id"] != second["id"]
    assert first["color"] == [255, 0, 0] and second["color"] == [0, 0, 255]
    assert sample_layer_at(first, 1.5)["x"] == sample_layer_at(first, 3)["x"]
    assert sample_layer_at(second, .1)["x"] == sample_layer_at(second, 1.5)["x"]
    assert sample_layer_at(second, 3)["x"] > .6
    assert plan.spec.text_overlay is None


def test_sequential_delivery_and_concurrent_tracks(config, tmp_path):
    gen = ProceduralVideoGenerator(config=config)
    prompt = "A red ball moves right, then a blue ball moves left."
    gen.prepare(prompt, 2, seed=10)
    frames = np.asarray(io.mimread(gen.generate_clip(prompt, tmp_path / "pair.mp4", 2), format="ffmpeg"), dtype=int)
    for channel, early in [(0, True), (2, False)]:
        mask = frames[..., channel] > frames[..., 2-channel] + 40
        x = np.array([np.where(frame)[1].mean() for frame in mask])
        assert len(x) == 48
        if early:
            assert x[23] - x[0] > 180 and np.ptp(x[24:]) < 2
        else:
            assert x[24] - x[-1] > 180 and np.ptp(x[:24]) < 2
    group = compile_scene_plan("A red ball and a blue cube move left.", 2, config=config)
    assert len(group.preview()["actions"]) == 2
    assert all(sample_layer_at(layer, 0)["x"] - sample_layer_at(layer, 2)["x"] > .6
               for layer in group.spec.scene_layers)


@pytest.mark.parametrize("rel,channel", [("behind", 2), ("in front of", 0)])
def test_occlusion_order(config, rel, channel):
    plan = compile_scene_plan(f"A red ball passes {rel} a blue ball.", 2, config=config)
    frame = render_frame(plan.spec, 1, 320, 192, duration_seconds=2)
    pixel = frame[106, 160].astype(int)
    assert pixel[channel] > pixel[2-channel] + 40


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("action", ["ball passes behind a blue cube", "cube passes in front of a blue ball"])
def test_timed_crossing_requires_measured_alignment(config, tmp_path, engine, action):
    prompt = f"A red {action} at 0.75 seconds. Fixed camera."
    config["render"].update(engine=engine, upgrade_resolution=False)
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    assert plan.spec.instance["actions"][0]["crossing"] == .75
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "timed.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    timing = report["checks"]["crossing_timing"]
    assert timing["expected"] == 18
    assert timing["observed"]["alignmentFrames"] == pytest.approx([18, 18], abs=1)
    wrong = verify_output(path, prompt.replace("0.75 seconds", "1.25s"), 2)
    assert wrong["checks"]["occlusion"]["status"] == "pass"
    assert wrong["checks"]["crossing_timing"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("route", ["right to left", "left to right", "top to bottom", "bottom to top"])
def test_directed_pass_checks_axis_depth_and_time(config, tmp_path, engine, route):
    prompt = f"A red ball passes behind a blue cube from {route} at 0.75 seconds. Fixed camera."
    config["render"].update(engine=engine, upgrade_resolution=False)
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    assert plan.spec.instance["actions"][0]["direction"] == route
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "pass.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["crossing_timing"]["observed"]["alignmentFrames"] == pytest.approx([18, 18], abs=1)
    opposite = " to ".join(route.split(" to ")[::-1])
    for old, new, key in [(route, opposite, "crossing_direction"), ("behind", "in front of", "occlusion"),
                          ("0.75", "1.25", "crossing_timing")]:
        wrong = verify_output(path, prompt.replace(old, new), 2, bindings=plan.bindings)
        assert wrong["checks"][key]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_vertical_box_pass_uses_visible_foreground(config, tmp_path):
    prompt = "A red cube passes in front of a blue cube from bottom to top at 0.75 seconds. Fixed camera."
    config["render"].update(engine="photoreal", upgrade_resolution=False)
    config["output"].update(width=256, height=144)
    gen = ProceduralVideoGenerator(config=config)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "boxes.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    wrong = verify_output(path, prompt.replace("0.75", "1.25"), 2)
    assert wrong["checks"]["crossing_timing"]["status"] == "fail"
    sideways = verify_output(path, prompt.replace("bottom to top", "left to right"), 2)
    assert sideways["checks"]["crossing_direction"]["status"] == "fail"


def test_invalid_pass_route_warns(config):
    plan = compile_scene_plan("A red ball passes behind a blue ball from left to top.", 2, config=config)
    assert any("opposite edges" in warning for warning in plan.warnings)


@pytest.mark.parametrize("time", ["0s", "-1s", "2 seconds", "0.4 minutes"])
def test_invalid_crossing_times(config, time):
    plan = compile_scene_plan(f"A red ball passes behind a blue ball at {time}.", 2, config=config)
    assert any("crossing time" in warning.lower() for warning in plan.warnings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("direction,gap", [("left", 30), ("right", 16), ("up", 32), ("down", 48)])
def test_following_roles_and_gap(config, tmp_path, engine, direction, gap):
    config["render"].update(engine=engine, upgrade_resolution=False)
    heading = direction if direction in ("up", "down") else f"to the {direction}"
    prompt = f"A red ball follows a blue cube {heading} with centers {gap}% apart. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    assert plan.spec.instance["actions"][0]["separation"] == gap/100
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "follow.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["follow_motion"]["expected"] == direction
    position = {"left": "right of", "right": "left of", "up": "below", "down": "above"}[direction]
    static = verify_output(path, f"A red ball {position} a blue cube.", 2)
    assert static["checks"]["relative_position"]["status"] == "pass"
    assert static["checks"]["position_hold"]["status"] == "fail"
    opposite = {"left": "right", "right": "left", "up": "down", "down": "up"}[direction]
    for edit, key in [
        (prompt.replace(direction, opposite), "follow_motion"),
        (prompt.replace(f"{gap}%", "22%"), "follow_spacing"),
        (prompt.replace("red ball follows a blue cube", "blue cube follows a red ball"), "follow_order"),
    ]:
        assert verify_output(path, edit, 2)["checks"][key]["status"] == "fail"


@pytest.mark.parametrize("gap", [0, 15, 51])
def test_following_spacing_bounds(config, gap):
    prompt = f"A blue cube follows a red ball with centres {gap}% apart."
    assert any("centers" in w for w in compile_scene_plan(prompt, 2, config=config).warnings)


@pytest.mark.parametrize("gap", [31, 49])
def test_vertical_following_spacing_bounds(config, gap):
    prompt = f"A blue cube follows a red ball down with centres {gap}% apart."
    assert any("frame height" in w for w in compile_scene_plan(prompt, 2, config=config).warnings)


def test_vertical_following_does_not_apply_horizontal_size_track(config):
    prompt = "A blue cube follows a red ball up. Diameter 16% of frame width. Width 16% of frame width."
    plan = compile_scene_plan(prompt, 2, config=config)
    assert {b["key"] for b in plan.bindings if b["domain"] == "geometry"} == {"diameter", "width"}
    assert plan.spec.instance["actions"][0]["separation"] == .36
    for layer in plan.spec.scene_layers:
        first, last = layer["keyframes"][0], layer["keyframes"][-1]
        assert first["x"] == last["x"] == .5 and first["y"] > last["y"]


def test_following_rejects_midpoint_jump_and_spacing_drift():
    from src.analysis.verification import _following

    def check_tracks(first, second):
        checks = {}

        def record(key, ok, *args):
            checks[key] = ok

        def point(x):
            return (x, .5, (0, 0, 32, 32))

        paired = [([point(a), point(b)], 320) for a, b in zip(first, second)]
        _following(paired, 48, {"heading": None}, record)
        return checks

    follower = np.linspace(.12, .64, 48)
    assert all(check_tracks(follower, follower+.22).values())
    drift = .06*np.sin(np.linspace(0, np.pi, 48))
    assert not check_tracks(follower, follower+.22+drift)["follow_spacing"]
    jump = np.repeat([.12, .64], 24)
    assert not check_tracks(jump, jump+.22)["follow_motion"]


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("relation,opposite", [("above", "below"), ("to the right of", "to the left of")])
def test_pair_placement(config, tmp_path, engine, relation, opposite):
    config["render"].update(engine=engine, upgrade_resolution=False)
    config["registry_mappings"] = [dict(domain="color", key="leaf", name="Emerald Leaf", r=10, g=194, b=25)]
    prompt = f"A red ball is {relation} an Emerald Leaf cube with centers 40% apart. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    assert plan.spec.instance["actions"][0]["separation"] == .4
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "placement.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    for old, new, check in [(relation, opposite, "relative_position"), ("40%", "55%", "position_spacing"),
                            ("cube", "ball", "two_subjects")]:
        result = verify_output(path, prompt.replace(old, new), 2, bindings=plan.bindings)
        assert result["checks"][check]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("first,second", [("cube", "ball"), ("ball", "cube")])
@pytest.mark.parametrize("following", [True, False])
def test_mixed_placement_dimensions(config, tmp_path, engine, first, second, following):
    config["render"].update(engine=engine, upgrade_resolution=False)
    config["registry_mappings"] = [dict(domain="color", key="leaf", name="Emerald Leaf", r=10, g=194, b=25)]
    relation = "follows" if following else "right of"
    heading = " to the left" if following else ""
    prompt = (f"A red {first} {relation} an Emerald Leaf {second}{heading} with centers 40% apart. "
              "Diameter 12% of frame width. Width 23% of frame width. Fixed camera.")
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    if following:
        for layer in plan.spec.scene_layers:
            assert all(.13 <= frame["x"] <= .87 for frame in layer["keyframes"])
    subjects = {layer["kind"]: layer["id"] for layer in plan.spec.scene_layers}
    assert {b["key"]: b["subject"] for b in plan.bindings if b["domain"] == "geometry"} == {
        "diameter": subjects["circle"], "width": subjects["rect"]}
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "pair.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    for size, key, unchanged in [("12%", "diameter", "box_width"), ("23%", "box_width", "diameter")]:
        checks = verify_output(path, prompt.replace(size, "17%"), 2, bindings=plan.bindings)["checks"]
        assert checks[key]["status"] == "fail"
        assert checks[unchanged]["status"] == "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("subjects", ["red ball above a green cube", "green cube below a red ball",
                                      "green cube follows a red ball down", "red ball follows a green cube up"])
def test_vertical_pair_dimensions(config, tmp_path, engine, subjects):
    config["render"].update(engine=engine, upgrade_resolution=False)
    prompt = (f"A {subjects} with centers 40% apart. Diameter 12% of frame width. "
              "Width 18% of frame width. Fixed camera.")
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    assert plan.spec.render_engine == engine
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "pair.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    for size, key, unchanged in [("12%", "diameter", "box_width"), ("18%", "box_width", "diameter")]:
        checks = verify_output(path, prompt.replace(size, "15%"), 2, bindings=plan.bindings)["checks"]
        assert checks[key]["status"] == "fail"
        assert checks[unchanged]["status"] == "pass"


@pytest.mark.parametrize("relation,gap,size,width", [
    ("above", 30, 16, 320), ("below", 60, 22, 320),
    ("follows", 48, 20, 320), ("above", 40, 16, 512),
])
def test_vertical_dimensions_require_spacing_and_frame_clearance(config, relation, gap, size, width):
    config["output"]["width"] = width
    heading = " up" if relation == "follows" else ""
    prompt = (f"A red ball {relation} a green cube{heading} with centers {gap}% apart. "
              f"Diameter {size}% of frame width. Width {size}% of frame width.")
    plan = compile_scene_plan(prompt, 2, config=config)
    assert any("vertical pair sizes" in w for w in plan.warnings)
    assert not any(b["domain"] == "geometry" for b in plan.bindings)


def test_sized_following_needs_clearance(config):
    prompt = "A blue cube follows a red ball. Diameter 20% of frame width. Width 20% of frame width."
    plan = compile_scene_plan(prompt, 2, config=config)
    assert any("between the ball and box edges" in w for w in plan.warnings)
    assert not any(b["domain"] == "geometry" for b in plan.bindings)


@pytest.mark.parametrize("gap,width", [(20, 22), (50, 27)])
def test_mixed_placement_dimensions_rejected_together(config, gap, width):
    prompt = (f"A red ball left of a blue cube with centers {gap}% apart. "
              f"Diameter 20% of frame width. Width {width}% of frame width.")
    plan = compile_scene_plan(prompt, 2, config=config)
    assert plan.warnings
    assert not any(b["domain"] == "geometry" for b in plan.bindings)


@pytest.mark.parametrize("relation,gap", [("above", 29), ("below", 61), ("left of", 19), ("right of", 71)])
def test_placement_spacing_bounds(config, relation, gap):
    prompt = f"A red cube {relation} a blue ball with centres {gap}% apart."
    assert any("Placement centers" in w for w in compile_scene_plan(prompt, 2, config=config).warnings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("motion,diameter", [("", 10), (" moves right", 20), (" moves left", 26)])
def test_ball_diameter(config, tmp_path, engine, motion, diameter):
    config["render"].update(engine=engine, upgrade_resolution=False)
    config["registry_mappings"] = [dict(domain="color", key="leaf", name="Emerald Leaf", r=10, g=194, b=25)]
    prompt = f"An Emerald Leaf ball{motion}. Diameter {diameter}% of frame width. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    assert plan.preview()["subjects"][0]["width_radius"] == diameter/200
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "sized.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["diameter"]["expected"] == diameter/100
    wrong = verify_output(path, prompt.replace(f"{diameter}%", "15%"), 2, bindings=plan.bindings)
    assert wrong["checks"]["diameter"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("diameter", [10, 26])
def test_sized_bounce(config, tmp_path, engine, diameter):
    config["output"].update(width=256, height=144)
    config["render"].update(engine=engine, upgrade_resolution=False)
    config["registry_mappings"] = [dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18)]
    brief = ("Private Ember ball bounces three times to the right at 0.375s, 1s, and 1.625s "
             "with progressively quieter impact sounds.")
    prompt = "A glossy " + brief + " Warm light from the right." if engine == "photoreal" else "A " + brief
    prompt += f" Diameter {diameter}% of frame width. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=8)
    assert not plan.warnings
    layer, = plan.spec.scene_layers
    assert layer["width_radius"] == diameter/200
    margin = diameter/200 * 256/144 + .015
    assert all(k["scale"] == 1 and margin-1e-9 <= k["y"] <= 1-margin+1e-9 for k in layer["keyframes"])
    assert any(b.get("contactTimes") == [.375, 1, 1.625] for b in plan.bindings)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=8, output_path=tmp_path / "size.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["diameter"]["expected"] == diameter/100
    wrong = verify_output(path, prompt.replace(f"{diameter}%", "18%"), 2, bindings=plan.bindings)
    assert wrong["checks"]["diameter"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine,weather", [("photoreal", "rain"), ("procedural", "rain"),
                                             ("photoreal", "snow"), ("procedural", "snow")])
def test_weather_bounce_impact_timeline(config, tmp_path, engine, weather):
    config["output"].update(width=256, height=144)
    config["render"].update(engine=engine, upgrade_resolution=False)
    config["registry_mappings"] = [
        dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18),
        dict(domain="semantic", key="vale", target="setting", name="Private Vale", value=weather)]
    brief = ("Private Ember ball bounces twice to the left at 0.5s and 1.5s in the Private Vale "
             "with progressively quieter impact sounds.")
    prompt = "A glossy " + brief + " Warm light from the right." if engine == "photoreal" else "A " + brief
    prompt += " Diameter 18% of frame width. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=8)
    assert not plan.warnings
    assert plan.spec.setting == weather
    assert [(e["kind"], e["t_sec"]) for e in plan.spec.sfx_events] == [("bounce", .5), ("bounce", 1.5)]
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=8, output_path=tmp_path / "wet.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    for k in ("fixed_background", "bounce_timing", "impact_sync", "decreasing_energy", "diameter", "falling_" + weather):
        assert report["checks"][k]["status"] == "pass"
    other = "snow" if weather == "rain" else "rain"
    wrong = verify_output(path, prompt.replace("Private Vale", other), 2, bindings=plan.bindings)
    assert wrong["checks"]["falling_" + other]["status"] == "fail"


def test_sized_bounce_needs_vertical_space(config):
    config["output"].update(width=432, height=144)
    plan = compile_scene_plan("A red ball bounces twice. Diameter 26% of frame width.", 2, config=config)
    assert any("30% of frame height" in w for w in plan.warnings)
    assert not any(b["domain"] == "geometry" for b in plan.bindings)


@pytest.mark.parametrize("color", [(155, 80, 80), (10, 50, 10), (0, 0, 0)])
def test_ball_spans_stop_at_floor_or_gap(color):
    from src.analysis.verification import _ball_spans

    frame = np.zeros((100, 100, 3), dtype=np.int16)
    frame[10:70, 15:81] = (60, 10, 10)
    frame[70:74, 40:56] = (50, 10, 10)
    frame[72, 40:56] = color
    assert _ball_spans(frame, np.array([1, 0, 0]), (15, 10, 66, 60)) == (66, 62)


@pytest.mark.parametrize("request_size", ["9%", "27%", "15% of frame width. Diameter 25%"])
def test_invalid_ball_diameter(config, request_size):
    plan = compile_scene_plan(f"A blue ball. Diameter {request_size} of frame width.", 2, config=config)
    assert any("one diameter" in w for w in plan.warnings)
    assert not any(b["domain"] == "geometry" for b in plan.bindings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("motion,width", [("", 10), (" moves left", 20), (" moves right", 26)])
def test_projected_box_width(config, tmp_path, engine, motion, width):
    config["render"].update(engine=engine, upgrade_resolution=False)
    config["registry_mappings"] = [dict(domain="color", key="leaf", name="Emerald Leaf", r=10, g=194, b=25)]
    prompt = f"An Emerald Leaf cube{motion}. Width {width}% of frame width. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    size, = [b for b in plan.bindings if b["domain"] == "geometry"]
    assert size["key"] == "width" and size["fraction"] == width/100
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "cube.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    assert gen.last_verification["checks"]["box_width"]["expected"] == width/100
    wrong = verify_output(path, prompt.replace(f"{width}%", "15%"), 2, bindings=plan.bindings)
    assert wrong["checks"]["box_width"]["status"] == "fail"


@pytest.mark.parametrize("brief", [
    "A red cube. Width 32% of frame width.",
    "A blue ball. Width 20% of frame width.",
    "A red cube. Width 20% of frame width. Diameter 22% of frame width.",
    "A red cube above a blue ball. Width 20% of frame width.",
])
def test_box_width_requires_one_box_and_valid_size(config, brief):
    plan = compile_scene_plan(brief, 2, config=config)
    assert any("width" in w for w in plan.warnings)
    assert not any(b["domain"] == "geometry" for b in plan.bindings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("relation,inverse", [("behind", "in front of"), ("in front of", "behind")])
def test_decoded_occlusion_order(config, tmp_path, relation, inverse):
    prompt = f"A red ball passes {relation} a blue ball."
    gen = ProceduralVideoGenerator(config=config)
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "overlap.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report["checks"]
    reversed_depth = verify_output(path, prompt.replace(relation, inverse), 2)
    assert reversed_depth["checks"]["occlusion"]["status"] == "fail"
    swapped = verify_output(path, f"A blue ball passes {inverse} a red ball.", 2)
    assert swapped["checks"]["changes_sides"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
def test_three_ball_chain_transfers_motion_and_both_impacts(config, tmp_path, engine):
    config["render"].update(engine=engine, upgrade_resolution=False)
    config["registry_mappings"] = [dict(domain="color", key="leaf", name="Emerald Leaf", r=10, g=194, b=25)]
    prompt = "A red ball hits an Emerald Leaf ball, which then hits a blue ball with impact sounds. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "chain.mp4")
    actions = plan.spec.instance["actions"]
    assert [(a["subject"], a["object"]) for a in actions] == [("actor0", "actor1"), ("actor1", "actor2")]
    assert [e["t_sec"] for e in plan.spec.sfx_events] == pytest.approx([2/3, 4/3])
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["three_subjects"]["observed"] == 48
    assert report["contactFrames"] == pytest.approx([16, 32], abs=1)
    assert len(report["onsetSeconds"]) == 2
    wrong = prompt.replace("red", "blue", 1).replace("a blue ball", "a red ball")
    assert verify_output(path, wrong, 2, bindings=plan.bindings)["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("action,times,targets", [
    ("hits a blue ball at 0.75s", [.75], [18]),
    ("hits a green ball at 0.5s, which then hits a blue ball at 1.4 seconds", [.5, 1.4], [12, 34]),
    ("strikes a green ball, which hits a blue ball at 1.25s", [.625, 1.25], [None, 30]),
])
def test_contact_timing(config, tmp_path, engine, action, times, targets):
    config["render"].update(engine=engine, upgrade_resolution=False)
    prompt = f"A red ball {action} with impact sounds. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    assert [e["t_sec"] for e in plan.spec.sfx_events] == pytest.approx(times)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "timed.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["contact_timing"]["expected"] == targets
    assert report["contactFrames"] == pytest.approx([round(t*24) for t in times], abs=1)
    shifted = prompt.replace(f"at {times[-1]}", f"at {times[-1] + .25}")
    checks = verify_output(path, shifted, 2)["checks"]
    assert checks["contact_timing"]["status"] == "fail"
    assert checks["impact_sync"]["status"] == "pass"


@pytest.mark.parametrize("second", [0, .5, .75, 2, 3])
def test_invalid_contact_times(config, second):
    prompt = f"A red ball hits a green ball at 0.75s, which hits a blue ball at {second}s."
    plan = compile_scene_plan(prompt, 2, config=config)
    assert any("Contact times" in warning for warning in plan.warnings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
def test_named_collision_chain_uses_action_order(config, tmp_path, engine):
    config["render"].update(engine=engine, upgrade_resolution=False)
    prompt = ('A yellow ball named "Dot", a green ball named "Kit", a red ball named "Pip" and '
              'a blue ball named "Sky". "Pip" hits "Kit", which then hits "Sky", which then hits '
              '"Dot" with impact sounds. Fixed camera.')
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "chain.mp4")
    assert [(a["subject"], a["object"]) for a in plan.spec.instance["actions"]] == [
        ("actor2", "actor1"), ("actor1", "actor3"), ("actor3", "actor0")]
    result = gen.last_verification
    assert result["status"] == "pass", result
    assert result["contactFrames"] == pytest.approx([12, 24, 36], abs=1)
    assert result["checks"]["group_visibility"]["observed"] == 48
    wrong = prompt.replace('"Pip" hits "Kit"', '"Kit" hits "Pip"')
    assert verify_output(path, wrong, 2, bindings=plan.bindings)["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("count,width,height,fps", [(5, 320, 192, 30), (6, 256, 144, 48), (6, 256, 144, 60)])
def test_small_contacts_survive_compressed_rims_and_center_jitter(config, tmp_path, count, width, height, fps):
    config["output"].update(width=width, height=height, fps=fps)
    config["render"]["upgrade_resolution"] = False
    prompt = ("A red ball hits a green ball, which then hits a blue ball, "
              "which then hits a yellow ball, which then hits a cyan ball")
    if count == 6:
        prompt += ", which then hits a magenta ball"
    prompt += " with impact sounds. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "small.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["group_visibility"]["observed"] == 2*fps
    assert report["contactFrames"] == [round(2*fps*i/count) for i in range(1, count)]
    swapped = prompt.replace("red", "blue").replace("a blue ball", "a red ball")
    assert verify_output(path, swapped, 2, bindings=plan.bindings)["status"] == "fail"


def test_contact_retry_requires_a_filled_disk_and_direct_neighbors():
    from src.analysis.verification import _confirmed_contacts, _contact_disk

    frame = np.zeros((144, 256, 3), dtype=np.uint8)
    y, x = np.indices(frame.shape[:2])
    distance = np.hypot(x-90, y-72)
    disk = distance < 15
    frame[disk] = (210, 20, 20)
    near = (120/256, .5, (105, 57, 30, 30))
    far = (180/256, .5, (165, 57, 30, 30))
    pixels = np.nonzero(disk)[::-1]
    point = _contact_disk(frame, pixels, [near])
    assert point
    assert not _contact_disk(frame, pixels, [far])
    for mask in (disk & (distance >= 8), np.maximum(abs(x-90), abs(y-72)) < 15, distance < 0):
        assert not _contact_disk(frame, np.nonzero(mask)[::-1], [near])

    def tracks(last):
        return [([obj, near], 256) for obj in (point, point, last)]

    assert len(_confirmed_contacts(tracks(point), {(1, 0)})) == 3
    assert len(_confirmed_contacts(tracks(far), {(1, 0)})) == 2
    assert len(_confirmed_contacts(tracks(None), {(1, 0)})) == 1
    assert len(_confirmed_contacts(tracks(point), {(0, 0), (1, 0)})) == 1


def test_pair_transfer_rejects_teleport_and_speed_loss():
    from src.analysis.verification import _chain_contacts

    for change in ("smooth", "jump", "slow"):
        pairs = []
        for t in range(48):
            x = .14 if change == "jump" and t < 24 else .14 + .012*min(t, 24)
            y = .55 + (.006 if change == "slow" else .012)*max(0, t-24)
            pairs.append(([(cx, .5, (0, 0, 120, 120)) for cx in (x, y)], 1000))
        results = {}

        def record(key, status, *args):
            results[key] = bool(status)

        assert _chain_contacts(pairs, 48, record, 2) == [24]
        assert results["contact"]
        assert results["motion_transfer"] == (change == "smooth")


def test_chain_contacts_use_centers_and_reject_jumps_and_early_departures():
    from src.analysis.verification import _chain_contacts

    for change in ("none", "jump", "early"):
        pairs = []
        for t in range(60):
            x = [.1 + .3*i + .01*np.clip(t-20*i, 0, 20) for i in range(3)]
            if change == "jump" and 0 < t < 10:
                x[0] = .1
            if change == "early" and t == 15:
                x[2] += .05
            size = 130 if t == 41 else 100
            pairs.append(([(u, .5, (0, 0, size, size)) for u in x], 1000))
        results = {}

        def record(key, status, *args):
            results[key] = bool(status)

        assert _chain_contacts(pairs, 60, record) == [20, 40]
        assert results["contact"]
        assert results["motion_transfer"] == (change == "none")


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_collision_transfers_motion_with_decoded_impact(config, tmp_path):
    gen = ProceduralVideoGenerator(config=config)
    prompt = "A red ball hits a blue ball with an impact sound. Fixed camera."
    plan = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "hit.mp4")
    assert len(plan.spec.sfx_events) == 1
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert abs(report["contactFrames"][0] / 24 - report["onsetSeconds"][0]) <= 1/24
    inverse = verify_output(path, "A blue ball hits a red ball.", 2)
    assert inverse["checks"]["motion_transfer"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("prompt", [
    'A blue cube named "Dot" and a red ball called "Pip". "Pip" moves right while "Dot" slides left.',
    "A red cube moves right, then at 0.6 seconds a blue ball moves left.",
    "A red ball passes behind a blue cube.",
    "A red ball passes in front of a blue cube.",
    "A red cube passes behind a blue ball.",
    "A red cube passes in front of a blue ball.",
    "A red cube orbits a blue ball clockwise.",
])
def test_decoded_pair_geometry(config, tmp_path, prompt, engine):
    config["render"].update(engine=engine, upgrade_resolution=False)
    gen = ProceduralVideoGenerator(config=config)
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "mixed.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    if "passes" in prompt:
        inverse = "behind" if "in front of" in prompt else "in front of"
        opposite = prompt.replace("in front of", inverse).replace("behind", inverse)
        assert verify_output(path, opposite, 2)["checks"]["occlusion"]["status"] == "fail"
    for shape, wrong in [("cube", "ball"), ("ball", "cube")]:
        result = verify_output(path, prompt.replace(shape, wrong), 2)
        assert result["status"] == "fail", result


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("link", ["then", "then at 0.6 seconds", "while"])
def test_verify_two_motion_windows_from_media(config, tmp_path, link):
    gen = ProceduralVideoGenerator(config=config)
    prompt = f"A red ball moves right, {link} a blue ball moves left."
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "tracks.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report["checks"]
    if link == "while":
        indistinct = verify_output(path, prompt.replace("red", "navy"), 2)
        assert indistinct["checks"]["indistinct_subjects"]["status"] == "unsupported"
        assert indistinct["status"] == "unsupported"
    wrong = verify_output(path, prompt.replace("right", "left"), 2)
    assert wrong["checks"]["direction_1"]["status"] == "fail"
    for alternative in ("while", "then", "then at 0.6 seconds"):
        if link != alternative:
            result = verify_output(path, prompt.replace(link, alternative), 2)
            assert result["checks"]["motion_timing"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
def test_verify_returning_named_actors(config, tmp_path, engine):
    config["render"]["engine"] = engine
    prompt = ('A red cube named "Pip" and a blue ball called "Dot". '
              '"Dot" moves left, then at 0.45s "Pip" moves right, then "dot" slides right, '
              'then at 1.6s "Pip" moves left. Fixed camera.')
    gen = ProceduralVideoGenerator(config=config)
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "beats.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["motion_timing"]["expected"]["handoffFrames"] == [10.8, 24., 38.4]
    for old, new, key in [('slides right', 'slides left', 'direction_2'),
                          ('0.45s', '0.7s', 'motion_timing'),
                          ('"dot" slides', '"Pip" slides', 'motion_timing')]:
        assert verify_output(path, prompt.replace(old, new), 2)["checks"][key]["status"] == "fail"
    for other in [prompt.replace("blue", "red"), prompt.replace("0.45s", "0.05s"),
                  prompt.replace('"dot"', '"unknown"')]:
        assert verify_output(path, other, 2)["status"] != "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine,prompt,key", [
    ("procedural", "A red cube slides up. Fixed camera.", "direction"),
    ("photoreal", "A blue ball moves up.", "direction"),
    ("procedural", "A red ball moves up, then at 0.7s a blue cube slides down.", "direction_1"),
    ("photoreal", "A blue cube slides down while a red ball moves up.", "direction_2"),
    ("procedural", 'A red ball named "Pip" and a blue cube named "Dot". '
     '"Pip" moves down, then "Dot" slides up, then "Pip" moves right, then "Dot" moves left.', "direction_2"),
])
def test_vertical_motion_from_decoded_axes(config, tmp_path, engine, prompt, key):
    config["render"]["engine"] = engine
    gen = ProceduralVideoGenerator(config=config)
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "vertical.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    if key == "direction":
        assert report["checks"][key]["observed"] == pytest.approx(-.6, abs=.03)
    else:
        assert report["checks"]["motion_timing"]["status"] == "pass"
    assert verify_output(path, prompt.replace("up", "right"), 2)["status"] == "fail"
    assert verify_output(path, prompt.replace("up", "down"), 2)["checks"][key]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_three_named_subjects_in_studio(config, tmp_path):
    config["render"]["engine"] = "photoreal"
    prompt = ('A red ball named "Pip", a green cube called "Dot", and a blue ball named "Kit". '
              '"Kit" moves right, then at 0.4s "Pip" moves left, then "Dot" slides right, '
              'then "Kit" moves left. Fixed camera.')
    gen = ProceduralVideoGenerator(config=config)
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "trio.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["group_visibility"]["observed"] == 48
    assert report["checks"]["direction_3"]["expected"] == ["right", "left"]
    for old, new, key in [('0.4s', '0.7s', 'motion_timing'), ('blue ball', 'blue cube', 'group_visibility'),
                          ('"Kit" moves left', '"Kit" moves right', 'direction_3')]:
        assert verify_output(path, prompt.replace(old, new), 2)["checks"][key]["status"] == "fail"
    for old, new in [('blue', 'green'), ('"Kit"', '"Dot"'), ('"Dot" slides', '"Kit" slides')]:
        assert verify_output(path, prompt.replace(old, new), 2)["status"] != "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
def test_six_named_roles_share_three_colors(config, tmp_path, engine):
    config["render"]["engine"] = engine
    config["output"]["width"] = 480
    prompt = ('A red ball named "Pip", a green cube named "Dot", a blue ball named "Sky", '
              'a red cube named "Kit", a green ball named "Ray" and a blue cube named "Jay". '
              '"Kit" moves down while "Pip" moves up, then "Dot" moves down while "Ray" moves up, '
              'then "Sky" moves down while "Jay" moves up. Fixed camera.')
    gen = ProceduralVideoGenerator(config=config)
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "six.mp4")
    result = gen.last_verification
    assert result["status"] == "pass", result
    assert result["checks"]["group_visibility"]["observed"] == 48
    assert result["checks"]["fixed_background"]["status"] == "pass"
    if engine == "procedural":
        recovery = result["backgroundRecovery"]
        assert .1 <= recovery["minCore"] < .25 <= recovery["minCoverage"]
        index = recovery["minCoreFrame"]
        altered = tmp_path / "flash.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(path),
                        "-vf", f"eq=brightness=0.1:enable='eq(n,{index})'",
                        "-c:v", "libx264", "-c:a", "copy", str(altered)], check=True)
        flash = verify_output(altered, prompt, 2)
        assert flash["checks"]["group_visibility"]["status"] == "pass"
        assert flash["checks"]["fixed_background"]["status"] == "fail"
        assert flash["backgroundPeakFrame"] == index
    changed = verify_output(path, prompt.replace('"Kit" moves down', '"Kit" moves up'), 2)
    assert changed["checks"]["direction_4"]["status"] == "fail"
    assert changed["checks"]["direction_1"]["status"] == "pass"
    for wrong in ("red ball", "blue cube", "navy cube"):
        invalid = verify_output(path, prompt.replace("red cube", wrong), 2)
        assert invalid["checks"]["indistinct_subjects"]["status"] == "unsupported"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine,outer,center", [("procedural", "ball", "cube"), ("photoreal", "cube", "ball")])
def test_same_registry_color_orbit_requires_correct_center(config, tmp_path, engine, outer, center):
    config["render"]["engine"] = engine
    config["registry_mappings"] = [dict(domain="color", key="sea", name="Deep Ocean Blue", r=14, g=70, b=121)]
    prompt = f"A Deep Ocean Blue {outer} orbits a Deep Ocean Blue {center} twice counterclockwise. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "orbit.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    for old, new, key in [(f"{outer} orbits a Deep Ocean Blue {center}",
                           f"{center} orbits a Deep Ocean Blue {outer}", "orbit_center"),
                          ("twice", "once", "orbit_turns"), ("counterclockwise", "clockwise", "orbit_direction")]:
        wrong = verify_output(path, prompt.replace(old, new), 2, bindings=shot.bindings)
        assert wrong["checks"][key]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_six_sequential_vertical_lanes(config, tmp_path):
    prompt = ('A red ball named "One", a green ball named "Two", a blue ball named "Three", '
              'a cyan ball named "Four", a magenta ball named "Five" and a yellow ball named "Six". '
              '"Six" moves up, then "Five" moves down, then "Four" moves up, then "Three" moves down, '
              'then "Two" moves up, then "One" moves down.')
    gen = ProceduralVideoGenerator(config=config)
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "six.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["group_visibility"]["observed"] == 48
    assert report["checks"]["motion_timing"]["expected"]["handoffFrames"] == [8, 16, 24, 32, 40]
    concurrent = verify_output(path, prompt.replace(", then ", " while "), 2)
    assert concurrent["checks"]["concurrent_travel"]["status"] == "fail"
    wrong = verify_output(path, prompt.replace('"Six" moves up', '"Six" moves down'), 2)
    assert wrong["checks"]["direction_6"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
def test_concurrent_groups_with_timed_reversal(config, tmp_path, engine):
    config["render"]["engine"] = engine
    prompt = ('A red ball named "Pip", a green cube named "Dot" and a blue ball named "Kit". '
              '"Kit" moves right while "Pip" moves left as "Dot" slides right, '
              'then at 0.8s "Pip" moves right while "Kit" slides left. Fixed camera.')
    gen = ProceduralVideoGenerator(config=config)
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "shared.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    checks = report["checks"]
    assert checks["group_visibility"]["observed"] == 48
    assert checks["motion_timing"]["expected"]["handoffFrames"] == [19.2]
    assert min(checks["concurrent_travel"]["observed"]) > .5
    for old, new, key in [("0.8s", "1.4s", "motion_timing"), (" as ", ", then ", "motion_timing"),
                          ("slides left", "slides right", "concurrent_travel")]:
        assert verify_output(path, prompt.replace(old, new), 2)["checks"][key]["status"] == "fail"
    invalid = prompt.replace('while "Kit" slides left', 'while "Pip" slides left')
    assert verify_output(path, invalid, 2)["status"] != "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("prompt", [
    'A Deep Ocean Blue ball named "Pip" and a Deep Ocean Blue cube called "Dot". '
    '"Pip" moves right, then "Dot" moves left, then "Pip" moves left.',
    "A red ball moves from (15%, 25%) to (85%, 25%) while a red cube moves from (85%, 75%) to (15%, 75%).",
    "A blue cube moves down, then at 0.8s a blue ball moves up.",
    "A red ball follows a red cube to the left with centers 30% apart.",
    "A blue ball is above a blue cube with centers 40% apart.",
])
def test_matching_colors_require_independent_shapes(config, tmp_path, engine, prompt):
    config["render"]["engine"] = engine
    config["registry_mappings"] = [dict(domain="color", key="sea", name="Deep Ocean Blue", r=14, g=70, b=121)]
    prompt += " Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "pair.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    swapped = prompt.replace("cube", "sphere").replace("ball", "cube").replace("sphere", "ball")
    assert verify_output(path, swapped, 2, bindings=shot.bindings)["status"] == "fail"


@pytest.mark.parametrize("edit", ["missing", "touching", "extra", "duplicate"])
def test_shape_pair_needs_exactly_two_distinguishable_components(edit):
    from src.analysis.verification import _shape_pair

    y, x = np.indices((144, 256))
    disk = (x-64)**2 + (y-72)**2 <= 24**2
    box = (abs(x-180) < 24) & (abs(y-72) < 24)
    frame = np.zeros((144, 256, 3), dtype=int)

    def locate(mask):
        frame[..., 0] = mask * 220
        return _shape_pair(frame, np.nonzero(mask)[::-1], [True, False])

    cube, ball = locate(disk | box)
    assert cube[0] > ball[0]
    if edit == "missing":
        mask = disk
    elif edit == "touching":
        mask = disk | box | ((x >= 64) & (x <= 180) & (y == 72))
    elif edit == "extra":
        mask = disk | box | ((x-120)**2 + (y-25)**2 < 12**2)
    else:
        mask = disk | ((x-180)**2 + (y-72)**2 <= 24**2)
    assert locate(mask) == [None, None]


def test_quoted_subjects_retain_identity_across_three_beats(config, tmp_path):
    prompt = ('A red ball named "Pip" and a red ball called "Dot". '
              '"Pip" moves right, then "Dot" moves left, then "pip" moves left.')
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 3, seed=42)
    preview = plan.preview()
    assert [s["label"] for s in preview["subjects"]] == ["Pip", "Dot"]
    assert [a["subject"] for a in preview["actions"]] == ["actor0", "actor1", "actor0"]
    assert not plan.spec.text_overlay
    path = gen.generate_clip(prompt, tmp_path / "actors.mp4", 3)
    frames = np.asarray(io.mimread(path, format="ffmpeg"), dtype=int)
    assert len(frames) == 72
    upper, lower = np.split(frames[..., 0] > frames[..., 2] + 60, 2, axis=1)
    for lane, expected in [(upper, [.15, .85, .85, .15]), (lower, [.85, .85, .15, .15])]:
        x = [np.where(lane[i])[1].mean() / frames.shape[2] for i in [0, 24, 48, 71]]
        assert x == pytest.approx(expected, abs=.045)


def test_named_materials_stay_attached_to_identical_subjects(config):
    config["render"]["engine"] = "photoreal"
    prompt = ('A matte red ball named "One" and a polished red ball named "Two". '
              '"Two" hits "One".')
    plan = compile_scene_plan(prompt, 2, config=config, seed=42)
    data = plan.preview()
    assert data["actions"][0]["subject"] == "actor1"
    assert data["actions"][0]["object"] == "actor0"
    assert data["studio"]["surfaces"]["actor0"]["material"] == "matte"
    assert data["studio"]["surfaces"]["actor1"]["material"] == "polished"


@pytest.mark.parametrize("prompt", [
    'A red ball named "Dot" and a blue ball called "dot" move left.',
    'A red ball named "Dot" and a blue ball named "Pip". "Unknown" moves right.',
    'A red ball named "Dot" and a red ball move left.',
])
def test_ambiguous_references_warn_instead_of_choosing_a_subject(config, prompt):
    plan = compile_scene_plan(prompt, 2, config=config)
    assert not plan.preview()["actions"]
    assert any("quoted" in w for w in plan.warnings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_named_collision_independent_of_planner_ids(config, tmp_path):
    intro = 'A red ball named "Pip" and a blue ball called "Dot". '
    prompt = intro + '"Dot" hits "Pip" with an impact sound.'
    gen = ProceduralVideoGenerator(config=config)
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "named.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    wrong = verify_output(path, intro + '"Pip" hits "Dot".', 2)
    assert wrong["checks"]["motion_transfer"]["status"] == "fail"
    same = verify_output(path, prompt.replace("blue", "red"), 2)
    assert same["status"] == "unsupported"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_decoded_orbit_direction_count_and_center(config, tmp_path):
    prompt = "A red ball orbits a blue ball twice counterclockwise. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    action, = plan.preview()["actions"]
    assert action["verb"] == "orbit" and action["count"] == 2
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "orbit.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification["checks"]
    alias = "A red ball orbits anti-clockwise around a blue ball 2 times."
    assert verify_output(path, alias, 2)["status"] == "pass"
    assert verify_output(path, alias.replace("2 times", "2.5 times"), 2)["status"] == "unsupported"
    for wrong, check in [(prompt.replace("counterclockwise", "clockwise"), "orbit_direction"),
                         (prompt.replace("twice", "once"), "orbit_turns"),
                         ("A blue ball orbits a red ball twice counterclockwise.", "orbit_center")]:
        assert verify_output(path, wrong, 2)["checks"][check]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("radius", [20, 28.5, 36])
def test_numeric_orbit_radius_is_measured_per_frame(config, tmp_path, engine, radius):
    config["render"].update(engine=engine, upgrade_resolution=False)
    config["registry_mappings"] = [dict(domain="color", key="ember", name="Bright Ember", r=240, g=48, b=18)]
    prompt = f"A Bright Ember ball orbits a blue cube twice clockwise with a radius of {radius}%. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    binding, = [b for b in plan.bindings if b["key"] == "orbit_radius"]
    action = plan.spec.instance["actions"][0]
    assert binding["locked"] and binding["subject"] == action["subject"]
    assert binding["fraction"] == action["radius"] == radius/100
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "orbit.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["orbit_distance"]["expected"] == radius/100
    wrong = prompt.replace(f"{radius}%", "36%" if radius < 30 else "20%")
    checks = verify_output(path, wrong, 2, bindings=plan.bindings)["checks"]
    assert {k for k, v in checks.items() if v["status"] != "pass"} == {"orbit_distance"}


@pytest.mark.parametrize("radius", ["19%", "37%", "25 pixels", "25% with a radius of 30%"])
def test_invalid_orbit_radius_does_not_bind(config, radius):
    prompt = f"A red ball orbits a blue ball with a radius of {radius}."
    plan = compile_scene_plan(prompt, 2, config=config)
    assert any("orbit radius" in warning for warning in plan.warnings)
    assert not any(b["key"] == "orbit_radius" for b in plan.bindings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("degrees,unit", [(0, " degrees"), (90, "°"), (225.5, " degrees"), (359, "°")])
def test_orbit_start_angle(config, tmp_path, engine, degrees, unit):
    config["render"].update(engine=engine, upgrade_resolution=False)
    config["registry_mappings"] = [dict(domain="color", key="ember", name="Bright Ember", r=240, g=48, b=18)]
    prompt = (f"A Bright Ember ball orbits a blue cube twice counterclockwise with a radius of 28% "
              f"starting at {degrees}{unit}. Fixed camera.")
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    binding, = [b for b in plan.bindings if b["key"] == "orbit_start"]
    action = plan.spec.instance["actions"][0]
    assert binding["locked"] and binding["subject"] == action["subject"]
    assert binding["degrees"] == action["start_degrees"] == degrees
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "angle.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["orbit_start"]["observed"]["errorDegrees"] <= 5
    wrong = prompt.replace(f"at {degrees}{unit}", f"at {(degrees+90)%360} degrees")
    checks = verify_output(path, wrong, 2, bindings=plan.bindings)["checks"]
    assert {k for k, v in checks.items() if v["status"] != "pass"} == {"orbit_start"}
    assert checks["orbit_start"]["status"] == "fail"
    if degrees == 359:
        wrap = verify_output(path, prompt.replace("359°", "1°"), 2, bindings=plan.bindings)
        assert wrap["checks"]["orbit_start"]["status"] == "pass"


@pytest.mark.parametrize("angle", ["-30 degrees", "360°", "3 radians", "45 degrees starting at 30°"])
def test_invalid_orbit_start_does_not_bind(config, angle):
    from src.analysis.verification import _requirements

    prompt = f"A red ball orbits a blue cube starting at {angle}."
    plan = compile_scene_plan(prompt, 2, config=config)
    assert any("orbit start angle" in warning for warning in plan.warnings)
    assert not any(b["key"] == "orbit_start" for b in plan.bindings)
    wants, unsupported = _requirements(prompt, plan.bindings)
    assert "orbit_start" in unsupported and "orbit_start" not in wants


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("start,end", [(0, 1.5), (.37, 1.42), (.75, 2)])
def test_timed_orbit_holds_and_progress(config, tmp_path, engine, start, end):
    config["render"].update(engine=engine, upgrade_resolution=False)
    prompt = ("A red ball orbits a blue cube twice counterclockwise starting at 90 degrees "
              f"from {start} seconds to {end} seconds. Fixed camera.")
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    binding, = [b for b in plan.bindings if b["key"] == "orbit_window"]
    assert binding["locked"] and binding["seconds"] == [start, end]
    layer = next(layer for layer in plan.spec.scene_layers if layer["id"] == binding["subject"])
    assert sample_layer_at(layer, 0) == sample_layer_at(layer, start)
    assert sample_layer_at(layer, end) == sample_layer_at(layer, 2)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "orbit.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    assert gen.last_verification["checks"]["orbit_timing"]["expected"] == [start, end]
    for wrong in (prompt.replace(f"from {start}", f"from {start+.2}"),
                  prompt.replace(f"to {end}", f"to {end-.2}")):
        checks = verify_output(path, wrong, 2, bindings=plan.bindings)["checks"]
        assert checks["orbit_timing"]["status"] == "fail"
        assert checks["orbit_direction"]["status"] == checks["orbit_turns"]["status"] == "pass"
    for interval in ("0s to 0.5s", "1s to 0.25s", "1s to 3s"):
        invalid = prompt.replace(f"{start} seconds to {end} seconds", interval)
        checks = verify_output(path, invalid, 2, bindings=plan.bindings)["checks"]
        assert checks["orbit_timing"]["status"] == "unsupported"


@pytest.mark.parametrize("interval", ["-1s to 1s", "1s to 1s", "1s to 3s", "0s to 1s from 1s to 2s"])
def test_bad_orbit_interval_cannot_lock(config, interval):
    prompt = f"A red ball orbits a blue cube from {interval}."
    plan = compile_scene_plan(prompt, 2, config=config)
    assert any("orbit interval" in warning for warning in plan.warnings)
    assert not any(b["key"] == "orbit_window" for b in plan.bindings)


def test_orbit_timing_catches_midturn_stall():
    from src.analysis.verification import _orbit

    # Both endpoints, direction and total travel are correct. The mover
    # pauses in mid-turn, then accelerates to return to the schedule.
    turns = np.clip((np.arange(48)-6)/36, 0, 1)
    turns[18:30] = np.interp(np.arange(18, 30), [18, 24, 30], [1/3, 1/3, 2/3])
    pairs = [([(.5+.25*np.cos(a), .5+.25*np.sin(a)), (.5, .5)], None) for a in turns*2*np.pi]
    checks = {}

    def record(key, passed, *args):
        checks[key] = passed

    _orbit(pairs, 48, 24, 2, {"turns": 1, "rotation": "clockwise", "orbit_window": [.25, 1.75]}, record)
    assert not checks["orbit_timing"] and checks["orbit_turns"] and checks["orbit_direction"]


def test_named_orbit_closes_before_next_action(config):
    prompt = ('A red ball named "Pip" and a blue box named "Dot". '
              '"Pip" orbits "Dot" clockwise 3 times, then "Pip" moves left.')
    plan = compile_scene_plan(prompt, 4, config=config, seed=42)
    layer, target = plan.spec.scene_layers
    assert plan.preview()["actions"][0]["count"] == 3
    assert sample_layer_at(layer, 0) == sample_layer_at(layer, 2)
    assert sample_layer_at(layer, 1/6)["y"] > .7
    assert sample_layer_at(target, 0) == sample_layer_at(target, 4)
    assert sample_layer_at(layer, 4)["x"] < .2
    bad = compile_scene_plan("A red ball orbits a blue box 99 times.", 2, config=config)
    assert not bad.preview()["actions"] and any("whole turns" in w for w in bad.warnings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
def test_measured_screen_path_requires_each_leg(config, tmp_path, engine):
    config["render"].update(engine=engine, upgrade_resolution=False)
    prompt = "A red ball moves from (20%, 70%) via (50%, 20%) to (80%, 70%). Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    action, = plan.preview()["actions"]
    assert action["points"] == [(.2, .7), (.5, .2), (.8, .7)]
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "path.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification["checks"]
    assert gen.last_verification["checks"]["waypoints"]["observed"]["maxError"] < .03
    for wrong in (prompt.replace("via (50%, 20%) ", ""), prompt.replace("50%", "30%")):
        assert verify_output(path, wrong, 2)["checks"]["waypoints"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
def test_decoded_box_and_ball_are_not_interchangeable(config, tmp_path, engine):
    config["render"].update(engine=engine, upgrade_resolution=False)
    for shape, wrong in [("cube", "ball"), ("ball", "cube")]:
        prompt = f"A blue {shape} slides from (20%, 60%) via (40%, 30%) to (80%, 60%)."
        gen = ProceduralVideoGenerator(config=config)
        gen.prepare(prompt, 1, seed=42)
        path = generate_full_video(prompt, 1, generator=gen, config=config, output_path=tmp_path / f"{shape}.mp4")
        assert gen.last_verification["status"] == "pass", gen.last_verification["checks"]
        assert gen.last_verification["checks"]["waypoints"]["status"] == "pass"
        wrong_report = verify_output(path, prompt.replace(shape, wrong) + " Fixed camera.", 1)
        key = "box_hue_shape" if wrong == "cube" else "ball_hue_shape"
        assert wrong_report["checks"][key]["status"] == "fail", wrong_report
        assert wrong_report["checks"]["fixed_background"]["status"] == "unsupported"


def test_single_cube_geometry_matches_group(config):
    plan = compile_scene_plan("A red cube. Fixed camera.", 2, config=config, seed=42)
    layer, = plan.spec.scene_layers
    assert layer["kind"] == "rect" and layer["width_radius"] > 0


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine,shape", [("procedural", "ball"), ("photoreal", "box")])
def test_waypoint_time_must_match_decoded_motion(config, tmp_path, engine, shape):
    config["render"].update(engine=engine, upgrade_resolution=False)
    prompt = (f"A red {shape} slides from (20%, 70%) via (40%, 25%) at 0.5 seconds "
              "via (60%, 75%) to (80%, 30%). Fixed camera.")
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=42)
    assert shot.preview()["actions"][0]["pointSeconds"] == [0, .5, 1.25, 2]
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "route.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    for timing in ["", " at 1.2 seconds"]:
        wrong = prompt.replace(" at 0.5 seconds", timing)
        assert verify_output(path, wrong, 2)["checks"]["waypoints"]["status"] == "fail"
    for timing in ["0", "0.05", "2", "3"]:
        short = prompt.replace("0.5 seconds", timing + "s")
        assert verify_output(path, short, 2)["checks"]["waypoints"]["status"] == "unsupported"


@pytest.mark.parametrize("timing", ["0s", "2 seconds", "3s", "-1s", "soon", "1s via (30%, 20%) at 0.5s"])
def test_invalid_arrivals_never_default_to_equal_travel(config, timing):
    prompt = f"A blue cube moves from (15%, 50%) via (50%, 20%) at {timing} to (80%, 60%)."
    plan = compile_scene_plan(prompt, 2, config=config)
    assert not plan.preview()["actions"]
    assert any("time" in warning for warning in plan.warnings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_dark_registry_ball_remains_visible_during_timed_hold(config, tmp_path):
    config["registry_mappings"] = [dict(domain="color", key="c434", name="Deep Ocean Blue", r=14, g=70, b=121)]
    config["output"].update(width=512, height=288)
    prompt = ("A Deep Ocean Blue ball moves from (20%, 70%) via (45%, 25%) at 0.5s "
              "via (45%, 25%) at 1.5s to (80%, 70%). Fixed camera.")
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "hold.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    early = verify_output(path, prompt.replace("1.5s", "1s"), 2, bindings=plan.bindings)
    assert early["checks"]["waypoints"]["status"] == "fail"


def test_delayed_path_uses_absolute_times_and_explicit_hold(config):
    prompt = ("A red ball moves left, then at 1 second a blue cube slides from (20%, 70%) "
              "via (50%, 30%) at 1.5s via (50%, 30%) at 2.5s to (80%, 70%).")
    plan = compile_scene_plan(prompt, 3, config=config, seed=42)
    assert plan.preview()["actions"][1]["pointSeconds"] == [1, 1.5, 2.5, 3]
    layer = plan.spec.scene_layers[1]
    assert sample_layer_at(layer, .5)["x"] == .2
    assert sample_layer_at(layer, 2)["y"] == .3
    bad = compile_scene_plan(prompt.replace("1.5s", "0.5s"), 3, config=config)
    assert not bad.preview()["actions"]


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine,link", [("procedural", "while"), ("photoreal", "then at 0.75 seconds"),
                                        ("procedural", "then")])
def test_pair_paths_require_both_tracks_and_stationary_intervals(config, tmp_path, engine, link):
    config["render"].update(engine=engine, upgrade_resolution=False)
    prompt = ('A blue box named "Dot" and a red ball named "Pip". '
              '"Pip" moves from (20%, 35%) via (55%, 17%) at 0.4s to (80%, 35%), '
              f'{link} "Dot" slides from (80%, 65%) via (45%, 83%) at 1.5s to (20%, 65%). Fixed camera.')
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "pair-paths.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["two_subjects"]["observed"] == 48
    for i in (1, 2):
        assert report["checks"][f"waypoints_{i}"]["observed"]["maxError"] < .03
    # A wrong turn on one track must leave the other track's evidence intact.
    for i, turn in enumerate(("17%", "83%"), 1):
        changed = verify_output(path, prompt.replace(turn, "50%"), 2, bindings=shot.bindings)
        assert changed["checks"][f"waypoints_{i}"]["status"] == "fail"
        assert changed["checks"][f"waypoints_{3-i}"]["status"] == "pass"
    opposite = "then" if link == "while" else "while"
    assert verify_output(path, prompt.replace(link, opposite), 2)["status"] == "fail"
    swapped = verify_output(path, prompt.replace("blue box", "blue ball"), 2)["checks"]
    assert swapped["two_subjects"]["status"] == "fail"
    assert swapped["waypoints_1"]["status"] == "pass"
    assert swapped["waypoints_2"]["status"] == "unsupported"
    assert swapped["fixed_background"]["status"] == "unsupported"
    # A red box and red ball are distinguishable, but this clip has a blue box.
    same_color = verify_output(path, prompt.replace("blue", "red"), 2)
    assert same_color["status"] == same_color["checks"]["two_subjects"]["status"] == "fail"
    identical = verify_output(path, prompt.replace("blue box", "red ball"), 2)
    assert identical["checks"]["indistinct_subjects"]["status"] == "unsupported"
    assert verify_output(path, prompt.replace("0.4s", "0.02s"), 2)["status"] == "unsupported"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine,shape", [("procedural", "ball"), ("photoreal", "cube")])
def test_curve_verification_distinguishes_same_timed_polyline(config, tmp_path, engine, shape):
    config["render"].update(engine=engine, upgrade_resolution=False)
    prompt = (f"A red {shape} curves from (15%, 70%) via (45%, 22%) at 0.65s "
              "via (65%, 60%) to (85%, 35%). Fixed camera.")
    straight = prompt.replace("curves", "moves")
    for brief, wrong, name in [(prompt, straight, "curve"), (straight, prompt, "line")]:
        gen = ProceduralVideoGenerator(config=config)
        shot = gen.prepare(brief, 2, seed=42)
        action = shot.preview()["actions"][0]
        assert action["verb"] == ("curve" if name == "curve" else "path")
        path = generate_full_video(brief, 2, generator=gen, config=config, output_path=tmp_path / f"{name}.mp4")
        report = gen.last_verification
        assert report["status"] == "pass", report
        assert verify_output(path, wrong, 2)["checks"]["waypoints"]["status"] == "fail"
        if name == "curve":
            assert report["checks"]["waypoints"]["observed"]["closerToCurve"] >= .9
            late = verify_output(path, prompt.replace("0.65s", "1.1s"), 2)
            assert late["checks"]["waypoints"]["status"] == "fail"


def test_curve_check_requires_measurable_deviation_from_straight_motion():
    from src.analysis.verification import _check_path

    # These samples follow exact straight legs. They are near enough to
    # the requested curve to pass a position-only tolerance of 0.045.
    outcomes = []
    for extent in (.25, .02):
        route = {"curve": True, "path": [(.25, .5), (.25 + extent, .5 - extent), (.25 + 2*extent, .5)]}
        times = np.arange(48) / 24
        samples = np.column_stack([np.interp(times, [0, 1, 2], axis) for axis in zip(*route["path"])])
        _check_path("waypoints", route, samples, 48, 24, 0, 2, lambda *args: outcomes.append(args))
    assert outcomes[0][2]["maxError"] < .045
    assert not outcomes[0][1] and outcomes[0][2]["closerToCurve"] == 0
    assert outcomes[1][1] is None


def test_curve_has_continuous_velocity_and_preserves_holds(config):
    prompt = ("A blue box curves from (15%, 75%) via (45%, 20%) at 0.5s via (60%, 55%) at 1.5s "
              "via (60%, 55%) at 2s to (80%, 30%), then at 3s moves from (80%, 30%) to (40%, 30%).")
    shot = compile_scene_plan(prompt, 4, config=config, seed=42)
    layer, = shot.spec.scene_layers

    def position(t):
        sample = sample_layer_at(layer, t)
        return np.array([sample["x"], sample["y"]])

    step = .00001
    for t in (.5, 1.5, 2):
        incoming = (position(t) - position(t-step)) / step
        outgoing = (position(t+step) - position(t)) / step
        assert incoming == pytest.approx(outgoing, abs=.0002)
    assert position(.5) == pytest.approx([.45, .2])
    assert position(.51)[0] > position(.5)[0]
    assert position(1.75) == pytest.approx([.6, .55])
    assert position(3.25) == pytest.approx([.7, .3])
    for t in np.linspace(0, 3, 301):
        x, y = position(t)
        assert .15 - 1e-9 <= x <= .8 + 1e-9 and .2 - 1e-9 <= y <= .75 + 1e-9
    invalid = compile_scene_plan("A blue ball curves from (15%, 70%) to (70%, 25%).", 2, config=config)
    assert not invalid.preview()["actions"]
    assert any("via point" in warning for warning in invalid.warnings)


def test_delayed_path_holds_at_declared_first_point(config):
    prompt = ("A red ball moves from (20%, 70%) to (80%, 70%), then at 1.5 seconds "
              "a blue cube slides from (75.5%, 20%) via (40%, 40%) to (20%, 20%).")
    plan = compile_scene_plan(prompt, 3.5, config=config, seed=42)
    first, second = plan.spec.scene_layers
    assert sample_layer_at(second, 0)["x"] == .755
    assert sample_layer_at(second, 1.5) == sample_layer_at(second, 0)
    assert sample_layer_at(second, 2.5)["y"] == .4
    assert sample_layer_at(first, 3.5)["x"] == .8


@pytest.mark.parametrize("route", ["(110%, 20%) to (50%, 50%)", "(10%, 10%) via (50%, 50%)",
                                   "(20%, 20%) to (40%, 40%), then moves from (20%, 30%) to (90%, 80%)"])
def test_invalid_or_discontinuous_paths_warn(config, route):
    plan = compile_scene_plan("A red ball moves from " + route, 2, config=config)
    assert not plan.preview()["actions"]
    assert any("points" in warning or "endpoint" in warning for warning in plan.warnings)


def test_named_subjects_bounce_independently(config):
    config["registry_mappings"] = [{"domain": "color", "key": "sea", "name": "Ocean Crest",
                                    "r": 10, "g": 130, "b": 180}]
    prompt = "An Ocean Crest sphere bounces twice while a yellow ball bounces once. Silent."
    plan = compile_scene_plan(prompt, 3, config=config)
    assert plan.spec.scene_layers[0]["color"] == [10, 130, 180]
    assert [a["count"] for a in plan.preview()["actions"]] == [2, 1]
    assert not plan.spec.sfx_events
    assert plan.spec.setting != "ocean"
