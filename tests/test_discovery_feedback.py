"""Shared per-desktop backlog tests. No D1 credentials or production writes."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest
import yaml

from src.knowledge import color_survey, feedback, keyspace, sound_v2


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("DISCOVERY_FEEDBACK_DIR", str(tmp_path / "priorities"))
    monkeypatch.setenv("COLOR_CELLS_DIR", str(tmp_path / "colors"))
    monkeypatch.delenv("API_BASE", raising=False)
    monkeypatch.setattr("src.api_client.api_request", lambda *a, **kw: pytest.fail("network request"))


def record(prompt, reason, bindings=(), status="fail", duration=1, engine="procedural"):
    plan = SimpleNamespace(bindings=bindings, warnings=[], duration=duration,
                           spec=SimpleNamespace(render_engine=engine))
    feedback.capture(prompt, plan,
                     {"status": status, "checks": {reason: {"status": status}}})


@pytest.mark.parametrize("kind", ["video_streams", "audio_streams", "video_geometry"])
def test_unsupported_playback_does_not_close_pending_followup(kind):
    prompt = "A solid blue frame."
    record(prompt, "solid_rgb")
    feedback.finish("explorer", feedback.claim("explorer"), True)
    before = feedback.delivery_outcomes()
    assert before[0]["awaiting"] == 1
    record(prompt, kind, status="unsupported")
    assert feedback.delivery_outcomes() == before
    record(prompt, "solid_rgb", status="pass")
    assert feedback.delivery_outcomes()[0]["passed"] == 1


def test_followup_needs_a_probe_and_matching_delivery(monkeypatch):
    now = 10_000_000
    monkeypatch.setattr(feedback.time, "time", lambda: now)
    prompt = "A solid blue frame."
    record(prompt, "solid_rgb")
    feedback.finish("explorer", "255", True)  # no reservation
    assert feedback.delivery_outcomes() == []
    feedback.finish("explorer", feedback.claim("explorer"), False)
    for extra in (dict(duration=2), dict(engine="photoreal")):
        record(prompt, "solid_rgb", status="pass", **extra)
    record("A different prompt.", "solid_rgb", status="pass")
    first = feedback.delivery_outcomes()[0]
    assert first["probe"] == "miss" and first["awaiting"] == 1 and first["measured"] == 0
    now += 601
    feedback.finish("explorer", feedback.claim("explorer"), True)
    record(prompt, "solid_rgb")
    record(prompt, "solid_rgb", status="pass")
    assert feedback.delivery_outcomes() == [
        dict(role="explorer", baseline="fail", probe="hit", total=1,
             awaiting=0, measured=1, failed=1, passed=0, unsupported=0)]
    now += feedback.TTL + 1
    assert feedback.delivery_outcomes() == []


@pytest.mark.parametrize("outcome", ["fail", "unsupported"])
@pytest.mark.parametrize("prior", [1, 2])
def test_recovery_stops_at_first_nonpass(monkeypatch, prior, outcome):
    now = 10000000
    monkeypatch.setattr(feedback.time, "time", lambda: now)
    prompt = "A solid blue frame."
    record(prompt, "solid_rgb")
    feedback.finish("explorer", feedback.claim("explorer"), True)
    assert not feedback.recovery_outcomes()
    for _ in range(prior):
        record(prompt, "solid_rgb", status="pass")
    record(prompt, "solid_rgb", status="pass", engine="photoreal")
    record(prompt, "solid_rgb", status="pass", duration=3)
    record(prompt, "solid_rgb", status=outcome)
    for _ in range(3):
        record(prompt, "solid_rgb", status="pass")
    row, = feedback.recovery_outcomes()
    assert row["total"] == row["failed" if outcome == "fail" else "unsupported"] == 1
    assert row["sustained"] == row["one_pass"] == row["two_passes"] == 0
    assert feedback.delivery_outcomes()[0]["passed"] == 1
    now += feedback.TTL + 1
    assert not feedback.recovery_outcomes()


def test_recovery_migrates_existing_desktop_without_backfilling(monkeypatch, tmp_path):
    import sqlite3

    root = tmp_path / "legacy"
    root.mkdir()
    monkeypatch.setenv("DISCOVERY_FEEDBACK_DIR", str(root))
    with sqlite3.connect(root / "priorities.sqlite3") as db:
        db.execute("""CREATE TABLE followups (role TEXT, target TEXT, brief TEXT, baseline TEXT,
                      probe TEXT, delivery TEXT, updated INTEGER)""")
        db.execute("INSERT INTO followups VALUES ('explorer','255','old','fail','hit','pass',?)",
                   (int(feedback.time.time()),))
    assert feedback.delivery_outcomes()[0]["passed"] == 1
    assert not feedback.recovery_outcomes()
    record("A solid blue frame.", "solid_rgb")
    feedback.finish("explorer", feedback.claim("explorer"), True)
    record("A solid blue frame.", "solid_rgb", status="pass")
    assert feedback.delivery_outcomes()[0]["passed"] == 2
    assert feedback.recovery_outcomes()[0]["total"] == 1


def test_language_followups_are_private_and_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(feedback, "LIMIT", 2)
    for i in range(12):
        prompt = f"A private scene {i}"
        record(prompt, "unmeasured_prompt", status="unsupported")
        feedback.language_processed(prompt)
        record(prompt, "unmeasured_prompt", status="pass" if i < 11 else "unsupported")
    rows = feedback.delivery_outcomes()
    assert len(rows) == 1 and rows[0]["probe"] == "processed"
    assert rows[0]["unsupported"] == 1 and rows[0]["measured"] == feedback.LIMIT * 4 - 1
    recovery, = feedback.recovery_outcomes()
    assert recovery["one_pass"] == feedback.LIMIT * 4 - 2
    assert "private" not in json.dumps([rows, recovery])
    assert b"private scene" not in (tmp_path / "priorities" / "priorities.sqlite3").read_bytes()


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_decoded_followup_after_color_survey(tmp_path, monkeypatch):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config = {"output": {"dir": str(tmp_path / "output"), "width": 256, "height": 144, "fps": 24},
              "generation_mode": "production", "render": {"engine": "procedural"}}
    prompt = "A solid green frame."
    wrong = "A solid red frame."
    generator = ProceduralVideoGenerator(config=config)
    generator.prepare(wrong, 1, seed=42)
    path = generate_full_video(wrong, 1, generator=generator, config=config, output_path=tmp_path / "red.mp4")
    plan = generator.prepare(prompt, 1, seed=43)
    report = verify_output(path, prompt, 1)
    assert report["checks"]["solid_rgb"]["status"] == "fail"
    feedback.capture(prompt, plan, report)
    monkeypatch.setenv("D1_BUDGET_NAME", "explorer")
    monkeypatch.setattr(color_survey.SurveySettings, "from_env", lambda: color_survey.SurveySettings(
        tile=16, rows=4, cols=4, fps=4, seconds=1.0))
    color_survey.run_survey_iteration(clips=1, sync=False)
    assert feedback.delivery_outcomes()[0]["awaiting"] == 1
    generate_full_video(prompt, 1, generator=generator, config=config, output_path=tmp_path / "green.mp4")
    assert generator.last_verification["status"] == "pass"
    first = feedback.delivery_outcomes()
    assert first == [
        dict(role="explorer", baseline="fail", probe="hit", total=1,
             awaiting=0, measured=1, failed=0, passed=1, unsupported=0)]
    assert feedback.recovery_outcomes()[0]["one_pass"] == 1
    for seed, stage in [(44, "two_passes"), (45, "sustained")]:
        generator.prepare(prompt, 1, seed=seed)
        generate_full_video(prompt, 1, generator=generator, config=config, output_path=tmp_path / f"{seed}.mp4")
        assert generator.last_verification["status"] == "pass"
        assert feedback.recovery_outcomes()[0][stage] == 1
    assert feedback.delivery_outcomes() == first


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("cue,channel,expected", [
    ("Sound named Bell.", 0, {"single_sound": [4356]}),
    ("Sound named Bell, then at 1s sound named Reed.", 0, {"single_sound": [3268]}),
    ("Left channel only: sound named Bell, then at 1s right channel only: sound named Reed.",
     1, {"isolated": [3268], "side": "right"}),
    ("Left channel: sound named Bell, right channel: sound named Reed.", 1, {"stereo": [4356, 3268]}),
])
def test_named_sound_dropout_retry(tmp_path, monkeypatch, cue, channel, expected):
    import subprocess
    from src.analysis.verification import _audio, verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    labels = [("Bell", "s2.08-4-0-1-0"), ("Reed", "s2.06-3-0-1-0")]
    config = {"output": {"dir": str(tmp_path / "output"), "width": 160, "height": 96, "fps": 24},
              "generation_mode": "production", "render": {"engine": "procedural"},
              "registry_mappings": [dict(domain="sound", key=key, name=name) for name, key in labels]}
    prompt = "A solid blue frame. " + cue
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=8)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "full.mp4")
    clean = generator.last_verification
    assert clean["status"] == "pass"
    channels = clean["audioChannels"]
    pcm = _audio(path, channels=channels)[0][:88200].reshape(-1, channels)
    pcm = pcm.astype("<i2")
    pcm[55125:66150, channel] = 0
    muted = tmp_path / "gap.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ar", "44100",
                    "-ac", str(channels), "-i", "-", "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                    "-c:a", "alac", str(muted)], input=pcm.tobytes(), check=True)
    report = verify_output(muted, prompt, 2, bindings=plan.bindings)
    assert [k for k, v in report["checks"].items() if v["status"] != "pass"] == ["sound_continuity"]
    gap = report["checks"]["sound_continuity"]["observed"]
    assert gap["silentSamples"] >= 11025 and gap["phase"] == (2 if "then" in cue else 1)
    feedback.capture(prompt, plan, report)
    row, = feedback.priorities()
    assert row["role"] == "balanced" and json.loads(row["target"]) == expected
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("fps", [12, 24, 60])
def test_decoded_single_sound_followup(tmp_path, monkeypatch, fps):
    import subprocess
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    key = "s2.08-4-0-1-0"
    ordinal = keyspace.sound_v2_key_to_ordinal(key)
    config = {"output": {"dir": str(tmp_path / "output"), "width": 256, "height": 144, "fps": fps},
              "generation_mode": "production", "render": {"engine": "procedural"},
              "registry_mappings": [dict(domain="sound", key=key, name="Private Bell")]}
    prompt = "Sound named Private Bell. A solid blue frame. No motion."
    generator = ProceduralVideoGenerator(config=config)
    plan = generator.prepare(prompt, 2, seed=8)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "bell.mp4")
    clean = generator.last_verification
    assert clean["status"] == "pass", clean
    muted = tmp_path / "muted.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af", "volume=0",
                    "-c:a", "aac", str(muted)], check=True)
    report = verify_output(muted, prompt, 2, bindings=plan.bindings)
    assert report["checks"]["sound_window"]["status"] == "fail"
    feedback.capture(prompt, plan, report)
    rows = {r["role"]: r["target"] for r in feedback.priorities()}
    assert rows["sound"] == str(ordinal)
    fields = json.loads(rows["balanced"])
    assert fields == ({"single_sound": [ordinal]} if fps == 24 else {"single_sound": [ordinal], "fps": fps})
    assert "Private" not in feedback._probe_prompt(fields)
    assert feedback._probe_hit(fields, clean)
    assert not feedback._probe_hit(dict(fields, single_sound=[ordinal+1]), clean)
    assert not feedback._probe_hit(fields, dict(clean, fps=fps+1))
    checks = {k: v for k, v in clean["checks"].items() if k != "sound_window"}
    assert not feedback._probe_hit(fields, dict(clean, checks=checks))
    feedback.balanced_probe(8)
    assert {r["role"]: r["outcome"] for r in feedback.priorities()} == {"sound": "pending", "balanced": "hit"}
    assert feedback.delivery_outcomes()[0]["awaiting"] == 1
    feedback.capture(prompt, plan, clean)
    assert feedback.delivery_outcomes() == [
        dict(role="balanced", baseline="fail", probe="hit", total=1,
             awaiting=0, measured=1, failed=0, passed=1, unsupported=0)]


def test_single_sound_probe_preserves_side_and_requires_known_rate():
    key = "s2.08-4-0-1-0"
    bindings = [dict(domain="sound", text="Bell", recipe=keyspace.sound_v2_cell_summary(key))]
    plan = SimpleNamespace(bindings=bindings, duration=2, warnings=[], spec=SimpleNamespace(render_engine="procedural"))
    prompt = "Left channel only: sound named Bell."
    report = {"status": "fail", "checks": {"sound_cell": {"status": "fail"}}}
    for fps in (None, 11, 29.97, 61):
        feedback.capture(prompt, plan, report if fps is None else dict(report, fps=fps))
    row, = feedback.priorities()
    assert row["role"] == "sound"
    feedback.capture(prompt, plan, dict(report, fps=48))
    target, = [json.loads(r["target"]) for r in feedback.priorities() if r["role"] == "balanced"]
    assert target == {"isolated": [keyspace.sound_v2_key_to_ordinal(key)], "side": "left", "fps": 48}


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("edit,span,reason", [
    ("Cut", "", "field_uniformity"), ("Dissolve", " over 1.5 seconds", "color_edit_timing"),
    ("Wipe down", " over 1.5 seconds", "wipe_fields")])
def test_color_edit_probe(monkeypatch, edit, span, reason):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    config = {"registry_mappings": [
        dict(domain="color", name="Bright Ember", key="ember", r=240, g=48, b=18),
        dict(domain="color", name="Deep Ocean Blue", key="sea", r=14, g=70, b=121)]}
    prompt = f"A solid Bright Ember frame. {edit} to solid Deep Ocean Blue at 0.25 seconds{span}."
    plan = compile_scene_plan(prompt, 2, config=config, seed=42)
    feedback.capture(prompt, plan, {"status": "fail", "fps": 30, "checks": {reason: {"status": "fail"}}})
    row, = feedback.priorities()
    assert json.loads(row["target"]) == {
        "edit": edit.lower(), "start": .25, "duration": 1.5 if span else 0,
        "colors": ["#f03012", "#0e4679"], "fps": 30}

    original = feedback._probe_hit

    def check_controls(fields, result):
        assert not original({**fields, "start": .5}, result)
        if edit == "Wipe down":
            assert not original({**fields, "edit": "wipe up"}, result)
        assert not original({**fields, "colors": fields["colors"][::-1]}, result)
        assert not original(fields, {**result, "fps": 24})
        incomplete = dict(result["checks"])
        incomplete.pop("color_edit_timing")
        assert not original(fields, {**result, "checks": incomplete})
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_controls)
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("verb", ["Dissolve", "Wipe down"])
def test_color_sequence_probe_preserves_timeline(monkeypatch, verb):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    config = {"registry_mappings": [dict(domain="color", name="Private Ember", key="ember", r=240, g=48, b=18)]}
    prompt = ("A solid Private Ember frame. Cut to solid blue at 0.5s. "
              f"{verb} to solid Private Ember at 1s over 0.5s.")
    plan = compile_scene_plan(prompt, 2, config=config, seed=42)
    for reason in (("wipe_fields",) if verb == "Wipe down" else ("color_sequence", "color_sequence_timing")):
        feedback.capture(prompt, plan, {"status": "fail", "fps": 30, "checks": {reason: {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert "Private" not in row["target"] and fields["colors"] == ["#f03012", "blue", "#f03012"]
    assert fields["colorSequence"] == [[.5, 0], [1, .5]]
    original = feedback._probe_hit

    def check_controls(fields, result):
        if verb == "Wipe down":
            assert fields["directions"] == [None, "down"]
            assert not original(dict(fields, directions=[None, "up"]), result)
            assert not original(fields, dict(result, checks=dict(result["checks"], wipe_fields={})))
        assert not original(dict(fields, colorSequence=[[.5, 0], [1, 0]]), result)
        assert not original(dict(fields, colors=["red", "blue", "red"]), result)
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_controls)
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("shape,control,key", [("ball", "Diameter", "diameter"), ("cube", "Width", "box_width")])
def test_size_probe(monkeypatch, engine, shape, control, key):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = f"A red {shape} moves right. {control} 20% of frame width. Fixed camera."
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": engine}}, seed=42)
    misses = {k: {"status": "fail"} for k in (key, "direction")}
    feedback.capture(prompt, plan, {"status": "fail", "checks": misses})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields[key] == .2 and fields["travel"] == "right"
    assert bool(fields.get("box")) == (shape == "cube")
    assert bool(fields.get("studio")) == (engine == "photoreal")
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("relation,reason", [("left of", "box_width"), ("follows", "diameter"),
                                             ("above", "diameter"), ("up", "box_width")])
def test_pair_size_probe(monkeypatch, engine, relation, reason):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    vertical = relation in ("above", "up")
    gap, width = (40, 18) if vertical else (30, 20)
    action = "follows a blue ball up" if relation == "up" else f"{relation} a blue ball"
    prompt = (f"A red cube {action} with centers {gap}% apart. "
              f"Width {width}% of frame width. Diameter 16% of frame width. Fixed camera.")
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": engine}}, seed=42)
    feedback.capture(prompt, plan, {"status": "fail", "checks": {reason: {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["dimensions"] == {"box_width": width/100, "diameter": .16}
    assert fields["boxes"] == [True, False] and fields["separation"] == gap/100
    assert fields["studio"] == (engine == "photoreal")
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("relation,reason", [
    ("left of", "light_side"), ("follows", "light_cast"), ("follows", "shadow_softness")
])
def test_paired_lighting_probe(monkeypatch, relation, reason):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    modifier = "hard " if reason == "shadow_softness" else ""
    prompt = f"A red ball {relation} a blue cube with centers 40% apart. Cool {modifier}light from the left."
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": "photoreal"}}, seed=42)
    feedback.capture(prompt, plan, {"status": "fail", "checks": {reason: {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    expected = {"light_side": "left", "light_cast": "cool"}
    if modifier:
        expected["shadow_softness"] = "hard"
    assert fields["lighting"] == expected
    assert fields["studio"] and fields["boxes"] == [False, True]
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("shape", ["ball", "cube"])
def test_paired_finish_probe(monkeypatch, shape):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = f"A matte red ball follows a glossy blue {shape} with centers 40% apart. Warm light from the right."
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": "photoreal"}}, seed=42)
    feedback.capture(prompt, plan, {"status": "fail", "checks": {"finish_2": {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["finishes"] == {"finish_1": "matte", "finish_2": "glossy"}
    assert fields["lighting"] == {"light_side": "right", "light_cast": "warm"}
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("mirror", [False, True])
def test_orbit_finish_probe(monkeypatch, mirror):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    center = "mirror white ball" if mirror else "matte blue ball"
    prompt = f"A glossy red ball orbits a {center} twice clockwise with a radius of 27%. Fixed camera."
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": "photoreal"}}, seed=42)
    feedback.capture(prompt, plan, {"status": "fail", "checks": {"finish_1": {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["group"] == ("mirror_orbit" if mirror else "orbit")
    expected = {"finish_1": "glossy"} if mirror else {"finish_1": "glossy", "finish_2": "matte"}
    assert fields["finishes"] == expected and fields["studio"] and fields["radius"] == .27
    original = feedback._probe_hit

    def check_controls(fields, result):
        assert result["appearanceRequest"]["controls"] == expected
        for missing in expected:
            partial = {k: v for k, v in result["checks"].items() if k != missing}
            assert not original(fields, dict(result, checks=partial))
        assert not original(dict(fields, finishes=dict(expected, finish_1="matte")), result)
        assert not original(dict(fields, boxes=[True, False]), result)
        assert not original(dict(fields, colors=["green", *fields["colors"][1:]]), result)
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_controls)
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("group,action", [
    ("tracks", "moves right while a matte blue ball moves left"),
    ("paths", "moves from (20%, 25%) to (80%, 25%), then at 0.75 seconds "
     "a matte blue ball moves from (80%, 70%) to (20%, 70%)"),
    ("orbit", "orbits a matte blue ball twice clockwise"),
])
def test_motion_pair_lighting_probe(monkeypatch, group, action):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = f"A glossy red ball {action}. Warm hard light from the left. Fixed camera."
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": "photoreal"}}, seed=42)
    for reason in ("light_side", "finish_1", "shadow_softness"):
        feedback.capture(prompt, plan, {"status": "fail", "checks": {reason: {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["group"] == group and fields["studio"]
    assert fields["finishes"] == {"finish_1": "glossy", "finish_2": "matte"}
    assert fields["lighting"]["light_cast"] == "warm" and fields["lighting"]["light_side"] == "left"
    assert fields["lighting"]["shadow_softness"] == "hard"
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


def test_limited_retries_and_concurrent_reservations(monkeypatch):
    now = 10000000
    monkeypatch.setattr(feedback.time, "time", lambda: now)
    record("A solid blue frame.", "solid_rgb")
    for _ in range(3):
        record("A solid red frame.", "solid_rgb")
    assert feedback.claim("explorer") == str(0xff0000)
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(feedback.claim, ["explorer"] * 4))
    assert claims.count("255") == 1 and claims.count(None) == 3
    feedback.finish("explorer", "255", True)
    for _ in range(2):
        now += 601
        assert feedback.claim("explorer") == str(0xff0000)
    now += 601
    assert feedback.claim("explorer") is None
    now += feedback.TTL
    assert feedback.priorities() == []


def test_color_retry_uses_existing_slot_and_measures_pixels(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "explorer")
    monkeypatch.setattr(color_survey.SurveySettings, "from_env", lambda: color_survey.SurveySettings(
        tile=16, rows=4, cols=4, fps=4, seconds=1.0))
    record("A solid green frame.", "solid_rgb")
    summary = color_survey.run_survey_iteration(clips=1, sync=False)
    assert summary["targets"] == 64 and summary["verified"] == 64, summary
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.parametrize("reason", ["sound_cell", "sound_window"])
def test_unverified_sound_retry_and_failed_target_precedence(monkeypatch, reason):
    weak = [{"ordinal": 3, "evidence_tier": "observed", "count": 1},
            {"ordinal": 1, "evidence_tier": "verified", "count": 2}]
    monkeypatch.setattr(sound_v2, "_load", lambda config: {"entries": weak})
    assert feedback.sound_targets([7, 8, 9], 3) == ([3, 7, 8], None)
    key = keyspace.sound_v2_ordinal_to_key(2015)
    record("Sound named tin bell.", reason, [
        {"domain": "sound", "text": "tin bell", "recipe": keyspace.sound_v2_cell_summary(key)}])
    cells, token = feedback.sound_targets([7, 8, 9], 3)
    assert cells == [2015, 7, 8]
    feedback.sound_result(token, [{"v2_key": keyspace.sound_v2_ordinal_to_key(7)}])
    assert feedback.priorities()[0]["outcome"] == "miss"
    assert weak[0]["evidence_tier"] == "observed"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("shape,reason,direction", [
    ("ball", "direction", "left"), ("cube", "box_hue_shape", "left"), ("cube", "direction", "down")])
def test_direct_travel_probe_preserves_geometry_and_direction(monkeypatch, shape, reason, direction):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    record(f"A Private Ocean {shape} moves {direction}.", reason, [
        {"domain": "color", "name": "Private Ocean", "rgb": [14, 70, 121]}])
    row, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    fields = json.loads(row["target"])
    assert fields["box"] == (shape == "cube")
    assert fields["travel"] == direction
    prompt = feedback._probe_prompt(fields)
    assert "Private" not in prompt and "bounce" not in prompt
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": {}})
    feedback.balanced_probe(8)
    updated, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    assert updated["outcome"] == "hit"


def test_only_failed_phase_retries_its_cell():
    bindings = [{"domain": "sound", "text": name,
                 "recipe": keyspace.sound_v2_cell_summary(keyspace.sound_v2_ordinal_to_key(ordinal))}
                for name, ordinal in [("Private Tone", 2015), ("Secret Bell", 43)]]
    prompt = "Sound named Private Tone, then at 1 seconds sound named Secret Bell."
    record(prompt, "sound_switch", bindings, duration=2)
    assert not feedback.priorities()
    record(prompt, "sound_phase_2", bindings, duration=2)
    row, = feedback.priorities()
    assert (row["role"], row["target"]) == ("sound", "43")


def test_stereo_retries_only_the_failed_channel():
    bindings = [{"domain": "sound", "text": name,
                 "recipe": keyspace.sound_v2_cell_summary(keyspace.sound_v2_ordinal_to_key(ordinal))}
                for name, ordinal in [("Private Tone", 2015), ("Secret Bell", 43)]]
    prompt = "Left channel: sound named Private Tone, right channel: sound named Secret Bell."
    record(prompt, "sound_overlap", bindings, duration=2)
    assert not feedback.priorities()
    record(prompt, "sound_right", bindings, duration=2)
    row, = feedback.priorities()
    assert (row["role"], row["target"]) == ("sound", "43")


def test_timed_stereo_failure_targets_one_channel_in_one_phase():
    bindings = [{"domain": "sound", "text": name,
                 "recipe": keyspace.sound_v2_cell_summary(keyspace.sound_v2_ordinal_to_key(ordinal))}
                for name, ordinal in [("First", 2015), ("Second", 43)]]
    prompt = ("Left channel: sound named First, right channel: sound named Second, "
              "then at 1s left channel: sound named Second, right channel: sound named First.")
    record(prompt, "sound_left_switch_1", bindings, duration=2)
    assert not feedback.priorities()
    record(prompt, "sound_left_2", bindings, duration=2)
    row, = feedback.priorities()
    assert (row["role"], row["target"]) == ("sound", "43")


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("timed", [False, True])
def test_balanced_stereo_probe_preserves_failed_phase_order(monkeypatch, timed):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    bindings = [{"domain": "sound", "text": name, "recipe": keyspace.sound_v2_cell_summary(key)}
                for name, key in [("Chime", "s2.08-4-0-1-0"), ("Reed", "s2.06-3-0-1-0")]]
    prompt = "Left channel: sound named Chime, right channel: sound named Reed."
    if timed:
        prompt = prompt[:-1] + ", then at 1s left channel: sound named Reed, right channel: sound named Chime."
    plan = SimpleNamespace(bindings=bindings, warnings=[], duration=2, spec=SimpleNamespace(render_engine="procedural"))
    suffix = "_2" if timed else ""
    checks = {"sound_" + k + suffix: {"status": "pass"} for k in ("left", "right")}
    checks["sound_overlap" + suffix] = {"status": "fail"}
    feedback.capture(prompt, plan, {"status": "fail", "checks": checks})
    row, = feedback.priorities()
    expected = [b["recipe"]["ordinal"] for b in bindings]
    assert row["role"] == "balanced"
    assert json.loads(row["target"]) == {"stereo": expected[::-1] if timed else expected}
    feedback.balanced_probe(8)
    row, = feedback.priorities()
    assert row["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("kind,fps", [("sequence", 24), ("return", 24), ("swap", 24), ("held", 24),
                                      ("swap", 12), ("swap", 42), ("swap", 60)])
def test_switch_probe_decodes_only_the_two_adjacent_phases(monkeypatch, kind, fps):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    bindings = [{"domain": "sound", "text": name, "recipe": keyspace.sound_v2_cell_summary(key)}
                for name, key in [("Chime", "s2.08-4-0-1-0"), ("Reed", "s2.06-3-0-1-0"),
                                  ("Ring", "s2.07-3-0-1-0")]]
    a, b, c = [v["recipe"]["ordinal"] for v in bindings]
    if kind in ("sequence", "return"):
        prompt = "Sound named Chime, then at 0.75s sound named Reed."
        if kind == "return":
            prompt = prompt[:-1] + ", then at 1.5s sound named Chime."
        expected = {"sequence": [b, a], "cut": 29} if kind == "return" else {"sequence": [a, b], "cut": 18}
        passing = [f"sound_phase_{i}" for i in ((2, 3) if kind == "return" else (1, 2))]
        failed = ["sound_switch_2" if kind == "return" else "sound_switch"]
    else:
        prompt = ("Left channel: sound named Chime, right channel: sound named Reed, "
                  "then at 0.75s left channel: sound named Reed, right channel: sound named Chime.")
        if kind == "held":
            prompt = prompt[:-1] + ", then at 1.5s left channel: sound named Ring, right channel: sound named Chime."
        expected = {"stereo": [b, a, c, a], "cut": 29} if kind == "held" else {"stereo": [a, b, b, a], "cut": 18}
        passing = [f"sound_{s}_{i}" for s in ("left", "right", "overlap")
                   for i in ((2, 3) if kind == "held" else (1, 2))]
        failed = ["sound_left_switch_2"] if kind == "held" else ["sound_left_switch_1", "sound_right_switch_1"]
    plan = SimpleNamespace(bindings=bindings[::-1], warnings=[], duration=2, spec=SimpleNamespace(render_engine="procedural"))
    checks = {key: {"status": "fail"} for key in failed}
    checks.update({key: {"status": "pass"} for key in passing})
    if fps != 24:
        expected.update(fps=fps, cut=round(.75*fps))
    feedback.capture(prompt, plan, {"status": "fail", "checks": checks, "fps": fps})
    row, = feedback.priorities()
    assert row["role"] == "balanced" and json.loads(row["target"]) == expected
    feedback.balanced_probe(8)
    row, = feedback.priorities()
    assert row["outcome"] == "hit"
    assert feedback.delivery_outcomes()[0]["awaiting"] == 1


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("kind", ["sequence", "stereo", "isolated"])
def test_adjacent_sound_failures_share_one_decoded_probe(monkeypatch, kind):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    bindings = [{"domain": "sound", "text": name, "recipe": keyspace.sound_v2_cell_summary(key)}
                for name, key in [("Chime", "s2.08-4-0-1-0"), ("Reed", "s2.06-3-0-1-0"),
                                  ("Ring", "s2.07-3-0-1-0")]]
    a, b, c = [item["recipe"]["ordinal"] for item in bindings]
    expected = {"cuts": [18, 36]}
    if kind == "stereo":
        prompt = ("Left channel: sound named Chime, right channel: sound named Reed, "
                  "then at 0.75s left channel: sound named Reed, right channel: sound named Chime, "
                  "then at 1.5s left channel: sound named Ring, right channel: sound named Chime.")
        expected[kind] = [a, b, b, a, c, a]
        passing = [f"sound_{s}_{i}" for s in ("left", "right", "overlap") for i in (1, 2, 3)]
        failed = ["sound_right_switch_1", "sound_left_switch_2"]
    elif kind == "isolated":
        prompt = ("Right channel only: sound named Chime, then at 0.75s left channel only: sound named Chime, "
                  "then at 1.5s right channel only: sound named Chime.")
        expected.update(isolated=[a, a, a], sides=["right", "left", "right"])
        passing, failed = [], ["channel_isolation"]
    else:
        prompt = "Sound named Chime, then at 0.75s sound named Reed, then at 1.5s sound named Chime."
        expected[kind] = [a, b, a]
        passing = [f"sound_phase_{i}" for i in (1, 2, 3)]
        failed = ["sound_switch_1", "sound_switch_2"]
    plan = SimpleNamespace(bindings=bindings, warnings=[], duration=2, spec=SimpleNamespace(render_engine="procedural"))
    checks = {key: {"status": "pass"} for key in passing}
    checks.update({key: {"status": "fail"} for key in failed})
    feedback.capture(prompt, plan, {"status": "fail", "checks": checks})
    row, = feedback.priorities()
    assert json.loads(row["target"]) == expected
    original = feedback._probe_hit

    def check_identity(fields, report):
        result = json.loads(json.dumps(report))
        assert result["soundRequest"] == {k: v for k, v in expected.items() if k != "cuts"}
        for i in range(len(fields[kind])):
            altered = fields[kind].copy()
            altered[i] += 1
            assert not original({**fields, kind: altered}, result)
        if kind == "isolated":
            assert not original(dict(fields, sides=["right", "right", "right"]), result)
        assert not original(fields, dict(result, soundRequest=None))
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_identity)
    feedback.balanced_probe(8)
    row, = feedback.priorities()
    assert row["outcome"] == "hit" and row["attempts"] == 1


def test_switch_probe_skips_short_or_unverified_phases():
    cells = [keyspace.sound_v2_cell_summary(key)["bins"] for key in ("s2.08-4-0-1-0", "s2.06-3-0-1-0")]
    wants = {"sound_cells": cells, "sound_times": [.1]}
    checks = {f"sound_phase_{i}": {"status": "pass"} for i in (1, 2)}
    assert not list(feedback._switch_targets(wants, 2, checks, {"sound_switch"}))
    wants["sound_times"] = [1]
    checks["sound_phase_2"]["status"] = "unsupported"
    assert not list(feedback._switch_targets(wants, 2, checks, {"sound_switch"}))


def test_probe_splits_short_runs_and_does_not_bridge_a_good_switch():
    cells = [keyspace.sound_v2_cell_summary(key)["bins"] for key in ("s2.08-4-0-1-0", "s2.06-3-0-1-0")]
    checks = {f"sound_phase_{i}": {"status": "pass"} for i in range(1, 5)}
    wants = {"sound_cells": (cells*2)[:3], "sound_times": [1, 1.125]}
    failed = {"sound_switch_1", "sound_switch_2"}
    pairs = [json.loads(target) for _, target in feedback._switch_targets(wants, 2, checks, failed)]
    assert pairs == [{"sequence": [4356, 3268], "cut": 43}, {"sequence": [3268, 4356], "cut": 6}]
    wants.update(sound_cells=cells*2, sound_times=[.5, 1., 1.75])
    failed = {"sound_switch_1", "sound_switch_3"}
    pairs = [json.loads(target) for _, target in feedback._switch_targets(wants, 2, checks, failed)]
    assert [pair["cut"] for pair in pairs] == [24, 36]


def test_probe_requires_every_stereo_phase_and_each_changing_side():
    fields = {"stereo": [1, 2, 2, 1, 3, 1], "cuts": [18, 36]}
    keys = ["stereo_channels", "audio_duration", "sound_continuity", "video_frames"]
    keys.extend(f"sound_{s}_{i}" for s in ("left", "right", "overlap") for i in (1, 2, 3))
    checks = {key: {"status": "pass"} for key in keys}
    for key, frame in (("sound_left_switch_1", 18), ("sound_right_switch_1", 18), ("sound_left_switch_2", 36)):
        checks[key] = {"status": "pass", "expected": {"frame": frame}}
    report = {"status": "pass", "checks": checks, "frames": 48, "fps": 24,
              "soundRequest": {"stereo": [1, 2, 2, 1, 3, 1]}}
    assert feedback._probe_hit(fields, report)
    assert not feedback._probe_hit(dict(fields, stereo=[2, 1, 2, 1, 3, 1]), report)
    assert not feedback._probe_hit(dict(fields, cuts=[18]), report)
    for missing in checks:
        partial = {k: v for k, v in checks.items() if k != missing}
        assert not feedback._probe_hit(fields, dict(report, checks=partial))
    checks["sound_left_switch_2"]["expected"]["frame"] = 18
    assert not feedback._probe_hit(fields, report)


def test_switch_probe_cannot_pass_with_missing_or_retimed_evidence():
    fields = {"sequence": [4356, 3268], "cut": 18}
    checks = {k: {"status": "pass"} for k in ("video_frames", "audio_duration", "sound_continuity", "sound_phase_1", "sound_phase_2")}
    result = {"status": "pass", "checks": checks, "fps": 24, "frames": 48,
              "soundRequest": {"sequence": [4356, 3268]}}
    assert not feedback._probe_hit(fields, result)
    checks["sound_switch"] = {"status": "pass", "expected": {"frame": 24}}
    assert not feedback._probe_hit(fields, result)
    checks["sound_switch"]["expected"]["frame"] = 18
    assert feedback._probe_hit(fields, result)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("fps", [12, 20, 30, 42, 48, 50, 60])
def test_audio_probe_preserves_delivery_rate_and_followup(monkeypatch, fps):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    bindings = [{"domain": "sound", "text": name, "recipe": keyspace.sound_v2_cell_summary(key)}
                for name, key in [("Chime", "s2.08-4-0-1-0"), ("Reed", "s2.06-3-0-1-0")]]
    plan = SimpleNamespace(bindings=bindings, warnings=[], duration=2, spec=SimpleNamespace(render_engine="procedural"))
    prompt = "Sound named Chime, then at 0.75s sound named Reed."
    checks = {k: {"status": "pass"} for k in ("sound_phase_1", "sound_phase_2")}
    checks["sound_switch"] = {"status": "fail"}
    feedback.capture(prompt, plan, {"status": "fail", "fps": float(fps), "checks": checks})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["fps"] == fps and fields["cut"] == round(.75*fps)
    reports = []
    probe_hit = feedback._probe_hit

    def observe(target, result):
        reports.append(result)
        return probe_hit(target, result)

    monkeypatch.setattr(feedback, "_probe_hit", observe)
    feedback.balanced_probe(8)
    row, = feedback.priorities()
    result, = reports
    assert result["fps"] == fps and result["frames"] == 2*fps
    assert result["checks"]["sound_switch"]["expected"]["frame"] == fields["cut"]
    assert result["status"] == "pass", result["checks"]
    assert row["outcome"] == "hit"
    feedback.capture(prompt, plan, {"status": "pass", "fps": 24, "checks": {}})
    assert feedback.delivery_outcomes()[0]["awaiting"] == 1
    feedback.capture(prompt, plan, {"status": "pass", "fps": fps, "checks": {}})
    assert feedback.delivery_outcomes()[0]["passed"] == 1
    feedback.capture(prompt, plan, {"status": "pass", "fps": 24, "checks": {}})
    assert feedback.recovery_outcomes()[0]["one_pass"] == 1


def test_joint_audio_queue_keeps_rates_distinct_and_bounded():
    bindings = [{"domain": "sound", "text": name, "recipe": keyspace.sound_v2_cell_summary(key)}
                for name, key in [("Pipe", "s2.08-4-0-1-1"), ("Reed", "s2.06-3-0-1-1")]]
    plan = SimpleNamespace(bindings=bindings, warnings=[], duration=2, spec=SimpleNamespace(render_engine="procedural"))
    prompt = "Mono mix: sound named Pipe, plus sound named Reed."
    checks = {k: {"status": "pass"} for k in ("sound_layer_1", "sound_layer_2")}
    checks["sound_tone_isolation"] = {"status": "fail"}
    for fps in (24, 60, 60., 11, 29.97, 120):
        feedback.capture(prompt, plan, {"status": "fail", "fps": fps, "checks": checks})
    rows = feedback.priorities()
    assert {json.loads(r["target"]).get("fps", 24): r["demand"] for r in rows} == {24: 1, 60: 2}


def test_third_mono_layer_failure_selects_only_its_cell():
    bindings = [{"domain": "sound", "text": name, "recipe": keyspace.sound_v2_cell_summary(key)}
                for name, key in [("Pipe", "s2.08-4-0-1-1"), ("Reed", "s2.06-2-0-1-0"),
                                  ("Whistle", "s2.07-6-0-1-3")]]
    prompt = "Mono mix: sound named Pipe, plus sound named Reed, plus sound named Whistle."
    record(prompt, "sound_layer_3", bindings[::-1], duration=2)
    row, = feedback.priorities()
    assert (row["role"], row["target"]) == ("sound", str(bindings[2]["recipe"]["ordinal"]))


def test_mono_layer_failure_selects_only_its_cell():
    bindings = [{"domain": "sound", "text": name, "recipe": keyspace.sound_v2_cell_summary(key)}
                for name, key in [("Reed", "s2.06-2-0-1-0"), ("Bell", "s2.07-5-0-1-2")]]
    prompt = "Mono mix: sound named Reed, plus sound named Bell."
    record(prompt, "sound_mix", bindings, duration=2)
    assert not feedback.priorities()
    record(prompt, "sound_band_coverage", bindings, duration=2)
    assert not feedback.priorities()
    record(prompt, "sound_layer_2", bindings, duration=2)
    row, = feedback.priorities()
    assert (row["role"], row["target"]) == ("sound", str(bindings[1]["recipe"]["ordinal"]))


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("count,failed,fps,broadband", [
    (2, "sound_tone_isolation", 21, False), (6, "sound_tone_isolation", 30, False),
    (6, "sound_tone_isolation", 21, False), (2, "sound_tone_isolation", 20, False),
    (2, "sound_mix", 24, False), (3, "sound_band_coverage", 24, False),
    (3, "sound_tone_isolation", 60, False), (2, "sound_continuity", 30, False),
    (3, "sound_layer_continuity", 30, False),
    (6, "sound_mix", 24, False), (4, "sound_tone_isolation", 60, False),
    (3, "sound_mix", 12, True), (3, "sound_band_coverage", 60, True),
    (4, "sound_band_coverage", 21, True), (6, "sound_mix", 60, True),
])
def test_balanced_mono_probe_uses_only_cell_ids_and_records_delivery(monkeypatch, count, failed, fps, broadband):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    names = ("Secret Chime", "Private Reed", "Quiet Whistle", "Glass Note", "Bass Note", "Sky Bell")[:count]
    keys = ("s2.08-4-0-1-1", "s2.06-3-0-1-1", "s2.07-4-0-1-2",
            "s2.07-5-0-1-2", "s2.06-2-0-1-0", "s2.07-6-0-1-3")[:count]
    if count == 6 and fps == 30:
        keys = ("s2.08-5-0-2-2", "s2.07-6-0-1-3", "s2.06-5-0-1-2",
                "s2.06-6-0-2-3", "s2.08-4-0-1-1", "s2.07-3-0-1-1")
    if count == 6 and fps == 21:
        keys = ("s2.08-5-0-2-2", "s2.07-6-0-1-3", "s2.06-5-0-1-2",
                "s2.06-6-0-2-3", "s2.07-5-0-1-2", "s2.08-6-0-2-3")
    if count == 2 and fps == 20:
        keys = ("s2.08-5-0-1-2", "s2.05-5-0-2-2")
    if count == 2 and fps == 21:
        keys = ("s2.08-5-0-2-2", "s2.06-5-0-1-2")
    if broadband:
        if count == 3:
            keys = ("s2.08-5-3-1-2", "s2.07-3-0-1-1", "s2.06-2-0-1-0")
        else:
            keys = ("s2.08-6-3-1-3", *keys[:count-1])
    bindings = [{"domain": "sound", "text": name, "recipe": keyspace.sound_v2_cell_summary(key)}
                for name, key in zip(names, keys)]
    plan = SimpleNamespace(bindings=bindings[::-1], warnings=[], duration=2,
                           spec=SimpleNamespace(render_engine="procedural"))
    checks = {f"sound_layer_{i+1}": {"status": "pass"} for i in range(count)}
    checks[failed] = {"status": "fail"}
    for order in (names, names[::-1]):
        prompt = "Mono mix: " + ", plus ".join(f"sound named {name}" for name in order) + "."
        feedback.capture(prompt, plan, {"status": "fail", "checks": checks, "fps": fps})
    row, = feedback.priorities()
    assert row["role"] == "balanced" and row["demand"] == 2
    fields = json.loads(row["target"])
    expected = {"mono_mix": sorted(keyspace.sound_v2_key_to_ordinal(key) for key in keys)}
    if fps != 24:
        expected["fps"] = fps
    assert fields == expected
    assert all(name not in feedback._probe_prompt(fields) for name in names)
    feedback.balanced_probe(7)
    assert feedback.priorities()[0]["attempts"] == 0
    feedback.balanced_probe(8)
    row, = feedback.priorities()
    assert row["outcome"] == "hit" and row["attempts"] == 1
    feedback.capture(prompt, plan, {"status": "pass", "checks": {}, "fps": fps})
    outcome, = feedback.delivery_outcomes()
    assert outcome["passed"] == 1 and outcome["awaiting"] == 1


def test_mono_probe_requires_independent_evidence_for_all_layers():
    fields = {"mono_mix": [123, 456]}
    checks = {k: {"status": "pass"} for k in ("mono_channels", "audio_duration", "sound_continuity", "video_frames",
              "sound_band_coverage", "sound_tone_isolation", "sound_layer_continuity", "sound_layer_1", "sound_layer_2", "sound_mix")}
    report = {"status": "pass", "checks": checks, "fps": 24, "frames": 48,
              "soundRequest": {"mono_mix": [123, 456]}}
    assert feedback._probe_hit(fields, report)
    assert not feedback._probe_hit(dict(fields, mono_mix=[123, 457]), report)
    assert not feedback._probe_hit(fields, dict(report, soundRequest=None))
    assert not feedback._probe_hit(dict(fields, fps=60), report)
    assert not feedback._probe_hit(fields, dict(report, frames=47))
    for missing in checks:
        partial = {k: v for k, v in checks.items() if k != missing}
        assert not feedback._probe_hit(fields, dict(report, checks=partial))


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("timed", [True, False])
def test_isolated_probe_keeps_side_and_transition(monkeypatch, timed):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    labels = [("Chime", "s2.08-4-0-1-0"), ("Reed", "s2.06-3-0-1-0")]
    bindings = [dict(domain="sound", text=name, recipe=keyspace.sound_v2_cell_summary(key))
                for name, key in labels]
    prompt = "Right channel only: sound named Chime"
    checks = {"channel_isolation": {"status": "fail"}, "sound_cell": {"status": "fail"}}
    if timed:
        prompt += ", then at 1.25s sound named Reed"
        checks = {"sound_switch": {"status": "fail"}, "sound_phase_1": {"status": "pass"},
                  "sound_phase_2": {"status": "pass"}}
    plan = SimpleNamespace(bindings=bindings, warnings=[], duration=2, spec=SimpleNamespace(render_engine="procedural"))
    feedback.capture(prompt + ".", plan, {"status": "fail", "checks": checks})
    row, = feedback.priorities()
    ids = [b["recipe"]["ordinal"] for b in bindings]
    fields = {"isolated": ids, "cut": 30, "side": "right"} if timed else {"isolated": ids[:1], "side": "right"}
    assert row["role"] == "balanced" and json.loads(row["target"]) == fields
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_replay_only_the_leaking_channel_transition(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    cell = keyspace.sound_v2_cell_summary("s2.08-4-0-1-0")
    bindings = [dict(domain="sound", text="Chime", recipe=cell)]
    prompt = ("Right channel only: sound named Chime, then at 0.5s left channel only: sound named Chime, "
              "then at 1.5s right channel only: sound named Chime.")
    plan = SimpleNamespace(bindings=bindings, warnings=[], duration=2, spec=SimpleNamespace(render_engine="procedural"))
    checks = {"channel_isolation": {"status": "fail", "observed": [0, 0, 900]}}
    feedback.capture(prompt, plan, {"status": "fail", "checks": checks})
    row, = feedback.priorities()
    assert json.loads(row["target"]) == {"isolated": [cell["ordinal"]]*2, "side": "left",
                                         "nextSide": "right", "cut": 32}
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


def test_conflicting_aliases_cannot_queue_arbitrary_cells():
    bindings = [{"domain": "sound", "text": "Glass Chime",
                 "recipe": keyspace.sound_v2_cell_summary(keyspace.sound_v2_ordinal_to_key(n))}
                for n in (2015, 43)]
    record("Sound named Glass Chime.", "sound_cell", bindings)
    record("Winter Veil.", "falling_snow", [
        dict(domain="semantic", target="setting", text="Winter Veil", value="snow"),
        dict(domain="interpretation", target="setting", text="Winter Veil", value="rain")])
    assert not feedback.priorities()


def test_returning_sound_failure_queues_only_the_returned_cell():
    labels = [("First", 2015), ("Second", 43), ("First", 2015)]
    bindings = [{"domain": "sound", "text": name,
                 "recipe": keyspace.sound_v2_cell_summary(keyspace.sound_v2_ordinal_to_key(ordinal))}
                for name, ordinal in labels]
    prompt = "Sound named First, then at 1s sound named Second, then at 2s sound named First."
    record(prompt, "sound_switch_2", bindings, duration=3)
    assert not feedback.priorities()
    record(prompt, "sound_phase_3", bindings, duration=3)
    row, = feedback.priorities()
    assert (row["role"], row["target"]) == ("sound", "2015")


def test_language_privacy_and_semantic_probe():
    prompt = "A personal request in a wooded glade"
    record(prompt, "unmeasured_prompt", [{"domain": "interpretation", "target": "setting",
                                         "value": "forest"}], "unsupported")
    assert "personal" not in json.dumps(feedback.priorities())
    items = ["new brief", prompt]
    assert feedback.prioritize_language(items, str) == [prompt, "new brief"]
    feedback.language_processed(prompt)
    assert feedback.prioritize_language(items, str) == items
    batch, probe = feedback.semantic_probe(["a", "b", "c"], set())
    assert "forest" in batch[0] and len(batch) == 3
    feedback.semantic_result(probe, batch[0], SimpleNamespace(setting="city"))
    assert next(x for x in feedback.priorities() if x["role"] == "semantic")["outcome"] == "miss"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("silent", [False, True])
def test_studio_bounce_probe_requires_exact_motion_and_sound(monkeypatch, silent):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = "A glossy Private Ember ball bounces twice to the left"
    prompt += ". No sound." if silent else " with progressively quieter impact sounds."
    prompt += " Warm light from the right. Fixed camera."
    cfg = {"render": {"engine": "photoreal"}, "registry_mappings": [
        dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18)]}
    plan = compile_scene_plan(prompt, 2, config=cfg, seed=8)
    for reason in ("bounces", "light_side", "finish", "silence" if silent else "impact_sync"):
        feedback.capture(prompt, plan, {"status": "fail", "fps": 30, "checks": {reason: {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields == dict(count=2, direction="left", colors=["#f03012"], studio=True, fps=30,
                          light_side="right", light_cast="warm", finish="glossy", silence=silent,
                          impact=not silent, quieter=not silent)
    original = feedback._probe_hit

    def check_bounce(fields, result):
        for key, value in dict(direction="right", count=3, impact=silent, quieter=silent, silence=not silent,
                               fps=24, colors=["blue"], finish="matte", light_side="left").items():
            assert not original({**fields, key: value}, result)
        audio = ["silence"] if silent else ["impact_sync", "audible_impacts", "decreasing_energy"]
        for key in ["bounces", "direction", "ball_hue_shape", "fixed_background", "finish", *audio]:
            assert not original(fields, dict(result, checks={k: c for k, c in result["checks"].items() if k != key}))
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_bounce)
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("sized", [False, True])
def test_timed_bounce_retries_keep_relative_contacts(monkeypatch, sized):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = "A blue ball bounces twice to the left at 1s and 3s with impact sounds."
    if sized:
        prompt += " Diameter 20% of frame width."
    reason = "diameter" if sized else "bounce_timing"
    record(prompt.replace("1s", "0.1s"), reason, duration=4)
    assert not feedback.priorities()
    record(prompt, reason, duration=4)
    row, = feedback.priorities()
    assert json.loads(row["target"])["bounceFrames"] == [12, 36]
    original = feedback._probe_hit

    def check_contacts(fields, result):
        if sized:
            assert fields["diameter"] == .2
            assert not original(dict(fields, diameter=.21), result)
            assert not original(fields, dict(result, checks=dict(result["checks"], diameter={})))
        assert not original(dict(fields, bounceFrames=[13, 36]), result)
        assert not original(fields, dict(result, checks=dict(result["checks"], bounce_timing={})))
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_contacts)
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_weather_bounce_retry_preserves_impact_sync(monkeypatch):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = ("A glossy red ball bounces twice to the left at 0.5s and 1.5s in the rain "
              "with progressively quieter impact sounds. Warm light from the right. "
              "Diameter 18% of frame width. Fixed camera.")
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": "photoreal"}}, seed=8)
    for reason in ("falling_rain", "impact_sync", "bounces"):
        feedback.capture(prompt, plan, {"status": "fail", "fps": 12, "checks": {reason: {"status": "fail"}}})
    row, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    fields = json.loads(row["target"])
    assert fields["weather"] == "rain" and fields["bounceFrames"] == [6, 18]
    original = feedback._probe_hit

    def check_retry(target, result):
        assert not original(dict(target, weather="snow"), result)
        assert not original({k: v for k, v in target.items() if k != "weather"}, result)
        for key in ("falling_rain", "fixed_background", "impact_sync", "bounce_timing"):
            assert not original(target, dict(result, checks={k: v for k, v in result["checks"].items() if k != key}))
        return original(target, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_retry)
    feedback.balanced_probe(8)
    assert next(r for r in feedback.priorities() if r["role"] == "balanced")["outcome"] == "hit"


def test_legacy_bounce_requires_evidence():
    fields = dict(count=2, direction="right", impact=False, quieter=False)
    assert feedback._probe_prompt(fields) == "A red ball bounces twice to the right. Fixed camera."
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": {}})


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_balanced_probe_runs_offline_without_requeue(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    record("A blue ball bounces twice to the right.", "direction")
    feedback.balanced_probe(1)
    assert feedback.priorities()[0]["attempts"] == 0
    feedback.balanced_probe(8)
    rows = feedback.priorities()
    assert len(rows) == 1 and rows[0]["outcome"] == "hit"
    assert feedback.delivery_outcomes()[0]["awaiting"] == 1


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("prompt,reason,kind", [
    ("A red ball orbits a blue ball twice counterclockwise.", "orbit_turns", "orbit"),
    ("A red ball orbits a blue cube twice clockwise with a radius of 28.5%.", "orbit_distance", "orbit"),
    ("A red ball passes behind a blue ball.", "occlusion", "crossing"),
    ("A red ball hits a green ball at 1s, which hits a blue ball at 2.8s with impact sounds.",
     "contact_timing", "collision"),
    ("A blue ball hits a red ball with an impact sound.", "impact_sync", "collision"),
    ("A red ball strikes a green ball, which hits a blue ball with impact sounds.", "three_subjects", "collision"),
    ("A red ball hits a green ball, which hits a blue ball, which hits a yellow ball, "
     "which hits a cyan ball, which hits a magenta ball with impact sounds.", "group_visibility", "collision"),
    ("A red ball moves right while a blue ball moves left.", "direction_1", "tracks"),
    ("A red cube moves down, then a blue ball moves up.", "direction_2", "tracks"),
    ("A red cube moves right while a blue ball moves left.", "two_subjects", "tracks"),
    ("A red ball follows a blue cube to the left with centers 30% apart.", "follow_spacing", "following"),
    ("A red ball follows a blue ball.", "follow_order", "following"),
    ("A red ball follows a blue cube up with centers 36% apart.", "follow_motion", "following"),
    ("A red ball above a blue cube with centers 40% apart.", "position_spacing", "placement"),
    ("A red cube right of a blue ball.", "relative_position", "placement"),
    ("A red ball passes behind a blue cube.", "occlusion", "crossing"),
    ("A red cube passes in front of a blue ball.", "crossing_continuity", "crossing"),
    ("A red ball passes behind a blue cube from bottom to top at 1.5s.", "crossing_direction", "crossing"),
    ("A red ball passes behind a blue cube at 1.25s.", "crossing_timing", "crossing"),
    ("A red cube orbits a blue cube.", "orbit_turns", "orbit"),
    ("A red cube orbits a red ball.", "orbit_center", "orbit"),
    ("A red ball moves left, then at 1.5 seconds a blue ball moves right.", "motion_timing", "tracks"),
    ('A red cube named "Private" and a blue ball named "Guest". '
     '"Guest" moves right, then at 1s "Private" moves left, then "Guest" moves left.',
     "motion_timing", "tracks"),
])
def test_group_probe_decodes_required_checks_without_replaying_brief(monkeypatch, prompt, reason, kind):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    record(prompt + " Private details.", reason, duration=4)
    rows = feedback.priorities()
    assert len(rows) == 1 and rows[0]["role"] == "balanced"
    fields = json.loads(rows[0]["target"])
    assert fields["group"] == kind and "private" not in str(fields).lower()
    if "cube" in prompt:
        assert fields["boxes"] == ["red cube" in prompt, "blue cube" in prompt]
        assert feedback._probe_prompt(fields).count("box") == prompt.count("cube")
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": {}})
    if reason == "orbit_distance":
        assert fields["radius"] == .285
        checks = {key: {"status": "pass"} for key in feedback._GROUP_CHECKS["orbit"]}
        checks["orbit_distance"] = {"status": "pass", "expected": .27}
        assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    if reason == "position_spacing":
        assert fields["position"] == "above" and fields["separation"] == .4
    if reason == "follow_motion":
        assert fields["heading"] == "up" and fields["separation"] == .36
    if reason == "follow_spacing":
        assert fields["heading"] == "left" and fields["separation"] == .30
    if reason == "crossing_direction":
        assert fields["crossingRoute"] == "bottom to top" and fields["crossingFrame"] == 18
    if reason == "crossing_timing":
        assert fields["crossingFrame"] == 15
    if reason == "contact_timing":
        assert fields["contacts"] == [12, 34]
    if "1.5 seconds" in prompt:
        assert fields["frame"] == 18
    feedback.balanced_probe(8)
    row, = feedback.priorities()
    assert row["outcome"] == "hit" and row["attempts"] == 1
    assert feedback.delivery_outcomes()[0]["awaiting"] == 1


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("prompt,kind", [
    ("A Private Ember ball passes in front of a mirror white cube.", "face_pass"),
    ("A red cube orbits a mirror white ball once counterclockwise.", "mirror_orbit"),
    ("A red ball orbits a mirror white ball once clockwise.", "mirror_orbit"),
    ("A red ball orbits a mirror white ball once clockwise with a radius of 28%.", "mirror_orbit"),
])
def test_mirror_probe_requires_decoded_motion(monkeypatch, prompt, kind):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    cfg = {"render": {"engine": "photoreal"}, "registry_mappings": [
        dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18)]}
    plan = compile_scene_plan(prompt, 2, config=cfg, seed=42)
    feedback.capture(prompt, plan, {"status": "fail", "checks": {"moving_reflection": {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["group"] == kind and "private" not in row["target"].lower()
    if kind == "face_pass":
        assert fields["colors"] == ["#f03012"]
    elif "cube" in prompt:
        assert fields["boxes"][0] and fields["rotation"] == "counterclockwise"
    required = feedback._GROUP_CHECKS[kind] | {"fixed_background"}
    for missing in ("moving_reflection", "fixed_background"):
        checks = {k: {"status": "pass"} for k in required - {missing}}
        assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"
    assert feedback.delivery_outcomes()[0]["awaiting"] == 1
    feedback.capture(prompt, plan, {"status": "pass", "checks": {"moving_reflection": {"status": "pass"}}})
    assert feedback.delivery_outcomes()[0]["passed"] == 1


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("softness", ["", "hard "])
def test_box_light_probe_preserves_shape_and_registry_color(monkeypatch, softness):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    config = {"render": {"engine": "photoreal"}, "registry_mappings": [
        dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18)]}
    prompt = f"A Private Ember cube. Warm {softness}light from the right."
    plan = compile_scene_plan(prompt, 2, config=config)
    failed = "shadow_softness" if softness else "light_cast"
    feedback.capture(prompt, plan, {"status": "fail", "checks": {failed: {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields == {"box": True, "light_side": "right", "light_cast": "warm", "colors": ["#f03012"],
                      **({"shadow_softness": "hard"} if softness else {})}
    checks = {k: {"status": "pass"} for k in ("ball_hue_shape", "fixed_background", "light_side", "light_cast")}
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_light_probe_requires_studio_and_direction(monkeypatch):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = "A green ball moves right. Light from the left."
    record(prompt, "light_side")
    assert feedback.priorities() == []
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": "photoreal"}})
    feedback.capture(prompt, plan, {"status": "fail", "checks": {"light_side": {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields == {"light_side": "left", "colors": ["green"], "travel": "right", "studio": True}
    checks = {k: {"status": "pass"} for k in ("ball_hue_shape", "fixed_background")}
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"
    assert feedback.delivery_outcomes()[0]["awaiting"] == 1


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("light", ["", " Light from the right."])
@pytest.mark.parametrize("shape", ["ball", "cube"])
def test_finish_probe_keeps_light_and_discards_alias(monkeypatch, light, shape):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = f"A glossy Private Ember {shape}." + light
    cfg = {"render": {"engine": "photoreal"}, "registry_mappings": [
        dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18)]}
    plan = compile_scene_plan(prompt, 2, config=cfg)
    feedback.capture(prompt, plan, {"status": "fail", "checks": {"finish": {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields == {"finish": "glossy", "colors": ["#f03012"], **({"light_side": "right"} if light else {}),
                      **({"box": True} if shape == "cube" else {})}
    checks = {k: {"status": "pass"} for k in ("ball_hue_shape", "fixed_background", "light_side", "light_cast")}
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"
    assert feedback.delivery_outcomes()[0]["awaiting"] == 1


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("failed", ["direction", "box_hue_shape", "finish", "light_side", "light_cast"])
def test_moving_studio_retry_needs_same_appearance_and_motion(monkeypatch, failed):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = "A polished Private Ember cube moves right. Warm light from the left. Fixed camera."
    cfg = {"render": {"engine": "photoreal"}, "registry_mappings": [
        dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18)]}
    plan = compile_scene_plan(prompt, 2, config=cfg)
    feedback.capture(prompt, plan, {"status": "fail", "checks": {failed: {"status": "fail"}}})
    row, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    fields = json.loads(row["target"])
    assert fields == dict(studio=True, box=True, colors=["#f03012"], finish="polished",
                          light_side="left", light_cast="warm", travel="right")
    original = feedback._probe_hit

    def check_controls(fields, result):
        assert "Private" not in json.dumps(result["appearanceRequest"])
        assert not original(fields, dict(result, appearanceRequest=None))
        assert not original(fields, dict(result, frames=47))
        assert not original(fields, dict(result, fps=25))
        assert not original({k: v for k, v in fields.items() if k != "travel"}, result)
        for key, value in dict(travel="left", finish="matte", light_side="right", light_cast="cool",
                               colors=["red"], box=False).items():
            assert not original({**fields, key: value}, result)
        assert not original(fields, dict(result, checks=dict(result["checks"], direction={})))
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_controls)
    feedback.balanced_probe(8)
    assert next(r for r in feedback.priorities() if r["role"] == "balanced")["outcome"] == "hit"


def test_mirror_probe_skips_fallback_and_rough_surface():
    from src.creation.plan import compile_scene_plan

    prompt = "A red ball orbits a mirror white ball."
    record(prompt, "moving_reflection")
    prompt += " Roughness 0.7."
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": "photoreal"}})
    feedback.capture(prompt, plan, {"status": "fail", "checks": {"moving_reflection": {"status": "fail"}}})
    assert feedback.priorities() == []


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_registry_group_replay_uses_only_numeric_color(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    record("A Private Ocean ball moves right while a red ball moves left.", "motion_timing", [
        {"domain": "color", "name": "Private Ocean", "rgb": [14, 70, 121]}])
    row, = feedback.priorities()
    assert json.loads(row["target"])["colors"] == ["#0e4679", "red"]
    assert "private" not in str(row).lower()
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_camera_pan_probe_retains_side_without_alias(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    bindings = [{"domain": "interpretation", "target": "setting", "text": "Private Vale", "value": "city"}]
    record("Private Vale. Camera pans left.", "camera_pan", bindings)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields == {"skyline": True, "pan": "left"}
    checks = {k: {"status": "pass"} for k in ("skyline", "fixed_background")}
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"
    assert feedback.delivery_outcomes()[0]["awaiting"] == 1


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("subject", ["A glossy red ball moves right",
                                     "A red ball moves right while a green cube moves left",
                                     "A red ball orbits a green cube once clockwise"])
def test_starfield_pan_retry_keeps_camera_and_subjects(monkeypatch, subject):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = subject + " in space. Camera pans left."
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": "photoreal"}}, seed=8)
    feedback.capture(prompt, plan, {"status": "fail", "fps": 24, "checks": {"camera_pan": {"status": "fail"}}})
    row, = feedback.priorities()
    target = json.loads(row["target"])
    assert target["studio"] and target["pan"] == "left"
    assert target.get("starfield") or target["landscape"] == "starfield"
    original = feedback._probe_hit

    def check_retry(fields, result):
        for key in ("starfield", "camera_pan", "video_frames"):
            checks = {k: v for k, v in result["checks"].items() if k != key}
            assert not original(fields, dict(result, checks=checks))
        assert not original(dict(fields, pan="right"), result)
        assert not original(dict(fields, colors=["blue"] * len(fields["colors"])), result)
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_retry)
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("side", ["right", "up", "down"])
def test_starfield_tracking_probe_requires_subject_lock(monkeypatch, side):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = f"A glossy red cube moves {side} in space. Follow the cube. Light from the left."
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": "photoreal"}}, seed=8)
    feedback.capture(prompt, plan, {"status": "fail", "fps": 12, "checks": {"camera_tracking": {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields == dict(starfield=True, studio=True, tracking=True, pan=side, travel=side,
                          finish="glossy", light_side="left", box=True, colors=["red"], fps=12)
    original = feedback._probe_hit

    def check_retry(fields, result):
        for key in ("starfield", "camera_pan", "camera_tracking", "direction", "finish", "light_side"):
            checks = {k: v for k, v in result["checks"].items() if k != key}
            assert not original(fields, dict(result, checks=checks))
        assert not original({k: v for k, v in fields.items() if k != "tracking"}, result)
        assert not original(dict(fields, pan="left"), result)
        assert not original(dict(fields, travel="left"), result)
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_retry)
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("engine,fps", [("photoreal", 12), ("procedural", 60)])
def test_ocean_retry_preserves_rate_and_checks_sky(monkeypatch, engine, fps):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = "Private Vale. Fixed camera."
    config = {"render": {"engine": engine}, "registry_mappings": [
        dict(domain="semantic", key="private", target="setting", name="Private Vale", value="ocean")]}
    plan = compile_scene_plan(prompt, 2, config=config, seed=8)
    feedback.capture(prompt, plan, {"status": "fail", "fps": fps, "checks": {"ocean": {"status": "fail"}}})
    rows = {row["role"]: row for row in feedback.priorities()}
    assert json.loads(rows["semantic"]["target"]) == ["setting", "ocean"]
    assert json.loads(rows["balanced"]["target"]) == dict(ocean=True, studio=engine == "photoreal", fps=fps)
    original = feedback._probe_hit

    def check_retry(fields, result):
        for key in ("ocean", "video_frames", "audio_duration", "fixed_background"):
            checks = {k: v for k, v in result["checks"].items() if k != key}
            assert not original(fields, dict(result, checks=checks))
        assert not original(dict(fields, fps=24), result)
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_retry)
    feedback.balanced_probe(8)
    assert next(r for r in feedback.priorities() if r["role"] == "balanced")["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_ocean_foreground_probe_rejects_partial_evidence(monkeypatch):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = ("A glossy red cube moves down in the ocean. Light from the right. "
              "Fixed camera. Width 22% of frame width.")
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": "photoreal"}}, seed=8)
    for failure in ("ocean", "direction", "finish"):
        feedback.capture(prompt, plan, {"status": "fail", "fps": 12, "checks": {failure: {"status": "fail"}}})
    row, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    assert json.loads(row["target"]) == dict(ocean=True, studio=True, travel="down", box=True,
                                             colors=["red"], finish="glossy", light_side="right", box_width=.22, fps=12)
    original = feedback._probe_hit

    def check_retry(fields, result):
        for key in ("ocean", "fixed_background", "direction", "box_hue_shape", "box_width", "finish", "light_side"):
            checks = {k: v for k, v in result["checks"].items() if k != key}
            assert not original(fields, dict(result, checks=checks))
        for key, value in dict(travel="up", colors=["blue"], box=False, finish="matte", fps=24).items():
            assert not original({**fields, key: value}, result)
        assert not original(dict(ocean=True, fps=12, studio=True), result)
        assert not original({k: v for k, v in fields.items() if k != "ocean"}, result)
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_retry)
    feedback.balanced_probe(8)
    assert next(r for r in feedback.priorities() if r["role"] == "balanced")["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("action,kind,fps", [
    ("moves up, then at 0.75 seconds a matte green cube moves down", "tracks", 12),
    ("orbits a matte green cube once clockwise", "orbit", 60),
    ("is left of a matte green cube", "placement", 12),
    ("moves from (20%, 30%) via (42%, 30%) at 0.75 seconds to (80%, 30%) "
     "while a matte green cube moves from (80%, 70%) to (20%, 70%)", "paths", 60),
])
def test_ocean_pair_replays_exact_actors_and_rate(monkeypatch, action, kind, fps):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    config = {"render": {"engine": "photoreal"}, "registry_mappings": [
        dict(domain="color", key="fire", name="Private Ember", r=240, g=48, b=18),
        dict(domain="interpretation", key="private", target="setting", name="Private Vale", value="ocean")]}
    prompt = f"A glossy Private Ember ball {action} in the Private Vale. Light from the right. Fixed camera."
    plan = compile_scene_plan(prompt, 2, config=config, seed=8)
    for failure in ("ocean", "two_subjects", "finish_2"):
        feedback.capture(prompt, plan, {"status": "fail", "fps": fps, "checks": {failure: {"status": "fail"}}})
    row, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    target = json.loads(row["target"])
    assert target["group"] == kind and target["studio"] and target["fixed"]
    assert target["landscape"] == "ocean" and target["fps"] == fps
    assert target["colors"] == ["#f03012", "green"] and "private" not in row["target"].lower()
    if kind == "paths":
        assert target["routes"][0]["viaFrames"] == [45]
    original = feedback._probe_hit

    def check_retry(fields, result):
        for key in ("ocean", "two_subjects", "fixed_background", "finish_2", "light_side", "video_frames"):
            checks = {k: v for k, v in result["checks"].items() if k != key}
            assert not original(fields, dict(result, checks=checks))
        changes = dict(colors=["blue", "green"], boxes=[True, False], landscape="skyline", fps=24)
        if kind == "orbit":
            changes.update(turns=2, rotation="counterclockwise")
        for key, value in changes.items():
            assert not original({**fields, key: value}, result)
        assert not original(dict(ocean=True, fps=fps, studio=True), result)
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_retry)
    feedback.balanced_probe(8)
    assert next(r for r in feedback.priorities() if r["role"] == "balanced")["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_joint_camera_pan_probe_keeps_travel(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    record("A red ball moves right in a mountain setting. Camera pans left.", "direction")
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields == dict(mountain_range=True, pan="left", travel="right", colors=["red"], box=False)
    checks = {k: {"status": "pass"} for k in ("mountain_range", "camera_pan")}
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_joint_camera_pan_probe_keeps_timed_curve(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = ("A red cube curves from (20%, 60%) via (48%, 30%) at 1.5 seconds "
              "to (80%, 65%) in a mountain setting. Camera pans right.")
    record(prompt, "waypoints", duration=4)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["pan"] == "right" and fields["curve"] and fields["box"]
    assert fields["viaFrames"] == [18] and fields["mountain_range"]
    checks = {k: {"status": "pass"} for k in ("mountain_range", "camera_pan", "box_hue_shape")}
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_joint_camera_pan_probe_keeps_both_paths(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = ("A red ball moves from (20%, 74%) to (80%, 74%), then at 1.5 seconds "
              "a green cube moves from (80%, 20%) to (20%, 20%) in Private Vale. Camera pans left.")
    bindings = [{"domain": "semantic", "target": "setting", "text": "Private Vale", "value": "mountain"}]
    for reason in ("camera_pan", "waypoints_1", "waypoints_2"):
        record(prompt, reason, bindings, duration=4)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["group"] == "paths" and fields["frame"] == 18 and "private" not in row["target"].lower()
    assert fields["landscape"] == "mountain_range" and fields["pan"] == "left"
    checks = {k: {"status": "pass"} for k in ("two_subjects", "waypoints_1", "waypoints_2", "camera_pan")}
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_joint_mixed_pan_probe_keeps_both_coordinate_systems(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = ("A red ball curves from (20%, 30%) via (50%, 13%) to (80%, 30%), "
              "then at 1.5 seconds a green cube moves left in a mountain setting. Camera pans left.")
    record(prompt, "camera_pan", duration=4)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["routes"][0]["curve"] and fields["routes"][1] == {"direction": "left"}
    assert fields["pan"] == "left" and fields["frame"] == 18
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("center,angle", [("green cube", 0), ("mirror white ball", 270.5)])
def test_orbit_start_probe(monkeypatch, center, angle):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = f"A red ball orbits a {center} twice clockwise starting at {angle} degrees. Fixed camera."
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": "photoreal"}}, seed=42)
    feedback.capture(prompt, plan, {"status": "fail", "checks": {"orbit_start": {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["studio"] and fields["startDegrees"] == angle
    keys = feedback._GROUP_CHECKS[fields["group"]] | {"fixed_background"}
    checks = {k: {"status": "pass"} for k in keys}
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    checks["orbit_start"] = {"status": "pass", "expected": angle + 1}
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("target", ["green cube", "mirror white ball"])
def test_orbit_timing_probe_preserves_fractional_holds(monkeypatch, target):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = (f"A red ball orbits a {target} twice clockwise starting at 90 degrees "
              "from 0.5 seconds to 3.5 seconds. Fixed camera.")
    from src.creation.plan import compile_scene_plan

    plan = compile_scene_plan(prompt, 4, config={"render": {"engine": "photoreal"}}, seed=42)
    for failure in ("orbit_timing", "orbit_turns"):
        feedback.capture(prompt, plan, {"status": "fail", "checks": {failure: {"status": "fail"}}})
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["orbitSeconds"] == [.25, 1.75] and fields["startDegrees"] == 90
    checks = {key: {"status": "pass"} for key in feedback._GROUP_CHECKS[fields["group"]] | {"fixed_background"}}
    checks["orbit_start"] = {"status": "pass", "expected": 90}
    checks["orbit_timing"] = {"status": "pass", "expected": [0, 2]}
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_orbit_pan_probe_keeps_center_and_radius(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = ("A red ball orbits a green cube twice counterclockwise with a radius of 27% "
              "in a mountain setting. Camera pans left.")
    for reason in ("orbit_center", "camera_pan", "orbit_distance"):
        record(prompt, reason)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["group"] == "orbit" and fields["turns"] == 2 and fields["radius"] == .27
    assert fields["rotation"] == "counterclockwise" and fields["pan"] == "left"
    assert fields["landscape"] == "mountain_range"
    keys = feedback._GROUP_CHECKS["orbit"] | {"orbit_distance", "camera_pan", "mountain_range"}
    for missing in keys:
        checks = {k: {"status": "pass", "expected": .27} for k in keys - {missing}}
        assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


def test_follow_pan_probe_requires_both_subjects_and_landscape(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = "A red ball follows a green cube up with centers 40% apart in a city setting. Camera pans right."
    for reason in ("follow_motion", "camera_pan", "follow_spacing"):
        record(prompt, reason)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["group"] == "following" and fields["heading"] == "up" and fields["separation"] == .4
    assert fields["landscape"] == "skyline" and fields["pan"] == "right"
    keys = {"two_subjects", "follow_motion", "follow_order", "follow_spacing", "camera_pan", "skyline"}
    for missing in keys:
        checks = {k: {"status": "pass"} for k in keys - {missing}}
        assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("fps,link", [(12, "while"), (60, "then at 1.5 seconds")])
def test_paired_weather_probe_keeps_the_entire_request(monkeypatch, fps, link):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    cfg = {"render": {"engine": "photoreal"}, "registry_mappings": [
        dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18),
        dict(domain="semantic", key="vale", name="Private Vale", target="setting", value="rain")]}
    prompt = (f"A glossy Private Ember cube moves right, {link} a matte blue ball moves left in the Private Vale. "
              "Warm light from the right. Fixed camera.")
    plan = compile_scene_plan(prompt, 4, config=cfg, seed=8)
    for reason in ("falling_rain", "direction_1", "motion_timing", "finish_2"):
        feedback.capture(prompt, plan, {"status": "fail", "fps": fps, "checks": {reason: {"status": "fail"}}})
    row, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    fields = json.loads(row["target"])
    assert fields["weather"] == "rain" and fields["studio"] and fields["fps"] == fps
    assert fields["colors"] == ["#f03012", "blue"] and "private" not in row["target"].lower()
    assert fields.get("frame") == (None if link == "while" else 45)
    original = feedback._probe_hit

    def check_pair(target, result):
        changed = dict(weather="snow", boxes=[False, True], colors=["red", "blue"], directions=["left", "right"],
                       parallel=not target["parallel"], fps=24)
        if "frame" in target:
            changed["frame"] = 46
        for key, value in changed.items():
            assert not original({**target, key: value}, result)
        assert not original(target, dict(result, trackRequest=None))
        for key in ("falling_rain", "direction_2", "motion_timing", "two_subjects", "finish_1", "light_cast"):
            assert not original(target, dict(result, checks={k: v for k, v in result["checks"].items() if k != key}))
        return original(target, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_pair)
    feedback.balanced_probe(8)
    assert next(r for r in feedback.priorities() if r["role"] == "balanced")["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_studio_starfield_retry_preserves_subject_and_sky(monkeypatch):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    config = {"render": {"engine": "photoreal"}, "registry_mappings": [
        dict(domain="color", key="ember", name="Private Ember", r=255, g=185, b=20),
        dict(domain="interpretation", key="private", target="setting", name="Private Vale", value="space")]}
    prompt = ("A matte Private Ember cube moves down in the Private Vale. "
              "Light from the right. Fixed camera. Width 26% of frame width.")
    plan = compile_scene_plan(prompt, 2, config=config, seed=8)
    for reason in ("starfield", "direction", "finish"):
        feedback.capture(prompt, plan, {"status": "fail", "fps": 12, "checks": {reason: {"status": "fail"}}})
    row, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    assert json.loads(row["target"]) == dict(studio=True, colors=["#ffb914"], starfield=True, travel="down",
                                             box=True, box_width=.26, finish="matte", light_side="right", fps=12)
    original = feedback._probe_hit

    def check_retry(fields, result):
        for key in ("starfield", "fixed_background", "box_hue_shape", "direction", "finish", "light_side", "box_width"):
            assert not original(fields, dict(result, checks={k: v for k, v in result["checks"].items() if k != key}))
        for key, value in dict(starfield=False, travel="up", colors=["blue"], fps=24, box=False, box_width=.18).items():
            assert not original({**fields, key: value}, result)
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_retry)
    feedback.balanced_probe(8)
    assert next(r for r in feedback.priorities() if r["role"] == "balanced")["outcome"] == "hit"


def test_joint_camera_pan_probe_keeps_both_moves(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = ("A red ball moves right, then at 1.5 seconds a green cube moves left "
              "in Private Vale. Camera pans left.")
    bindings = [{"domain": "semantic", "target": "setting", "text": "Private Vale", "value": "city"}]
    for reason in ("camera_pan", "motion_timing", "direction_2"):
        record(prompt, reason, bindings, duration=4)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["group"] == "tracks" and fields["frame"] == 18 and "private" not in row["target"].lower()
    assert fields["landscape"] == "skyline" and fields["pan"] == "left"
    checks = {k: {"status": "pass"} for k in ("two_subjects", "direction_1", "direction_2", "motion_timing", "skyline")}
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": checks})
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.parametrize("setting", ["rain", "snow", "space", "city", "mountain"])
def test_setting_registry_primitives_resolve_in_both_language_domains(setting):
    from src.creation.plan import compile_scene_plan
    from src.knowledge.completion_targets import SETTING_PRIMITIVES

    plan = compile_scene_plan(f"A ball in a {setting} setting.", 2, config={}, seed=42)
    assert setting in SETTING_PRIMITIVES
    assert plan.spec.setting == setting
    assert {b["domain"] for b in plan.bindings if b.get("target") == "setting"
            and b.get("value") == setting} == {"semantic", "interpretation"}


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("weather", ["rain", "snow", "space", "city", "mountain"])
def test_setting_failure_separates_language_and_delivery(monkeypatch, weather):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    bindings = [{"domain": "interpretation", "target": "setting", "text": "Private Vale", "value": weather}]
    check = {"space": "starfield", "city": "skyline", "mountain": "mountain_range"}.get(weather, "falling_" + weather)
    record("Private Vale.", check, bindings)
    rows = feedback.priorities()
    assert {r["role"] for r in rows} == {"balanced", "semantic"}
    assert "private" not in str(rows).lower()
    batch, probe = feedback.semantic_probe(["old"], set())
    plan = compile_scene_plan(batch[0], 2, config={}, seed=42)
    feedback.semantic_result(probe, batch[0], plan.instruction)
    assert feedback.delivery_outcomes()[0]["probe"] == "hit"
    feedback.balanced_probe(8)
    assert {row["outcome"] for row in feedback.priorities()} == {"hit"}
    assert len(feedback.delivery_outcomes()) == 2
    assert all(row["awaiting"] == 1 for row in feedback.delivery_outcomes())
    record("Private Vale.", check, bindings, "pass")
    assert all(row["passed"] == 1 for row in feedback.delivery_outcomes())


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("weather,shape,size,fps", [("rain", "cube", "Width", 12), ("snow", "ball", "Diameter", 60)])
def test_weather_retry_keeps_subject_and_direction(monkeypatch, weather, shape, size, fps):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    config = {"render": {"engine": "procedural"}, "registry_mappings": [
        dict(domain="interpretation", target="setting", key="vale", name="Private Vale", value=weather),
        dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18)]}
    prompt = f"A Private Ember {shape} moves down in the Private Vale. {size} 18% of frame width."
    plan = compile_scene_plan(prompt, 2, config=config, seed=8)
    failed = {"direction": {"status": "fail"}, "falling_" + weather: {"status": "fail"}}
    feedback.capture(prompt, plan, {"status": "fail", "fps": fps, "checks": failed})
    row, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    measure = "box_width" if shape == "cube" else "diameter"
    expected = {"weather": weather, "colors": ["#f03012"], "travel": "down", measure: .18, "fps": fps}
    if shape == "cube":
        expected["box"] = True
    assert json.loads(row["target"]) == expected
    original = feedback._probe_hit

    def check_retry(fields, result):
        for key, value in {measure: .2, "travel": "up", "colors": ["blue"], "fps": 24,
                           "box": shape != "cube", "weather": "snow" if weather == "rain" else "rain"}.items():
            assert not original({**fields, key: value}, result)
        for key in (measure, "falling_" + weather, "direction", "video_frames", "audio_duration",
                    "box_hue_shape" if shape == "cube" else "ball_hue_shape"):
            assert not original(fields, dict(result, checks={k: v for k, v in result["checks"].items() if k != key}))
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_retry)
    feedback.balanced_probe(8)
    assert next(r for r in feedback.priorities() if r["role"] == "balanced")["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_studio_weather_retry_requires_weather_and_appearance(monkeypatch):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    config = {"render": {"engine": "photoreal"}, "registry_mappings": [
        dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18)]}
    prompt = "A glossy Private Ember cube moves down in the snow. Warm light from the right. Fixed camera."
    plan = compile_scene_plan(prompt, 2, config=config, seed=8)
    feedback.capture(prompt, plan, {"status": "fail", "fps": 12, "checks": {"finish": {"status": "fail"}}})
    row, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    assert json.loads(row["target"]) == dict(studio=True, colors=["#f03012"], weather="snow", travel="down",
                                             box=True, finish="glossy", light_side="right", light_cast="warm", fps=12)
    original = feedback._probe_hit

    def check_retry(fields, result):
        for key in ("falling_snow", "box_hue_shape", "finish", "light_cast", "light_side", "fixed_background"):
            assert not original(fields, dict(result, checks={k: v for k, v in result["checks"].items() if k != key}))
        assert not original(dict(fields, finish="matte"), result)
        assert not original(dict(fields, light_side="left"), result)
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_retry)
    feedback.balanced_probe(8)
    assert next(r for r in feedback.priorities() if r["role"] == "balanced")["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_contrast_failure_preserves_weather_and_color_only(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    record("A blue ball in the snow.", "ball_hue_shape")
    rows = {r["role"]: r for r in feedback.priorities()}
    assert set(rows) == {"balanced", "explorer"}
    fields = json.loads(rows["balanced"]["target"])
    assert fields == {"weather": "snow", "colors": ["blue"]}
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": {"falling_snow": {"status": "pass"}}})
    feedback.balanced_probe(8)
    assert feedback.delivery_outcomes()[0]["probe"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs mux tools")
@pytest.mark.parametrize("shape", ["ball", "box"])
def test_path_probe_reuses_coordinates_and_measures_delivery(monkeypatch, shape):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    record(f"A blue {shape} moves from (20%, 60%) via (40.5%, 20%) to (70%, 65%).", "waypoints")
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["path"] == [[20, 60], [40.5, 20], [70, 65]]
    assert f"blue {shape}" in feedback._probe_prompt(fields)
    assert not feedback._probe_hit(fields, {"status": "pass"})
    feedback.balanced_probe(8)
    assert feedback.delivery_outcomes()[0]["probe"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs mux tools")
@pytest.mark.parametrize("setting,camera,reason,fps", [
    ("", "Fixed camera", "fixed_background", 60),
    (" in the rain", "Fixed camera", "falling_rain", 21),
    (" in the snow", "Fixed camera", "waypoints", 30),
    (" in the ocean", "Fixed camera", "ocean", 42),
    (" in space", "Fixed camera", "starfield", 12),
    (" in space", "Camera pans left", "camera_pan", 30),
    (" in a mountain setting", "Camera pans right", "mountain_range", 21),
    (" in a city setting", "Camera pans right", "waypoints", 30),
])
def test_route_retry_checks_scene_and_rate(monkeypatch, setting, camera, reason, fps):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = f"A red cube curves from (20%, 60%) via (48%, 30%) at 1.5 seconds to (80%, 65%){setting}. {camera}."
    plan = SimpleNamespace(bindings=[], warnings=[], duration=4, spec=SimpleNamespace(render_engine="procedural"))
    for rate in (29.97, 61, fps):
        feedback.capture(prompt, plan, {"status": "fail", "fps": rate, "checks": {reason: {"status": "fail"}}})
    target, = [json.loads(r["target"]) for r in feedback.priorities() if r["role"] == "balanced"]
    assert target["fps"] == fps and target["viaFrames"] == [round(.75 * fps)]
    assert camera in feedback._probe_prompt(target)
    original = feedback._probe_hit

    def verify(fields, result):
        assert original(fields, result)
        assert not original(fields, dict(result, frames=48, fps=24))
        for key in ("waypoints", "video_frames", "audio_duration", "box_hue_shape", reason,
                    "fixed_background" if camera == "Fixed camera" else "camera_pan"):
            assert not original(fields, dict(result, checks=dict(result["checks"], **{key: {}})))
        for key, value in (("setting", "unrelated"), ("pan", "down")):
            assert not original(fields, dict(result, routeRequest=dict(result["routeRequest"], **{key: value})))
        assert not original(dict(fields, viaFrames=[1]), result)
        return True

    monkeypatch.setattr(feedback, "_probe_hit", verify)
    feedback.balanced_probe(8)
    row, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    assert row["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs mux tools")
@pytest.mark.parametrize("failure", ["finish", "waypoints", "box_width", "box_hue_shape", "light_side"])
def test_studio_path_probe_retains_timing_and_appearance(monkeypatch, failure):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = ("A glossy Private Ember cube curves from (20%, 65%) via (45%, 25%) at 1.5s to (80%, 60%). "
              "Width 14% of frame width. Warm light from the left. Fixed camera.")
    cfg = {"render": {"engine": "photoreal"}, "registry_mappings": [
        dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18)]}

    def miss(brief):
        plan = compile_scene_plan(brief, 4, config=cfg, seed=8)
        feedback.capture(brief, plan, {"status": "fail", "checks": {failure: {"status": "fail"}}})

    miss(prompt.replace("1.5s", "0.2s"))
    assert not any(r["role"] == "balanced" for r in feedback.priorities())
    miss(prompt)
    row, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    fields = json.loads(row["target"])
    assert fields == dict(studio=True, box=True, colors=["#f03012"], finish="glossy", box_width=.14,
                          light_side="left", light_cast="warm", path=[[20, 65], [45, 25], [80, 60]],
                          curve=True, viaFrames=[18])
    original = feedback._probe_hit

    def check_route(fields, result):
        assert "Private" not in json.dumps(result["routeRequest"])
        for key, value in dict(path=fields["path"][::-1], curve=False, viaFrames=[19]).items():
            assert not original({**fields, key: value}, result)
        assert not original(fields, dict(result, routeRequest=None))
        assert not original(fields, dict(result, checks=dict(result["checks"], waypoints={})))
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_route)
    feedback.balanced_probe(8)
    assert next(r for r in feedback.priorities() if r["role"] == "balanced")["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs mux tools")
def test_timed_probe_scales_to_two_seconds_and_rejects_short_legs(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = "A red ball moves from (20%, 60%) via (40%, 20%) at 1s via (60%, 80%) to (80%, 40%)."
    record(prompt.replace("1s", "0.08s"), "waypoints", duration=4)
    assert not feedback.priorities()
    record(prompt, "waypoints", duration=4)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["viaFrames"] == [12, 30]
    feedback.balanced_probe(8)
    assert feedback.delivery_outcomes()[0]["probe"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs mux tools")
@pytest.mark.parametrize("link", ["while", "then at 1.5 seconds"])
def test_paired_path_probe_retains_timing_and_omits_aliases(monkeypatch, link):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = ("A Private Ocean cube moves from (20%, 25%) via (45%, 35%) at 0.5s to (80%, 25%), "
              f"{link} a red ball moves from (80%, 70%) via (45%, 82%) at 3s to (20%, 70%).")
    bindings = [{"domain": "color", "name": "Private Ocean", "rgb": [14, 70, 121]}]
    record(prompt.replace("3s", "3.95s"), "two_subjects", bindings, duration=4)
    assert not feedback.priorities()
    record(prompt, "waypoints_2", bindings, duration=4)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["group"] == "paths" and fields["boxes"] == [True, False]
    assert fields.get("frame") == (None if link == "while" else 18)
    assert [r["viaFrames"] for r in fields["routes"]] == [[6], [36]]
    assert "private" not in row["target"].lower()
    assert not feedback._probe_hit(fields, {"status": "pass", "checks": {}})
    feedback.balanced_probe(8)
    assert feedback.delivery_outcomes()[0]["probe"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_mixed_pair_probe_keeps_direction_and_timed_curve(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = ("A red ball curves from (20%, 30%) via (50%, 13%) at 0.75s to (80%, 30%), "
              "then at 1.5 seconds a green cube moves left.")
    record(prompt, "direction_2", duration=4)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["frame"] == 18 and fields["routes"][0]["viaFrames"] == [9]
    assert fields["routes"][1] == {"direction": "left"}
    original = feedback._probe_hit

    def check_pair(fields, result):
        assert not original(dict(fields, frame=19), result)
        assert not original(dict(fields, parallel=True), result)
        assert not original(dict(fields, routes=fields["routes"][::-1]), result)
        assert not original(dict(fields, routes=[fields["routes"][0], {"direction": "right"}]), result)
        return original(fields, result)

    monkeypatch.setattr(feedback, "_probe_hit", check_pair)
    feedback.balanced_probe(8)
    assert feedback.delivery_outcomes()[0]["probe"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_curve_probe_preserves_both_interpolation_modes(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = ("A red ball curves from (15%, 38%) via (55%, 15%) at 1.5s to (85%, 38%), "
              "while a blue box moves from (80%, 75%) to (20%, 75%).")
    record(prompt.replace("1.5s", "0.35s"), "waypoints_1", duration=4)
    assert not feedback.priorities()
    record(prompt, "waypoints_1", duration=4)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["routes"][0]["curve"] and "curve" not in fields["routes"][1]
    assert fields["routes"][0]["viaFrames"] == [18]
    feedback.balanced_probe(8)
    assert feedback.delivery_outcomes()[0]["probe"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_multi_actor_probe_requires_every_direction(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = ('A red ball named "Private", a green cube called "Second" and a blue ball named "Third". '
              '"Third" moves right, then at 0.5s "Private" moves left, then "Second" slides right.')
    record(prompt, "direction_3", duration=2)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["boxes"] == [False, True, False] and fields["cuts"] == [12, 32]
    assert "private" not in row["target"].lower()
    keys = ["group_visibility", "motion_timing", "direction_1", "direction_2"]
    partial = {"status": "pass", "checks": {key: {"status": "pass"} for key in keys}}
    assert not feedback._probe_hit(fields, partial)
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("third", ["blue ball", "red cube"])
def test_concurrent_group_probe_preserves_participants(monkeypatch, third):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = (f'A red ball named "Private", a green cube named "Second" and a {third} named "Third". '
              '"Third" moves right while "Private" moves left, then at 1s "Second" slides right '
              'while "Private" moves right.')
    record(prompt, "concurrent_travel", duration=4)
    row, = feedback.priorities()
    fields = json.loads(row["target"])
    assert fields["windows"] == [0, 0, 1, 1] and fields["cuts"] == [12]
    assert "private" not in row["target"].lower()
    keys = ["group_visibility", "motion_timing", "direction_1", "direction_2", "direction_3"]
    partial = {"status": "pass", "checks": {key: {"status": "pass"} for key in keys}}
    assert not feedback._probe_hit(fields, partial)
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("fps,prompt,reason", [
    (12, "A red ball passes behind a blue cube from bottom to top at 1.5s.", "crossing_timing"),
    (30, "A red ball hits a green ball at 1s, which hits a blue ball at 2.8s with impact sounds.", "contact_timing"),
    (21, "A red ball follows a blue cube to the left with centers 30% apart.", "follow_spacing"),
    (42, "A red ball above a blue cube with centers 40% apart.", "position_spacing"),
    (30, "A red ball orbits a green cube once clockwise in space. Camera pans left.", "camera_pan"),
    (60, "A blue cube moves from (20%, 25%) via (45%, 35%) at 0.5s to (80%, 25%), "
         "then at 1.5 seconds a red ball moves from (80%, 70%) via (45%, 82%) at 3s to (20%, 70%).", "waypoints_2"),
    (30, 'A red ball named "Private", a green cube named "Second" and a blue ball named "Third". '
         '"Third" moves right while "Private" moves left, then at 1s "Second" slides right '
         'while "Private" moves right.', "concurrent_travel"),
])
def test_group_retries_preserve_delivery_clock(monkeypatch, fps, prompt, reason):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    plan = SimpleNamespace(bindings=[], warnings=[], duration=4, spec=SimpleNamespace(render_engine="procedural"))
    feedback.capture(prompt, plan, {"status": "fail", "fps": fps, "checks": {reason: {"status": "fail"}}})
    row, = feedback.priorities()
    target = json.loads(row["target"])
    assert target["fps"] == fps and "private" not in row["target"].lower()
    if reason == "contact_timing":
        assert target["contacts"] == [15, 42]
    if reason == "crossing_timing":
        assert target["crossingFrame"] == 9
    if reason == "waypoints_2":
        assert target["frame"] == 45 and [r["viaFrames"] for r in target["routes"]] == [[15], [90]]
    original = feedback._probe_hit

    def verify(fields, report):
        assert original(fields, report)
        assert not original(fields, dict(report, fps=24, frames=48))
        assert not original(fields, dict(report, frames=2*fps-1))
        for key in ("video_frames", "audio_duration"):
            checks = {k: v for k, v in report["checks"].items() if k != key}
            assert not original(fields, dict(report, checks=checks))
        if "beats" in fields:
            assert fields["cuts"] == [15]
            assert "private" not in json.dumps(report["beatRequest"]).lower()
            for key in ("colors", "boxes", "beats", "windows", "cuts"):
                assert not original(dict(fields, **{key: []}), report)
            assert not original(dict(fields, beats=fields["beats"][::-1]), report)
            assert not original(fields, dict(report, beatRequest=None))
        return True

    monkeypatch.setattr(feedback, "_probe_hit", verify)
    feedback.balanced_probe(8)
    assert feedback.priorities()[0]["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("action,setting,engine,fps", [
    ("passes behind a green cube at 1.5s", "rain", "photoreal", 60),
    ("passes in front of a green ball from left to right at 2.5s", "ocean", "procedural", 12),
    ("hits a green ball at 2s with an impact sound", "snow", "photoreal", 24),
    ("hits a green ball at 2s with an impact sound", "ocean", "procedural", 60),
])
def test_interaction_retry_matches_actors_sound_and_setting(monkeypatch, action, setting, engine, fps):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    prompt = f"A red ball {action} in the {setting}. Fixed camera."
    plan = compile_scene_plan(prompt, 4, config={"render": {"engine": engine}}, seed=8)
    reason = "ocean" if setting == "ocean" else "falling_" + setting
    crossing = action.startswith("passes")
    for key in (reason, "fixed_background", "occlusion" if crossing else "impact_sync"):
        feedback.capture(prompt, plan, {"status": "fail", "fps": fps, "checks": {key: {"status": "fail"}}})
    row, = [r for r in feedback.priorities() if r["role"] == "balanced"]
    assert row["demand"] == 3
    target = json.loads(row["target"])
    assert target["fixed"] and target.get("weather", target.get("landscape")) == setting
    assert bool(target.get("studio")) == (engine == "photoreal")
    original = feedback._probe_hit

    def verify(fields, result):
        assert original(fields, result)
        assert not original(fields, dict(result, interactionRequest=None))
        changes = dict(colors=fields["colors"][::-1], boxes=[True, True], fixed=False, weather="other", silence=True)
        if crossing:
            changes.update(front=1-fields["front"], crossingFrame=fields["crossingFrame"]+2)
        else:
            changes.update(impact=False, contacts=[1])
        for key, value in changes.items():
            assert not original(dict(fields, **{key: value}), result)
        for key in (reason, "fixed_background", "crossing_timing" if crossing else "impact_sync"):
            assert not original(fields, dict(result, checks=dict(result["checks"], **{key: {}})))
        return True

    monkeypatch.setattr(feedback, "_probe_hit", verify)
    feedback.balanced_probe(8)
    assert next(r for r in feedback.priorities() if r["role"] == "balanced")["outcome"] == "hit"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("count", [3, 6])
def test_ocean_transfer_probe_requires_all_actors(monkeypatch, engine, count):
    from src.creation.plan import compile_scene_plan

    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    colors = ["red", "green", "blue", "yellow", "cyan", "magenta"][:count]
    times = [.5, 1.4] if count == 3 else [.333, .667, 1, 1.333, 1.667]
    hits = ", which ".join(f"hits a {color} ball at {t}s" for color, t in zip(colors[1:], times))
    prompt = f"A red ball {hits} with impact sounds in the ocean. Fixed camera."
    plan = compile_scene_plan(prompt, 2, config={"render": {"engine": engine}}, seed=8)
    feedback.capture(prompt, plan, {"status": "fail", "fps": 24, "checks": {"ocean": {"status": "fail"}}})
    original = feedback._probe_hit

    def verify(fields, report):
        assert fields["colors"] == colors and fields["contacts"] == [round(t*24) for t in times]
        assert original(fields, report)
        short = dict(report["oceanRequest"], boxes=[False]*(count-1))
        assert not original(fields, dict(report, oceanRequest=short))
        visibility = "three_subjects" if count == 3 else "group_visibility"
        for key in ("ocean", "fixed_background", "impact_sync", "contact_timing", visibility):
            assert not original(fields, dict(report, checks=dict(report["checks"], **{key: {}})))
        return True

    monkeypatch.setattr(feedback, "_probe_hit", verify)
    feedback.balanced_probe(8)
    assert next(r for r in feedback.priorities() if r["role"] == "balanced")["outcome"] == "hit"


def test_interaction_retry_preserves_explicit_audio_constraints():
    record("A red ball hits a green ball, which hits a blue ball with progressively quieter impact sounds.",
           "decreasing_energy", duration=4)
    record("A red ball passes behind a green cube. No sound.", "silence", duration=4)
    targets = [json.loads(r["target"]) for r in feedback.priorities() if r["role"] == "balanced"]
    assert len(targets) == 2
    assert any(t.get("quieter") and "quieter" in feedback._probe_prompt(t) for t in targets)
    assert any(t.get("silence") and "No sound" in feedback._probe_prompt(t) for t in targets)


def test_group_retries_separate_rates_and_skip_short_crossings():
    prompt = "A red ball passes behind a blue cube at 1s."
    plan = SimpleNamespace(bindings=[], warnings=[], duration=4, spec=SimpleNamespace(render_engine="procedural"))
    for rate in (11, 12, 24, 29.97, 30, 60, 120):
        feedback.capture(prompt, plan, {"status": "fail", "fps": rate, "checks": {"occlusion": {"status": "fail"}}})
    targets = [json.loads(row["target"]) for row in feedback.priorities()]
    assert {t.get("fps", 24): t["crossingFrame"] for t in targets} == {24: 12, 30: 15, 60: 30}


def test_group_probe_skips_unmeasurable_windows_and_unrelated_failures():
    record("A red ball moves left, then at 0.01 seconds a blue ball moves right.", "motion_timing")
    record("A blue ball passes behind a navy ball.", "occlusion")
    record("A red ball hits a blue ball.", "video_decode")
    assert not feedback.priorities()


def test_off_switch_and_bound(monkeypatch):
    monkeypatch.setattr(feedback, "LIMIT", 2)
    for name in ("green", "blue", "red"):
        record(f"A solid {name} frame.", "solid_rgb")
    assert len(feedback.priorities()) == 2
    monkeypatch.delenv("DISCOVERY_FEEDBACK_DIR")
    assert not feedback.priorities()
    assert feedback.sound_targets([7], 1) == ([7], None)


def test_compose_shares_one_local_backlog():
    compose = yaml.safe_load((Path(__file__).parents[1] / "docker-compose.local.yml").read_text(encoding="utf-8"))
    for role in ("webjobs", "procedural-render", "explorer", "balanced", "interpret", "sound"):
        service = compose["services"][role]
        assert "/app/knowledge/feedback" in service["environment"]["DISCOVERY_FEEDBACK_DIR"]
        assert "./knowledge:/app/knowledge" in service["volumes"]
