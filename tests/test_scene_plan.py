"""The same cue sheet must survive interpretation, preview and actual encoding."""
import json
from pathlib import Path
import shutil
import subprocess
from threading import Thread

import imageio.v2 as imageio
import numpy as np
import pytest
import requests

from scripts import procedural_render_server as server
from src.creation import plan as planner
from src.pipeline import generate_full_video
from src.procedural.generator import ProceduralVideoGenerator

CASE = json.loads((Path(__file__).parent / "vectors" / "scene_plan.json").read_text())
PROMPT = CASE["prompt"]


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.delenv("API_BASE", raising=False)
    monkeypatch.setenv("MOTION_API_SECRET", "test-only")
    return {"output": {"width": 256, "height": 144, "fps": 24, "dir": str(tmp_path)},
            "render": {"engine": "procedural"}}


def test_contract_and_control_provenance(config):
    plan = planner.compile_scene_plan(PROMPT, 2, config=config, seed=42)
    view = json.loads(json.dumps(plan.preview(), allow_nan=False))
    for key in ("version", "prompt", "durationSeconds", "engine", "seed", "camera"):
        assert view[key] == CASE[key]
    assert CASE["binding"] in view["bindings"]
    assert len(view["subjects"]) == 1
    assert view["subjects"][0]["id"] == CASE["binding"]["target"]
    assert sum(s["duration_seconds"] for s in view["shots"]) == pytest.approx(2)
    assert "test-only" not in str(view)


def test_rare_registry_value_and_ambiguity(config, monkeypatch):
    registry = {"_color_source": "api", "static_colors": {}, "color_by_name": {}}
    monkeypatch.setattr(planner, "get_knowledge_for_creation", lambda cfg: registry.copy())
    rows = [{"key": "rare", "name": "Rose dusk", "r": 213, "g": 78, "b": 119}]
    from src.knowledge.static_registry import save_static_registry
    save_static_registry("color", {"entries": rows}, config)
    prompt = "A solid rose dusk frame."
    plan = planner.compile_scene_plan(prompt, 1, config=config)
    assert plan.spec.palette_colors == [(213, 78, 119)]
    assert plan.bindings[0]["key"] == "rare" and plan.bindings[0]["source"] == "local"
    rows.append({**rows[0], "key": "other", "b": 22})
    save_static_registry("color", {"entries": rows}, config)
    conflict = planner.compile_scene_plan(prompt, 1, config=config)
    assert not conflict.bindings and "ambiguous" in conflict.warnings[0]


def test_sound_name_and_camera_controls(config, monkeypatch):
    monkeypatch.setattr(planner, "get_knowledge_for_creation", lambda cfg: {
        "static_sound": [{"key": "tone-2", "name": "Velvet hum", "timbre": "hum", "amplitude": 0.4}]
    })
    base = "A red ball bounces to the right. "
    fixed = planner.compile_scene_plan(base + "Fixed camera. Sound named Velvet hum.", 2, config=config)
    tracked = planner.compile_scene_plan(base + "Follow the ball.", 2, config=config)
    assert fixed.spec.pure_sounds[0]["key"] == "tone-2"
    assert fixed.bindings[-1]["key"] == "tone-2"
    assert fixed.spec.camera_motion == "static" and tracked.spec.camera_motion == "tracking"
    assert len(fixed.spec.scene_layers) == 1
    assert planner.compile_scene_plan(base + "Sound named nowhere.", 2, config=config).warnings


@pytest.mark.parametrize("word,count", [("once", 1), ("twice", 2), ("three times", 3)])
def test_counted_bounce_contacts(config, word, count):
    plan = planner.compile_scene_plan(f"A red ball bounces {word} to the left.", 3, config=config)
    events = plan.spec.sfx_events
    assert len(events) == count
    keys = plan.spec.scene_layers[0]["keyframes"]
    assert keys[-1]["t"] == pytest.approx(3) and keys[0]["x"] > keys[-1]["x"]
    assert [e["t_sec"] for e in events] == [k["t"] for k in keys if k["y"] == 0.76]
    assert all(a["strength"] > b["strength"] for a, b in zip(events, events[1:]))


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("count", ["", " three times"])
def test_studio_bounce_impact_words_are_not_actors(config, tmp_path, count):
    config["render"].update(engine="photoreal", upgrade_resolution=False)
    prompt = (f"A glossy red ball bounces{count} with progressively quieter impact sounds. "
              "Warm light from the right. Fixed camera.")
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=8)
    assert plan.spec.instance.get("studio") and len(plan.spec.scene_layers) == 1
    motion, = [b for b in plan.bindings if b.get("key") == "bounce" and b["domain"] == "motion"]
    if count:
        assert motion["count"] == 3
    else:
        assert motion["defaultCount"] == 2 and "count" not in motion
    generate_full_video(prompt, 2, generator=gen, config=config, seed=8, output_path=tmp_path / "bounce.mp4")
    result = gen.last_verification
    assert result["status"] == "pass", result
    assert result["bounceRequest"]["count"] == (3 if count else None)
    assert len(result["contactFrames"]) == len(result["onsetSeconds"]) == (3 if count else 2)
    assert result["checks"]["decreasing_energy"]["status"] == "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs muxer")
@pytest.mark.parametrize("engine,fps", [("photoreal", 12), ("procedural", 24), ("procedural", 60)])
def test_decoded_bounce_schedule(config, tmp_path, engine, fps):
    from src.analysis.verification import verify_output

    config["render"].update(engine=engine, upgrade_resolution=False)
    config["output"]["fps"] = fps
    prompt = ("A red ball bounces three times to the right at 0.375s, 1 second and 1.625s "
              "with progressively quieter impact sounds. Fixed camera.")
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=8)
    binding, = [b for b in plan.bindings if "contactTimes" in b]
    assert binding["contactTimes"] == [.375, 1., 1.625]
    assert [event["t_sec"] for event in plan.spec.sfx_events] == binding["contactTimes"]
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=8, output_path=tmp_path / "times.mp4")
    result = gen.last_verification
    assert result["status"] == "pass", result
    assert result["checks"]["bounce_timing"]["expected"] == [round(t*fps) for t in binding["contactTimes"]]
    for old, new in [("1 second", "1.25s"), ("0.375s", "0.625s")]:
        wrong = verify_output(path, prompt.replace(old, new), 2, bindings=plan.bindings)
        assert wrong["checks"]["bounce_timing"]["status"] == "fail"
        assert wrong["checks"]["bounces"]["status"] == wrong["checks"]["impact_sync"]["status"] == "pass"
    tiny = verify_output(path, prompt.replace("0.375s", "0.01s"), 2, bindings=plan.bindings)
    assert tiny["checks"]["bounce_timing"]["status"] == "unsupported"


@pytest.mark.parametrize("times", ["0.5s", "0.5s and 0.5s", "1s, 0.5s", "0s, 1s", "1s, 2s",
                                    "0.5s, 1s and 1.5s", "0.5 and 1"])
def test_bad_bounce_schedule_cannot_lock_partial_times(config, times):
    plan = planner.compile_scene_plan(f"A red ball bounces twice at {times}.", 2, config=config)
    assert any("time" in warning for warning in plan.warnings)
    assert not any("contactTimes" in binding for binding in plan.bindings)


@pytest.mark.parametrize("travel,sign", [("left to right", 1), ("right to left", -1)])
def test_decoded_direction_and_contacts(tmp_path, config, travel, sign):
    gen = ProceduralVideoGenerator(config=config)
    prompt = f"A red ball bounces twice from {travel}. Fixed camera."
    plan = gen.prepare(prompt, 2, seed=42)
    path = gen.generate_clip(prompt, tmp_path / "path.mp4", 2)
    frames = np.array(imageio.mimread(path, format="ffmpeg"), dtype=np.int16)
    mask = frames[..., 0] > frames[..., 1:].max(axis=-1) + 40
    assert mask.sum((1, 2)).min() > 100
    centers = np.array([np.argwhere(m).mean(0) for m in mask])
    assert (centers[-1, 1] - centers[0, 1]) * sign > 115
    for event in plan.spec.sfx_events:
        contact = round(event["t_sec"] * 24)
        peak = centers[contact - 3:contact + 4, 0].argmax() + contact - 3
        assert abs(peak - contact) <= 1


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("prompt,direction", [
    ("A blue ball moves right.", "right"),
    ("A red cube slides to the left.", "left"),
    ("A red sphere rolls left to right.", "right"),
])
def test_direct_horizontal_motion(config, tmp_path, engine, prompt, direction):
    config["render"].update(engine=engine, upgrade_resolution=False)
    gen = ProceduralVideoGenerator(config=config)
    view = gen.prepare(prompt, 1, seed=42).preview()
    assert len(view["subjects"]) == 1
    assert view["actions"][0]["direction"] == direction
    generate_full_video(prompt, 1, generator=gen, config=config, output_path=tmp_path / "direct.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert abs(report["checks"]["direction"]["observed"]) > .6


def test_http_preview_replays_the_bridge_plan_without_new_lookup(config, monkeypatch):
    monkeypatch.setattr(server, "load_config", lambda _: config.copy())
    monkeypatch.setattr(server, "_persist_discoveries", lambda *a: None)
    monkeypatch.setattr(server, "_plans", server.OrderedDict())
    # Video-only encode isolates the contract from system FFmpeg availability.
    def encode(prompt, duration, *, generator, output_path, **kwargs):
        return generator.generate_clip(prompt, output_path, duration, **kwargs)

    monkeypatch.setattr(server, "generate_full_video", encode)
    bridge = ProceduralVideoGenerator(config=config).prepare(PROMPT, 2, seed=42)
    with server.ThreadingHTTPServer(("127.0.0.1", 0), server.ProceduralRenderHandler) as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{http.server_port}"
            args = {"prompt": PROMPT, "duration_seconds": 2, "engine": "procedural", "seed": 42}

            def post(route, **changes):
                return requests.post(url + route, json={**args, **changes}, timeout=30,
                                     headers={"Authorization": "Bearer test-only"})

            assert requests.post(url + "/plan", json=args, timeout=5).status_code == 401
            preview = post("/plan").json()["plan"]
            for field in ("bindings", "camera", "shots", "audio", "subjects"):
                assert preview[field] == json.loads(json.dumps(bridge.preview()[field]))
            args["plan_id"] = preview["id"]
            monkeypatch.setattr(planner, "get_knowledge_for_creation", lambda cfg: pytest.fail("replanned"))
            assert post("/render", seed=43).status_code == 409
            assert post("/render", prompt="A different prompt").status_code == 409
            rendered = post("/render")
            assert rendered.status_code == 200 and rendered.content[4:8] == b"ftyp"
            assert rendered.headers["X-Motion-Plan"] == preview["id"]
            server._plans[preview["id"]] = (0, None, None)
            assert post("/render").status_code == 409
        finally:
            http.shutdown()
            thread.join()


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs audio mux tools")
def test_silence_is_an_audio_only_edit(tmp_path, config):
    videos = []
    for silent in (False, True):
        prompt = PROMPT + (" No audio." if silent else "")
        gen = ProceduralVideoGenerator(config=config)
        gen.prepare(prompt, 2, seed=42)
        path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / f"{silent}.mp4")
        pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0",
                                       "-ac", "1", "-ar", "24000", "-f", "s16le", "-"])
        samples = np.frombuffer(pcm, dtype="<i2").astype(float)
        assert samples.size >= 47000
        if silent:
            assert np.max(np.abs(samples)) <= 1
        else:
            # Verify audible impact onsets against the plan, after AAC encoding.
            loud = np.flatnonzero(np.abs(samples) > 500)
            groups = np.split(loud, np.flatnonzero(np.diff(loud) > 4800) + 1)
            hits = gen.last_plan.spec.sfx_events
            assert len(groups) == len(hits) == 2
            for group, hit in zip(groups, hits):
                assert abs(group[0] / 24000 - hit["t_sec"]) < 1 / 24
            assert np.sum(samples[groups[0]] ** 2) > np.sum(samples[groups[1]] ** 2)
        videos.append(np.array(imageio.mimread(path, format="ffmpeg")))
        assert len(videos[-1]) == 48
    np.testing.assert_array_equal(*videos)


def test_semantic_and_linguistic_matches_must_survive_resolution(config, monkeypatch):
    monkeypatch.setattr(planner, "get_knowledge_for_creation", lambda cfg: {
        "narrative": {"themes": [{"key": "adventure-1", "value": "adventure", "name": "Odyssey"}]}
    })
    monkeypatch.setattr(planner, "fetch_linguistic_registry", lambda api: {
        "setting": {"grove": "forest", "coast": "ocean"}
    })
    plan = planner.compile_scene_plan("Odyssey in a grove", 2, config={**config, "api_base": "https://example.invalid"})
    resolved = {b["domain"]: b["key"] for b in plan.bindings}
    assert resolved["semantic"] == "adventure-1"
    assert resolved["interpretation"] == "grove"
    assert plan.spec.setting == "forest"
    assert plan.instruction.theme == "adventure"


def test_prepared_long_scene_keeps_one_timeline_and_checks_inputs(config, tmp_path):
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare("A red ball bounces twice to the right.", 18, seed=42)
    assert gen.max_clip_seconds() == 18
    assert plan.script.total_duration == pytest.approx(18)
    assert plan.spec.sfx_events[-1]["t_sec"] > 9
    with pytest.raises(ValueError, match="differ"):
        gen.generate_clip(plan.prompt, tmp_path / "wrong.mp4", 18, seed=43)
