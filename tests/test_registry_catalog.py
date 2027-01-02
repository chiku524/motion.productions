"""Exercise real planner decisions, registry refreshes, ambiguity and audio playback."""
import shutil
import subprocess
from urllib.parse import parse_qs, urlparse

import numpy as np
import pytest

from src import api_client
from src.audio.sound import generate_audio_from_pure_sounds
from src.creation import plan
from src.knowledge import catalog, keyspace
from src.knowledge.static_registry import save_static_registry

KEY = "s2.08-4-0-1-0"
SECOND = {"domain": "sound", "name": "Copper Tone", "key": "s2.06-3-0-1-0"}
CUES = "Sound named Glass Chime, then at 1.25 seconds sound named Copper Tone."
STEREO = "Left channel: sound named Glass Chime, right channel: sound named Copper Tone."
ROWS = {
    "color": {"key": "c434", "name": "Deep Ocean Blue", "r": 14, "g": 70, "b": 121},
    "sound": {"key": KEY, "name": "Glass Chime"},
    "semantic": {"target": "themes", "key": "voyage", "name": "Far Horizon", "value": "adventure"},
    "interpretation": {"target": "setting", "key": "ancient wooded glade", "value": "forest"},
}
PROMPT = "A Deep Ocean Blue ball. Far Horizon in an ancient wooded glade. Sound named Glass Chime."


@pytest.fixture
def config(tmp_path, monkeypatch):
    catalog.remote_catalog.cache_clear()
    monkeypatch.setattr(plan, "get_knowledge_for_creation", lambda _: {})
    monkeypatch.setattr(plan, "fetch_linguistic_registry", lambda _: {})
    return {"output": {"dir": str(tmp_path / "output")}, "api_base": "https://registry.invalid"}


def page(cursor, more=False, rows=ROWS):
    return {"rows": {d: [dict(rows[d], cursor=cursor)] if d in rows else [] for d in catalog.DOMAINS},
            "more": more}


def subject_rgb(scene):
    target = next(b["target"] for b in scene.bindings if b["domain"] == "color")
    return tuple(next(layer["color"] for layer in scene.spec.scene_layers if layer["id"] == target))


def test_all_four_on_later_page_and_after_a_restart(config, monkeypatch):
    calls = []

    def fetch(base, method, url, **kwargs):
        calls.append(url)
        assert method == "GET" and "Ocean" not in url
        if parse_qs(urlparse(url).query)["color"] == ["0"]:
            return page(1, True, {"color": {**ROWS["color"], "key": "other", "name": "Ocean"}})
        return page(2)

    monkeypatch.setattr(api_client, "api_request", fetch)
    first = plan.compile_scene_plan(PROMPT, 2, config=config, seed=1)
    assert first.spec.setting == "forest" and first.instruction.theme == "adventure"
    assert [e["label"] for e in first.instruction.entities if not e.get("is_prop")] == ["ball"]
    assert subject_rgb(first) == (14, 70, 121)
    assert first.spec.pure_sounds[0]["ordinal"] == keyspace.sound_v2_key_to_ordinal(KEY)
    bindings = {b["domain"]: b for b in first.bindings}
    assert set(bindings) == set(ROWS)
    for domain, row in ROWS.items():
        entry = bindings[domain]
        assert entry["key"] == row["key"] and entry["id"] and entry["source"] == "api"
        assert entry["confidence"] == 1 and entry["recipe"] and entry["parents"]
        assert PROMPT[slice(*entry["span"])] == entry["text"]
    assert not any("ambiguous" in w for w in first.warnings)
    assert plan.compile_scene_plan(PROMPT, 2, config=config, seed=1).resolutions == first.resolutions
    assert len(calls) == 2
    catalog.remote_catalog.cache_clear()
    assert plan.compile_scene_plan(PROMPT, 2, config=config, seed=1).resolutions == first.resolutions
    assert len(calls) == 4


def test_incremental_refresh_and_failure_keep_last_good_names(config, monkeypatch):
    state = catalog.remote_catalog(config["api_base"])
    pages = iter([page(1), page(2, rows={"color": {**ROWS["color"], "key": "new", "name": "Peach Day"}})])
    monkeypatch.setattr(api_client, "api_request", lambda *a, **kw: next(pages))
    assert not state.lookup(config["api_base"], "Peach Day", [])[0]
    state.next_check = 0
    assert state.lookup(config["api_base"], "Peach Day", [])[0][0]["key"] == "new"

    def offline(*args, **kwargs):
        raise OSError("unavailable")

    monkeypatch.setattr(api_client, "api_request", offline)
    state.next_check = state.rebuild_at = 0
    hits, warning = state.lookup(config["api_base"], "Peach Day", [])
    assert hits and warning


@pytest.mark.parametrize("domain", catalog.DOMAINS)
def test_aliases_and_ambiguity(domain):
    index = catalog.Catalog()
    row = dict(ROWS[domain], aliases=["L'été bleu", "Still Lake"])
    index.add(domain, row, "local")
    original = catalog.resolve("Still-Lake", [index])[0]
    for text in (original["name"], original["id"], "L'ÉTÉ BLEU"):
        assert catalog.resolve(text, [index])[0]["id"] == original["id"]
    index.add(domain, {**row, "key": "second"}, "local")
    conflict = catalog.resolve("Still Lake", [index])[0]
    assert not conflict["confidence"] and len(conflict["candidates"]) == 2
    assert not catalog.resolve("Still Lakes", [index])


def test_offline_examples_and_sound_ids(config):
    config.pop("api_base")
    save_static_registry("sound_v2", {"entries": [{"key": KEY, "count": 1},
                                                 {"key": "s2.00-0-0-0-0", "count": 0}]}, config)
    assert not catalog.lookup_prompt("s2.00-0-0-0-0", config, {}, {})[0]
    for text in (KEY, keyspace.sound_v2_cell_id(KEY), catalog.acoustic_name(KEY)):
        shot = plan.compile_scene_plan(f"A ball. Sound named {text}.", 1, config=config)
        assert shot.spec.pure_sounds[0]["key"] == KEY
    audio = generate_audio_from_pure_sounds(shot.spec.pure_sounds, 1000, seed=1)
    assert len(audio) == 1000 and audio.rms > 0
    assert len({catalog.acoustic_name(keyspace.sound_v2_ordinal_to_key(i))
                for i in range(6144)}) == 6144


def test_long_color_alias_and_unknown_capability(config):
    config.pop("api_base")
    config["registry_mappings"] = [
        dict(ROWS["color"], domain="color", aliases=["Dawn at the edge of the sea"]),
        dict(ROWS["semantic"], domain="semantic", target="scene_type"),
    ]
    for text in ("Dawn at the edge of the sea", "RGB 14 70 121", "Deep Ocean Blue", "#0E4679"):
        result = plan.compile_scene_plan(f"A {text} ball. Far Horizon.", 2, config=config)
        assert subject_rgb(result) == (14, 70, 121)
        assert result.spec.setting != "ocean"
        assert any("scene_type" in w for w in result.warnings)
        assert all(b["domain"] != "semantic" for b in result.bindings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs mux tools")
def test_registry_pair_follows_prompt_roles_across_color_formats(config, tmp_path):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=320, height=192, fps=24)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [
        dict(ROWS["color"], domain="color"),
        dict(domain="color", key="ember", name="Bright Ember", r=240, g=48, b=18),
    ]
    prompt = 'A Deep Ocean Blue ball named "Dot" and a Bright Ember ball named "Pip". "Pip" hits "Dot".'
    generator = ProceduralVideoGenerator(config=config)
    shot = generator.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "pair.mp4")
    report = generator.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["motion_transfer"]["status"] == "pass"
    reverse = 'A Deep Ocean Blue ball hits a Bright Ember ball.'
    assert verify_output(path, reverse, 2, bindings=shot.bindings)["checks"]["motion_transfer"]["status"] == "fail"
    numeric = "A #F03012 ball hits a RGB 14 70 121 ball."
    wrong = [{"domain": "color", "name": "#F03012", "rgb": [0, 255, 0]}]
    assert verify_output(path, numeric, 2, bindings=wrong)["status"] == "pass"
    assert verify_output(path, numeric.replace("#F03012", "#00ff00"), 2)["status"] == "fail"
    conflict = [*shot.bindings, {"domain": "color", "name": "Bright Ember", "rgb": [0, 255, 0]}]
    assert verify_output(path, reverse, 2, bindings=conflict)["status"] == "unsupported"
    assert verify_output(path, numeric.replace("121", "999"), 2)["status"] == "unsupported"


def test_invalid_alias_values_cannot_become_motion_or_color_targets():
    from src.analysis.verification import _requirements

    prompt = "Sound named Red Ball."
    valid = dict(domain="sound", text="Red Ball", recipe=keyspace.sound_v2_cell_summary(KEY))
    assert _requirements(prompt, [valid])[0] == {"acoustics": valid["recipe"]["bins"]}
    for bins in (None, {}, dict(valid["recipe"]["bins"], band=8), dict(valid["recipe"]["bins"], amp=True)):
        bad = dict(valid, recipe={"space": "sound.L1", "bins": bins})
        wants, issues = _requirements(prompt, [bad])
        assert "named_sound" in issues and not wants
    wants, issues = _requirements(prompt, [valid, valid])
    assert "ambiguous_sound" in issues and not wants
    for rgb in (None, [0, 0], [0, 1, 300], [[0], 1, 2]):
        wants, issues = _requirements("A Deep Ocean Blue cube moves right.",
                                       [dict(domain="color", name="Deep Ocean Blue", rgb=rgb)])
        assert "invalid_rgb" in issues and not wants


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs decoded audio and video")
@pytest.mark.parametrize("channels,ordinal", [(1, 48), (2, 48), (1, 43)])
def test_silent_pcm_cannot_supply_named_sound(config, tmp_path, channels, ordinal):
    from src.analysis.verification import verify_output
    from src.audio.v2_synth import synth_v2_cells
    from src.knowledge.extractor_per_instance import _extract_audio_segments

    config.pop("api_base")
    key = keyspace.sound_v2_ordinal_to_key(ordinal)
    config["registry_mappings"] = [dict(domain="sound", name="Mist Whisper", key=key)]
    prompt = "A solid blue frame. Sound named Mist Whisper."
    shot = plan.compile_scene_plan(prompt, 1, config=config, seed=42)
    if ordinal == 48:
        # Default feature values for digital silence collide with this cell.
        pcm = bytes(44100 * 2 * channels)
    else:
        # Another cell in the lowest amplitude bin contains a real signal.
        pcm = synth_v2_cells([ordinal], 1000, seed=42)[0].raw_data
    path = tmp_path / "quiet.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:s=256x144:r=24:d=1",
                    "-f", "s16le", "-ar", "44100", "-ac", str(channels), "-i", "-",
                    "-c:v", "libx264", "-c:a", "aac" if ordinal == 48 else "alac", str(path)],
                   input=pcm, check=True)
    report = verify_output(path, prompt, 1, bindings=shot.bindings)
    segments = _extract_audio_segments(path, 24, 24)
    assert len(segments) == 24
    if ordinal == 48:
        for check in ("sound_cell", "sound_window"):
            assert report["checks"][check]["status"] == "fail"
        assert all(keyspace.measured_sound_key(s) is None for s in segments)
        assert verify_output(path, "A solid blue frame. No sound.", 1)["status"] == "pass"
    else:
        assert report["status"] == "pass", report
        assert sum(keyspace.measured_sound_key(s) == key for s in segments) > 12


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs decoded audio and video")
def test_delivered_clip_keeps_named_rgb_and_acoustic_cell(config, tmp_path):
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=256, height=144, fps=24)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [dict(ROWS[d], domain=d) for d in ("color", "sound")]
    prompt = "A solid Deep Ocean Blue frame. Sound named Glass Chime."
    generator = ProceduralVideoGenerator(config=config)
    generator.prepare(prompt, 1, seed=42)
    path = generate_full_video(prompt, 1, generator=generator, config=config, output_path=tmp_path / "named.mp4")
    decode = ["ffmpeg", "-v", "error", "-i", str(path)]
    rgb = subprocess.check_output([*decode, "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
    pixels = np.frombuffer(rgb, dtype=np.uint8).reshape(-1, 3)
    assert np.mean(np.all(np.abs(pixels - [14, 70, 121]) <= 8, axis=1)) >= .99
    data = subprocess.check_output([*decode, "-ac", "1", "-ar", "44100", "-f", "s16le", "-"])
    pcm = np.frombuffer(data, dtype="<i2").astype(float)
    assert np.max(np.abs(pcm)) > 500
    peak = np.argmax(np.abs(np.fft.rfft(pcm))) * 44100 / len(pcm)
    assert 800 <= peak < 1600
    assert generator.last_verification["checks"]["sound_cell"]["status"] == "pass"

    from src.analysis.verification import verify_output

    bindings = generator.last_plan.bindings
    sound = next(b for b in bindings if b["domain"] == "sound")
    conflict = dict(sound, recipe=keyspace.sound_v2_cell_summary(SECOND["key"]))
    for ordered in ([conflict, *bindings], [*bindings, conflict]):
        result = verify_output(path, prompt, 1, bindings=ordered)
        assert result["status"] == "unsupported", result
        assert "sound_cell" not in result["checks"]
    # An unrelated sound binding must neither select nor displace the named cell.
    unrelated = dict(conflict, text="Copper Tone")
    result = verify_output(path, prompt, 1, bindings=[unrelated, *bindings])
    assert result["status"] == "pass", result
    for suffix in (" Red", " and", "s"):
        wrong = prompt.replace("Glass Chime", "Glass Chime" + suffix)
        assert "sound_cell" not in verify_output(path, wrong, 1, bindings=bindings)["checks"]


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps", [24, 30])
def test_two_sound_cells_have_independent_timing(config, tmp_path, fps):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=320, height=192, fps=fps)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [SECOND, dict(ROWS["sound"], domain="sound")]
    prompt = CUES + " A red ball moves right, then at 2 seconds a blue box moves left."
    generator = ProceduralVideoGenerator(config=config)
    shot = generator.prepare(prompt, 3, seed=42)
    sounds = [b for b in shot.preview()["bindings"] if b["domain"] == "sound"]
    assert [b["startSeconds"] for b in sounds] == [0, 1.25]
    path = generate_full_video(prompt, 3, generator=generator, config=config, output_path=tmp_path / "pair.mp4")
    report = generator.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["motion_timing"]["status"] == "pass"
    assert report["checks"]["sound_switch"]["expected"]["frame"] == round(fps * 1.25)
    # Only alias recipes are evidence. Ignore schedule metadata and array order.
    altered = [dict(b, startSeconds=2.9) for b in reversed(sounds)]
    assert verify_output(path, prompt, 3, bindings=altered)["status"] == "pass"
    late = verify_output(path, prompt.replace("1.25", "1.5"), 3, bindings=altered)
    assert late["checks"]["sound_switch"]["status"] == "fail"
    reverse = prompt.replace("Glass Chime", "TEMP").replace("Copper Tone", "Glass Chime").replace("TEMP", "Copper Tone")
    wrong = verify_output(path, reverse, 3, bindings=altered)
    assert all(wrong["checks"][f"sound_phase_{i}"]["status"] == "fail" for i in (1, 2))
    for invalid in (altered[:1], altered + altered[:1]):
        assert verify_output(path, prompt, 3, bindings=invalid)["status"] == "unsupported"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps", [24, 30])
def test_stereo_registry_layers_are_simultaneous(config, tmp_path, fps):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=256, height=144, fps=fps)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [SECOND, dict(ROWS["sound"], domain="sound")]
    prompt = STEREO + " A red ball moves right while a blue cube moves left."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 1, seed=42)
    sounds = [b for b in shot.preview()["bindings"] if b["domain"] == "sound"]
    assert [b["channel"] for b in sounds] == ["left", "right"]
    path = generate_full_video(prompt, 1, generator=gen, config=config, output_path=tmp_path / "stereo.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    altered = [dict(b, channel="right") for b in reversed(sounds)]
    assert verify_output(path, prompt, 1, bindings=altered)["status"] == "pass"
    wrong = STEREO.replace("Glass Chime", "TEMP").replace("Copper Tone", "Glass Chime").replace("TEMP", "Copper Tone")
    checks = verify_output(path, wrong, 1, bindings=sounds)["checks"]
    assert all(checks[k]["status"] == "fail" for k in ("sound_left", "sound_right", "sound_overlap"))
    for name, audio_filter in [("mono", "pan=mono|c0=c0"),
                               ("offset", "aeval='val(0)*gt(t,0.32)|val(1)*lt(t,0.68)',pan=stereo|c0=c0|c1=c1")]:
        changed = tmp_path / (name + ".mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af", audio_filter,
                        "-c:a", "aac", "-b:a", "192k", str(changed)], check=True)
        checks = verify_output(changed, STEREO, 1, bindings=sounds)["checks"]
        assert checks["sound_overlap"]["status"] == "fail", checks
        assert checks["stereo_channels"]["status"] == ("fail" if name == "mono" else "pass")
        if name == "offset":
            assert checks["sound_left"]["status"] == checks["sound_right"]["status"] == "pass", checks


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps", [24, 30])
def test_timed_stereo_changes_are_independent(config, tmp_path, fps):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=256, height=144, fps=fps)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [SECOND, dict(ROWS["sound"], domain="sound"),
                                   dict(domain="sound", key="s2.07-3-0-1-0", name="Amber Ring")]
    prompt = (STEREO[:-1] + ", then at 0.75s left channel: sound named Copper Tone, "
              "right channel: sound named Glass Chime, then at 1.5s left channel: sound named Amber Ring, "
              "right channel: sound named Glass Chime. A red cube moves up.")
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=42)
    sounds = [b for b in shot.preview()["bindings"] if b["domain"] == "sound"]
    assert [b["startSeconds"] for b in sounds] == [0, 0, .75, .75, 1.5, 1.5]
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "timed.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    altered = [dict(b, startSeconds=0, channel="left") for b in reversed(sounds)]
    checks = verify_output(path, prompt, 2, bindings=altered)["checks"]
    assert checks["sound_overlap_3"]["status"] == "pass"
    assert checks["sound_left_switch_2"]["expected"]["frame"] == round(1.5 * fps)
    assert "sound_right_switch_2" not in checks
    delayed = tmp_path / "delay.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af",
                    "adelay=125|0,atrim=duration=2", "-c:a", "aac", "-b:a", "192k", str(delayed)], check=True)
    checks = verify_output(delayed, prompt, 2, bindings=altered)["checks"]
    assert checks["sound_right_switch_1"]["status"] == "pass", checks
    assert checks["sound_left_switch_1"]["status"] == checks["sound_left_switch_2"]["status"] == "fail"
    short = verify_output(path, prompt.replace("0.75s", "0.05s"), 2, bindings=altered)
    assert short["checks"]["sound_sequence"]["status"] == "unsupported"


MONO = "Mono mix: sound named Low Reed, plus sound named High Bell."
TONES = [dict(domain="sound", key="s2.06-2-0-1-0", name="Low Reed"),
         dict(domain="sound", key="s2.07-5-0-1-2", name="High Bell")]
TRIO = "Mono mix: sound named Copper Pipe, plus sound named Low Reed, plus sound named Silver Whistle."
TRIO_TONES = [dict(domain="sound", key="s2.08-4-0-1-1", name="Copper Pipe"), TONES[0],
              dict(domain="sound", key="s2.07-6-0-1-3", name="Silver Whistle")]
NEAR_TONES = [TRIO_TONES[0], dict(TONES[0], key="s2.06-3-0-1-1"),
              dict(TRIO_TONES[2], key="s2.07-4-0-1-2")]


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps", [24, 30, 60])
@pytest.mark.parametrize("shared_octave", [False, True])
def test_three_mono_tones_require_joint_evidence(config, tmp_path, fps, shared_octave):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=256, height=144, fps=fps)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = NEAR_TONES if shared_octave else TRIO_TONES
    prompt = TRIO + " A red ball moves right."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=42)
    assert shot.spec.sound_pairing == "mono_mix", shot.warnings
    layers = [b for b in shot.bindings if b["domain"] == "sound"]
    assert [(b["gain"], b["startSeconds"]) for b in layers] == [(1/3, 0)]*3
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "trio.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification["checks"]
    bindings = [dict(b, gain=0) for b in reversed(shot.bindings)]
    assert verify_output(path, prompt, 2, bindings=bindings)["status"] == "pass"
    if shared_octave and fps == 60:
        from src.analysis.verification import RATE, _audio, _mono_layers, _requirements

        checks = gen.last_verification["checks"]
        assert [checks[f"sound_layer_{i}"]["observed"]["tonalityFrames"] for i in (1, 2, 3)] == [1, 1, 2]
        # At 60 fps the extra tone sits only two frame bins from the
        # requested carrier. It leaves both the registry cell and octave intact.
        changed = tmp_path / "nearby.mp4"
        effect = "aeval=exprs='val(0)+0.020*sin(2*PI*1200*t)',aformat=channel_layouts=mono"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af", effect,
                        "-c:a", "aac", "-b:a", "192k", str(changed)], check=True)
        checks = verify_output(changed, prompt, 2, bindings=bindings)["checks"]
        assert checks["sound_layer_1"]["status"] == checks["sound_band_coverage"]["status"] == "pass"
        assert checks["sound_tone_isolation"]["status"] == checks["sound_mix"]["status"] == "fail"

        cells = _requirements(prompt, bindings)[0]["mono_mix"]
        audio = _audio(path)[0][:2*RATE].copy()
        # Silence every second frame. A two-frame bandpass could leak
        # the surviving tone into its silent neighbor.
        audio.reshape(120, -1)[1::2] = 0
        results = {}

        def record(key, status, observed, expected):
            results[key] = status, observed

        _mono_layers(path, audio, fps, 120, cells, record)
        assert not results["sound_mix"][0] and results["sound_layer_3"][1]["matches"] <= 30
        for rate, count in [(60, 1), (120, 240)]:
            _mono_layers(path, audio, rate, count, cells, record)
            assert results["sound_mix"][0] is None
    effects = ["bandreject=f=1060:width_type=h:w=500", "highpass=f=600", "lowpass=f=2100"]
    if shared_octave:
        effects = [f"bandreject=f={freq}:width_type=h:w=180" for freq in (1060, 624, 1464)]
    for i, effect in enumerate(effects, 1):
        changed = tmp_path / f"drop-{i}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af", effect,
                        "-c:a", "aac", "-b:a", "192k", str(changed)], check=True)
        checks = verify_output(changed, prompt, 2, bindings=bindings)["checks"]
        assert checks["sound_mix"]["status"] == "fail", checks
        for j in range(1, 4):
            assert checks[f"sound_layer_{j}"]["status"] == ("fail" if i == j else "pass"), checks


@pytest.mark.parametrize("start,length,ok", [(0, 3, False), (27, 2, True), (29, 3, False), (57, 3, False)])
def test_mono_layer_continuity_counts_whole_frames(start, length, ok):
    from src.analysis.verification import _layer_continuity

    present = np.ones((3, 60), dtype=bool)
    present[1, start:start+length] = False
    result = {}

    def record(key, passed, observed, expected):
        result[key] = passed, observed

    _layer_continuity(present, 30, record)
    passed, observed = result["sound_layer_continuity"]
    assert passed == ok and observed["layer"] == 2
    assert observed["startFrame"] == start and observed["frames"] == length


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps,shared", [(12, False), (24, False), (60, True)])
def test_mono_mix_one_layer_drops_across_windows(config, tmp_path, fps, shared):
    from src.analysis.verification import RATE, _audio, verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=160, height=96, fps=fps)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = NEAR_TONES if shared else TRIO_TONES
    prompt = TRIO + " A solid red frame."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "clean.mp4")
    assert gen.last_verification["status"] == "pass"
    pcm = _audio(path)[0][:2*RATE].copy()
    # Remove only the third carrier on either side of the one-second boundary.
    low, high = (1323, 1600) if shared else (3200, 6400)
    for i in range(fps-fps//6, fps+fps//6):
        chunk = pcm[round(i*RATE/fps):round((i+1)*RATE/fps)]
        spectrum = np.fft.rfft(chunk)
        hz = np.fft.rfftfreq(chunk.size, 1/RATE)
        spectrum[(hz >= low) & (hz < high)] = 0
        chunk[:] = np.fft.irfft(spectrum, n=chunk.size)
    edited = tmp_path / "gap.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ar", str(RATE), "-ac", "1",
                    "-i", "-", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                    str(edited)], input=np.rint(pcm).astype("<i2").tobytes(), check=True)
    report = verify_output(edited, prompt, 2, bindings=shot.bindings[::-1])
    checks = report["checks"]
    assert checks["sound_continuity"]["status"] == checks["sound_mix"]["status"] == "pass", checks
    gap = checks["sound_layer_continuity"]
    assert gap["status"] == report["status"] == "fail" and gap["observed"]["layer"] == 3, checks
    assert gap["observed"]["startFrame"] < fps < gap["observed"]["startFrame"] + gap["observed"]["frames"]


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_mono_mix_rejects_unrequested_energy_between_windows(config, tmp_path):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=320, height=192, fps=24)
    config["render"] = {"engine": "procedural", "upgrade_resolution": False}
    config["registry_mappings"] = NEAR_TONES
    prompt = TRIO + " A red ball moves right."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "clean.mp4")
    clean = gen.last_verification["checks"]["sound_band_coverage"]["observed"]
    assert clean["matches"] == 24 and clean["medianFraction"] > .99

    def edited_report(name, extra):
        changed = tmp_path / f"{name}.mp4"
        effect = f"aeval=exprs='val(0)+{extra}',aformat=channel_layouts=mono"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af", effect,
                        "-c:a", "aac", "-b:a", "192k", str(changed)], check=True)
        return verify_output(changed, prompt, 2, bindings=shot.bindings)

    tone = "0.025*sin(2*PI*3600*t)"
    for name, extra, coverage, mix in [
        ("tone", tone, "fail", "fail"),
        ("noise", "0.065*(random(0)-0.5)", "fail", "fail"),
        # Each fixed second has only four contaminated frames. A sliding
        # window sees all eight, leaving a majority but less than 80%.
        ("burst", tone + "*between(t,0.83,1.17)", "fail", "pass"),
        ("brief", tone + "*between(t,0.95,1.075)", "pass", "pass"),
    ]:
        report = edited_report(name, extra)
        checks = report["checks"]
        assert all(checks[f"sound_layer_{i}"]["status"] == "pass" for i in (1, 2, 3)), checks
        assert checks["sound_mix"]["status"] == mix, checks
        assert checks["sound_band_coverage"]["status"] == report["status"] == coverage, checks

    for name, gate, expected, joint in [
        ("steady", "", "fail", "fail"),
        ("across", "*between(t,0.83,1.17)", "fail", "pass"),
        ("short", "*between(t,0.95,1.075)", "pass", "pass"),
    ]:
        report = edited_report(f"in-band-{name}", f"0.020*sin(2*PI*840*t){gate}")
        checks = report["checks"]
        assert all(checks[f"sound_layer_{i}"]["status"] == "pass" for i in (1, 2, 3)), checks
        assert checks["sound_band_coverage"]["status"] == "pass"
        assert checks["sound_mix"]["status"] == joint
        assert report["status"] == checks["sound_tone_isolation"]["status"] == expected


def test_tone_isolation_distinguishes_off_bin_leakage_and_neighboring_layers():
    from src.analysis.verification import _competing_tone

    t = np.arange(1470) / 44100
    hz = np.fft.rfftfreq(t.size, 1/44100)
    intervals = [(800, 1323), (1323, 1600)]
    signal = np.sin(2*np.pi*1065*t) + np.sin(2*np.pi*1350*t)
    assert not _competing_tone(signal, hz, intervals)
    assert _competing_tone(signal + .6*np.sin(2*np.pi*900*t), hz, intervals)
    assert _competing_tone(signal + .6*np.sin(2*np.pi*1530*t), hz, intervals)


@pytest.mark.parametrize("size", [735, 736])
def test_close_tones_require_evidence_in_current_frame(size):
    from src.analysis.verification import _competing_tone

    t = np.arange(2*size) / size
    hz = np.fft.rfftfreq(t.size, 1/44100)
    local_hz = np.fft.rfftfreq(size, 1/44100)
    intervals = [(800, 1323)]
    clean = np.sin(2*np.pi*18*t)
    extra = .6*np.sin(2*np.pi*20*t)
    mixed = clean + extra
    assert not _competing_tone(mixed[:size], local_hz, intervals)
    for current, expected in [(clean, False), (extra, False), (mixed, True)]:
        local = local_hz, np.abs(np.fft.rfft(current[:size]))**2
        assert _competing_tone(mixed, hz, intervals, local=local) is expected


@pytest.mark.parametrize("offset", [-2.3, 2.3])
def test_half_bin_tone_maps_to_the_nearer_local_peak(offset):
    from src.analysis.verification import _competing_tone

    size = 1521
    t = np.arange(2*size) / size
    hz = np.fft.rfftfreq(t.size, 1/44100)
    local_hz = np.fft.rfftfreq(size, 1/44100)
    main = np.sin(2*np.pi*37*t)
    extra = .45*np.sin(2*np.pi*(37+offset)*t)
    mixed = main + extra
    for current, expected in [(main, False), (extra, False), (mixed, True)]:
        local = local_hz, np.abs(np.fft.rfft(current[:size]))**2
        assert _competing_tone(mixed, hz, [(800, 1323)], local=local) is expected


@pytest.mark.parametrize("offset", [1.5, -1.5, 2.5, -2.5])
def test_split_peak_requires_two_local_tones(offset):
    from src.analysis.verification import _competing_tone

    size = 735
    t = np.arange(4*size) / size
    hz = np.fft.rfftfreq(t.size, 1/44100)
    local_hz = np.fft.rfftfreq(size, 1/44100)
    main = np.sin(2*np.pi*18*t)
    extra = .38*np.sin(2*np.pi*(18+offset)*t)
    mixed = main + extra
    for signal, expected in [(main, False), (extra, False), (mixed, True), (main + .4*extra, False)]:
        current = signal[:size]
        local = local_hz, np.abs(np.fft.rfft(current))**2
        assert _competing_tone(mixed, hz, [(800, 1323)], local=local, current=current) is expected


def test_adjacent_tone_needs_asymmetry_and_local_support():
    from src.analysis.verification import _competing_tone

    t = np.arange(4*735) / 44100
    hz = np.fft.rfftfreq(t.size, 1/44100)
    local_hz = np.fft.rfftfreq(735, 1/44100)
    main = np.sin(2*np.pi*1080*t)
    upper = .45*np.sin(2*np.pi*1140*t)
    lower = .45*np.sin(2*np.pi*1020*t)
    mixed = main + upper
    for span, current, expected in [(mixed, mixed, True), (mixed, main, False), (mixed, upper, False),
                                    (mixed + lower, mixed + lower, False)]:
        local = local_hz, np.abs(np.fft.rfft(current[:735]))**2
        assert _competing_tone(span, hz, [(800, 1323)], local=local, current=current[:735]) is expected


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps,attack", [
    (12, 3), (17, 2), (21, 0), (29, 1), (34, 1), (39, 1), (48, 1), (53, 1), (60, 1), (48, 3), (60, 0),
])
def test_mono_adjacent_tone_and_clean_envelopes(config, tmp_path, fps, attack):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=256, height=144, fps=fps)
    config["render"] = {"engine": "procedural", "upgrade_resolution": False}
    config["registry_mappings"] = [dict(t, key=t["key"].replace("-0-1-", f"-0-{attack}-")) for t in NEAR_TONES]
    prompt = TRIO + " A red ball moves right."
    gen = ProceduralVideoGenerator(config=config)
    plan = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "clean.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    if attack != 1:
        return
    changed = tmp_path / "adjacent.mp4"
    effect = "aeval=exprs='val(0)+0.020*sin(2*PI*1140*t)',aformat=channel_layouts=mono"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af", effect,
                    "-c:a", "aac", "-b:a", "192k", str(changed)], check=True)
    checks = verify_output(changed, prompt, 2, bindings=plan.bindings)["checks"]
    assert checks["sound_layer_1"]["status"] == checks["sound_band_coverage"]["status"] == "pass"
    assert checks["sound_tone_isolation"]["status"] == checks["sound_mix"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("band,zcr,fps", [(5, 2, 12), (5, 2, 60), (6, 3, 21), (6, 3, 24)])
def test_shared_tone_pair_requires_distinct_decoded_peaks(config, tmp_path, band, zcr, fps):
    from src.analysis.verification import _requirements, _tone_intervals, verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=160, height=96, fps=fps)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [dict(TONES[0], key=f"s2.08-{band}-0-2-{zcr}"),
                                   dict(TONES[1], key=f"s2.06-{band}-0-1-{zcr}")]
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(MONO, 2, seed=8)
    assert shot.spec.sound_pairing == "mono_mix", shot.warnings
    cells = _requirements(MONO, shot.bindings[::-1])[0]["mono_mix"]
    upper, lower = _tone_intervals(cells)
    assert upper[0] == lower[1] == (2400 if band == 5 else 4853.75)
    path = generate_full_video(MONO, 2, generator=gen, config=config, output_path=tmp_path / "pair.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification["checks"]
    reverse = "Mono mix: sound named High Bell, plus sound named Low Reed."
    assert verify_output(path, reverse, 2, bindings=shot.bindings)["status"] == "pass"

    # A single carrier close to the split can leave energy in both halves.
    changed = tmp_path / "one.mp4"
    effect = f"aeval=exprs='0.06*sin(2*PI*{upper[0]-fps/2}*t)',aformat=channel_layouts=mono"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af", effect,
                    "-c:a", "aac", "-b:a", "192k", str(changed)], check=True)
    checks = verify_output(changed, MONO, 2, bindings=shot.bindings)["checks"]
    assert checks["sound_band_coverage"]["status"] == "pass"
    assert checks["sound_tone_isolation"]["status"] == checks["sound_mix"]["status"] == "fail"


@pytest.mark.parametrize("key", ["s2.06-5-0-2-2", "s2.08-5-0-3-2", "s2.09-5-0-1-2", "s2.02-5-0-1-2"])
def test_shared_tone_pair_limits(config, key):
    config.pop("api_base")
    first = "s2.08-5-0-1-2" if key.startswith("s2.09") else "s2.06-5-0-1-2"
    config["registry_mappings"] = [dict(TONES[0], key=first), dict(TONES[1], key=key)]
    shot = plan.compile_scene_plan(MONO, 2, config=config, seed=8)
    assert not any(b["domain"] == "sound" for b in shot.bindings)
    assert any("Mono mix" in warning for warning in shot.warnings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("keys,fps", [
    (["08-5-0-1-2", "05-5-0-2-2"], 20),
    (["08-6-0-1-3", "05-6-0-2-3", "07-6-0-1-3"], 60),
    (["04-5-0-1-2", "01-5-0-2-2", "03-5-0-1-2"], 12),
])
def test_shared_interval_quiet_layer_stays_measurable(config, tmp_path, keys, fps):
    from copy import deepcopy
    from src.analysis.verification import verify_output
    from src.knowledge.keyspace import sound_v2_cell_summary
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=160, height=96, fps=fps)
    config["render"] = {"engine": "procedural"}
    prompt, aliases = (MONO, TONES) if len(keys) == 2 else (TRIO, TRIO_TONES)
    config["registry_mappings"] = [dict(t, key="s2." + key) for t, key in zip(aliases, keys)]
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=8)
    assert shot.spec.sound_pairing == "mono_mix", shot.warnings
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=8, output_path=tmp_path / "quiet.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification["checks"]

    # Keep the same pitch partition but ask for a louder second layer.
    changed = deepcopy(shot.bindings)
    quiet = next(b for b in changed if b["text"].lower() == aliases[1]["name"].lower())
    amp = int(keys[1][:2]) + 1
    quiet["recipe"] = sound_v2_cell_summary(f"s2.{amp:02}" + keys[1][2:])
    checks = verify_output(path, prompt, 2, bindings=changed)["checks"]
    assert checks["sound_layer_2"]["status"] == checks["sound_mix"]["status"] == "fail"
    assert checks["sound_tone_isolation"]["status"] == "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("count,fps,trios", [
    (3, 12, False), (4, 60, False), (6, 24, False),
    (3, 60, True), (5, 21, True), (6, 12, True),
])
def test_interleaved_tone_groups_require_each_peak(config, tmp_path, count, fps, trios):
    from src.analysis.verification import _requirements, _tone_intervals, verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=160, height=96, fps=fps)
    config["render"] = {"engine": "procedural"}
    names = ["Glass Bell", "High Whistle", "Blue Pipe", "Wind Song", "Copper Chime", "Brass Gong"][:count]
    keys = ["08-5-0-2-2", "07-6-0-1-3", "06-5-0-1-2", "06-6-0-2-3", "08-4-0-1-1", "07-3-0-1-1"]
    if trios:
        keys[4:] = ["07-5-0-1-2", "08-6-0-2-3"]
        if count == 3:
            keys[1] = keys[4]
    config["registry_mappings"] = [dict(domain="sound", key="s2." + key, name=name)
                                   for name, key in zip(names, keys)]
    prompt = "Mono mix: " + ", plus ".join("sound named " + name for name in names) + "."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=8)
    assert shot.spec.sound_pairing == "mono_mix", shot.warnings
    cells = _requirements(prompt, shot.bindings[::-1])[0]["mono_mix"]
    spans = list(_tone_intervals(cells))
    if trios:
        middle = 1 if count == 3 else 4
        assert spans[middle] == pytest.approx((1600+1600/3, 3200-1600/3))
        assert spans[2][1] == spans[middle][0] and spans[0][0] == spans[middle][1]
        if count == 6:
            assert spans[3][1] == spans[1][0] and spans[1][1] == spans[5][0]
    else:
        assert spans[0][0] == spans[2][1] == 2400
    if count >= 4 and not (trios and count == 6):
        assert spans[1][0] == spans[3][1] == 4853.75
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "pairs.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification["checks"]
    from src.analysis.verification import RATE, _audio

    pcm = _audio(path)[0][:2*RATE]
    hz = np.fft.rfftfreq(pcm.size, 1/RATE)
    if trios and count == 3:
        reverse = "Mono mix: " + ", plus ".join("sound named " + name for name in reversed(names)) + "."
        assert verify_output(path, reverse, 2, bindings=shot.bindings)["status"] == "pass"
        # Two carriers straddling the middle third leak into all three
        # partitions, but cannot establish three independent local peaks.
        a, b = spans[1]
        effect = (f"aeval=exprs='0.04*sin(2*PI*{a-fps/4}*t)+0.06*sin(2*PI*{b+fps/4}*t)',"
                  "aformat=channel_layouts=mono")
        changed = tmp_path / "two.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af", effect,
                        "-c:a", "aac", "-b:a", "192k", str(changed)], check=True)
        checks = verify_output(changed, prompt, 2, bindings=shot.bindings)["checks"]
        assert checks["sound_band_coverage"]["status"] == "pass"
        assert checks["sound_tone_isolation"]["status"] == checks["sound_mix"]["status"] == "fail"

    targets = range(count) if trios else ([0, 2] if count == 3 else range(4))
    for i in targets:
        # Erase just one requested partition from delivered AAC.
        low, high = spans[i]
        spectrum = np.fft.rfft(pcm)
        spectrum[(hz >= low) & (hz < high)] = 0
        edited = np.fft.irfft(spectrum, n=pcm.size)
        changed = tmp_path / f"missing{i}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ar", str(RATE), "-ac", "1",
                        "-i", "-", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                        str(changed)], input=np.rint(edited).astype("<i2").tobytes(), check=True)
        checks = verify_output(changed, prompt, 2, bindings=shot.bindings[::-1])["checks"]
        assert checks["sound_mix"]["status"] == checks["sound_tone_isolation"]["status"] == "fail"
        assert [j for j in range(count) if checks[f"sound_layer_{j+1}"]["status"] != "pass"] == [i]


@pytest.mark.parametrize("third", ["08-5-0-2-2", "07-5-0-3-2", "04-3-0-1-1", "08-6-3-1-3"])
def test_shared_tone_groups_reject_ambiguous_overlap(config, third):
    from src.analysis.verification import _requirements
    from src.knowledge.keyspace import sound_v2_cell_summary

    config.pop("api_base")
    keys = ["08-5-0-1-2", "06-5-0-1-2", third]
    rows = [dict(t, key="s2." + key) for t, key in zip(TRIO_TONES, keys)]
    config["registry_mappings"] = rows
    shot = plan.compile_scene_plan(TRIO, 2, config=config, seed=8)
    assert not any(b["domain"] == "sound" for b in shot.bindings)
    bindings = [dict(domain="sound", text=t["name"], recipe=sound_v2_cell_summary(t["key"])) for t in rows]
    assert "mono_mix" not in _requirements(TRIO, bindings)[0]


def test_mono_intervals_follow_prompt_and_require_distinct_regions(config):
    from copy import deepcopy
    from src.analysis.verification import _requirements, _tone_intervals

    config.pop("api_base")
    config["registry_mappings"] = NEAR_TONES
    shot = plan.compile_scene_plan(TRIO, 2, config=config, seed=42)
    wants, _ = _requirements(TRIO, shot.bindings[::-1])
    assert list(_tone_intervals(wants["mono_mix"])) == [(800, 1323), (400, 800), (1323, 1600)]
    # A different amplitude alone cannot separate two layers.
    changed = deepcopy(shot.bindings)
    whistle = next(b for b in changed if b["text"].lower() == "silver whistle")
    whistle["recipe"]["bins"]["zcr"] = 1
    invalid, issues = _requirements(TRIO, changed)
    assert "mono_mix" not in invalid and "sound_sequence" in issues


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("count,fps", [(4, 12), (5, 21), (5, 30), (6, 24), (6, 60)])
def test_dense_mono_mix_requires_every_layer(config, tmp_path, count, fps):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=160, height=96, fps=fps)
    config["render"] = {"engine": "procedural"}
    layers = (TRIO_TONES + [TONES[1], dict(NEAR_TONES[1], name="River Flute"),
                            dict(NEAR_TONES[2], name="Glass Chime")])[:count]
    config["registry_mappings"] = layers
    prompt = "Mono mix: " + ", plus ".join("sound named " + t["name"] for t in layers) + ". A solid blue frame."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=42)
    assert shot.spec.sound_pairing == "mono_mix", shot.warnings
    assert [b["gain"] for b in shot.bindings if b["domain"] == "sound"] == [1/count]*count
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=42, output_path=tmp_path / "mix.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification["checks"]
    # Remove the highest octave without changing the supplied registry bindings.
    changed = tmp_path / "filtered.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af",
                    "lowpass=f=3000,lowpass=f=3000,lowpass=f=3000", "-c:a", "aac", "-b:a", "192k",
                    str(changed)], check=True)
    checks = verify_output(changed, prompt, 2, bindings=shot.bindings[::-1])["checks"]
    assert checks["sound_layer_3"]["status"] == checks["sound_mix"]["status"] == "fail"


def test_mono_tones_reject_partial_locks_and_conflicting_bands(config):
    config.pop("api_base")
    config["registry_mappings"] = TRIO_TONES + [TONES[1]]
    adjacent = plan.compile_scene_plan(TRIO.replace("Silver Whistle", "High Bell"), 2, config=config, seed=42)
    assert adjacent.spec.sound_pairing == "mono_mix"
    for prompt in (TRIO.replace("Silver Whistle", "Unknown"),
                   TRIO[:-1] + ", plus sound named High Bell, plus sound named Low Reed.", TRIO.replace("Silver Whistle", "Copper Pipe")):
        shot = plan.compile_scene_plan(prompt, 2, config=config, seed=42)
        assert not any(b["domain"] == "sound" for b in shot.bindings)
        assert any("Mono mix" in warning for warning in shot.warnings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps", [24, 30])
def test_mono_layers_require_both_bands_in_same_frames(config, tmp_path, fps):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=256, height=144, fps=fps)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = TONES
    prompt = MONO + " A blue cube moves left."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=42)
    assert shot.spec.sound_pairing == "mono_mix"
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "mix.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    bindings = [dict(b, gain=0) for b in reversed(shot.bindings)]
    assert verify_output(path, prompt, 2, bindings=bindings)["status"] == "pass"
    for key, effect in [("sound_layer_1", "highpass=f=1000"), ("sound_layer_2", "lowpass=f=800"),
                        ("mono_channels", "pan=stereo|c0=c0|c1=c0")]:
        changed = tmp_path / (key + ".mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af", effect,
                        "-c:a", "aac", "-b:a", "192k", str(changed)], check=True)
        checks = verify_output(changed, prompt, 2, bindings=bindings)["checks"]
        assert checks[key]["status"] == "fail", checks
        if key != "mono_channels":
            assert checks["sound_mix"]["status"] == "fail"
            assert checks["sound_layer_2" if key.endswith("1") else "sound_layer_1"]["status"] == "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps,flat,reverse", [
    (12, 2, True), (16, 3, False), (21, 3, True), (24, 2, False), (30, 3, True), (60, 3, False),
])
def test_broadband_mono_requires_noise_floor_and_both_carriers(config, tmp_path, fps, flat, reverse):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=160, height=96, fps=fps)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [dict(TONES[0], key="s2.07-3-0-1-1"), dict(TONES[1], key=f"s2.08-5-{flat}-1-2")]
    prompt = ("Mono mix: sound named High Bell, plus sound named Low Reed." if reverse else MONO)
    prompt += " A solid red frame."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=8)
    assert shot.spec.sound_pairing == "mono_mix", shot.warnings
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=8, output_path=tmp_path / "mix.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    for name, effect, layer in [("tone", "highpass=f=1400:p=2", 1), ("carrier", "lowpass=f=1000:p=2", 2),
                                ("floor", "lowpass=f=5000:p=2,lowpass=f=5000:p=2", 2)]:
        changed = tmp_path / f"{name}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af", effect,
                        "-c:a", "aac", "-b:a", "192k", str(changed)], check=True)
        checks = verify_output(changed, prompt, 2, bindings=shot.bindings)["checks"]
        assert checks[f"sound_layer_{3-layer if reverse else layer}"]["status"] == "fail", checks
        assert checks["sound_mix"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps,flat,seed", [(12, 3, 8), (14, 3, 8), (21, 3, 8), (13, 2, 16), (19, 2, 16)])
def test_slow_broadband_mono_preserves_crossings_and_rejects_wrong_floor(config, tmp_path, fps, flat, seed):
    from copy import deepcopy
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=160, height=96, fps=fps)
    config["render"] = {"engine": "procedural"}
    low_key, high_key = ("s2.07-3-0-1-1", "s2.08-4-3-1-1") if flat == 3 else ("s2.07-2-0-1-0", "s2.06-4-2-1-1")
    config["registry_mappings"] = [dict(TONES[0], key=low_key), dict(TONES[1], key=high_key)]
    prompt = MONO + " A solid red frame."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=seed)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=seed, output_path=tmp_path / "mix.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    changed = deepcopy(shot.bindings)
    high = next(b for b in changed if b.get("key") == high_key)
    high["recipe"]["bins"]["flat"] = 2 if flat == 3 else 3
    checks = verify_output(path, prompt, 2, bindings=changed)["checks"]
    assert checks["sound_layer_1"]["status"] == "pass"
    assert checks["sound_layer_2"]["status"] == checks["sound_mix"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps,flat,order", [(12, 2, (0, 1, 2)), (24, 3, (2, 0, 1)), (60, 3, (1, 2, 0))])
def test_broadband_trio_measures_all_layers_in_prompt_order(config, tmp_path, fps, flat, order):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=160, height=96, fps=fps)
    config["render"] = {"engine": "procedural"}
    mappings = [dict(TONES[1], key=f"s2.08-5-{flat}-1-2"), dict(TONES[0], key="s2.07-3-0-1-1"),
                dict(TONES[0], name="Copper Pipe")]
    config["registry_mappings"] = mappings
    cues = [f"sound named {mappings[i]['name']}" for i in order]
    prompt = "A solid red frame. Mono mix: " + ", plus ".join(cues) + "."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=8)
    assert shot.spec.sound_pairing == "mono_mix", shot.warnings
    assert [b["gain"] for b in shot.bindings if b["domain"] == "sound"] == [1/3]*3
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=8, output_path=tmp_path / "mix.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    effects = [(2, "highpass=f=550:p=2"), (1, "bandreject=f=620:width_type=h:w=200"),
               (0, "lowpass=f=1000:p=2"), (0, "lowpass=f=5000:p=2,lowpass=f=5000:p=2")]
    for n, (target, effect) in enumerate(effects):
        changed = tmp_path / f"edited-{n}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af", effect,
                        "-c:a", "aac", "-b:a", "192k", str(changed)], check=True)
        checks = verify_output(changed, prompt, 2, bindings=shot.bindings[::-1])["checks"]
        assert checks[f"sound_layer_{order.index(target)+1}"]["status"] == "fail", checks
        assert checks["sound_mix"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps,order", [(12, (2, 4)), (21, (0, 4, 2)), (24, (3, 1, 4, 0)),
                                        (48, (4, 0, 3, 2, 1)), (60, (1, 2, 3, 4, 5, 0))])
def test_broadband_mix_distinct_lower_intervals(config, tmp_path, fps, order):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=160, height=96, fps=fps)
    config["render"] = {"engine": "procedural"}
    mappings = [TONES[0], dict(TONES[0], name="Glass Note", key="s2.07-3-0-1-1"),
                TRIO_TONES[0], TONES[1], dict(TRIO_TONES[2], key="s2.08-6-3-1-3"),
                dict(TONES[0], name="Wood Chime", key="s2.07-4-0-1-2")]
    if len(order) == 2:
        mappings[4] = dict(TRIO_TONES[2], key="s2.08-5-2-1-2")
    config["registry_mappings"] = [mappings[i] for i in order]
    prompt = "A solid red frame. Mono mix: " + ", plus ".join(
        f"sound named {mappings[i]['name']}" for i in order) + "."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=8)
    assert shot.spec.sound_pairing == "mono_mix", shot.warnings
    assert [b["gain"] for b in shot.bindings if b["domain"] == "sound"] == [1/len(order)]*len(order)
    path = generate_full_video(prompt, 2, generator=gen, config=config, seed=8, output_path=tmp_path / "mix.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    # The high carrier survives this filter, but its upper noise floor does not.
    changed = tmp_path / "filtered.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af",
                    "lowpass=f=7500:p=2,lowpass=f=7500:p=2", "-c:a", "aac", "-b:a", "192k", str(changed)],
                   check=True)
    checks = verify_output(changed, prompt, 2, bindings=shot.bindings[::-1])["checks"]
    assert checks[f"sound_layer_{order.index(4)+1}"]["status"] == checks["sound_mix"]["status"] == "fail"
    assert checks[f"sound_layer_{order.index(2 if 2 in order else 0)+1}"]["status"] == "pass"


@pytest.mark.parametrize("key", ["s2.08-4-3-1-1", "s2.08-6-0-1-3", "s2.07-2-0-1-0"])
def test_broadband_trio_rejects_multiple_floors_and_conflicting_tones(config, key):
    config.pop("api_base")
    config["registry_mappings"] = [dict(TRIO_TONES[0], key=key), TONES[0],
                                   dict(TRIO_TONES[2], key="s2.07-6-2-1-3")]
    shot = plan.compile_scene_plan(TRIO, 2, config=config, seed=42)
    assert not any(b["domain"] == "sound" for b in shot.bindings)
    assert any("Mono mix" in warning for warning in shot.warnings)


def test_broadband_mono_needs_separation(config):
    config.pop("api_base")
    config["registry_mappings"] = [TONES[0], dict(TONES[1], key="s2.08-5-2-1-2")]
    for key in ("s2.08-5-3-1-2", "s2.08-5-0-1-2", "s2.08-6-0-1-3"):
        config["registry_mappings"][0] = dict(TONES[0], key=key)
        rejected = plan.compile_scene_plan(MONO, 2, config=config, seed=42)
        assert not any(b["domain"] == "sound" for b in rejected.bindings)
        assert any("Mono mix" in warning for warning in rejected.warnings)


@pytest.mark.parametrize("key", ["s2.07-2-0-1-0", "s2.06-5-1-1-2", "s2.06-5-0-1-0"])
def test_mono_mix_rejects_indistinct_noisy_and_incompatible_cells(config, key):
    config.pop("api_base")
    config["registry_mappings"] = [TONES[0], dict(TONES[1], key=key)]
    shot = plan.compile_scene_plan(MONO, 2, config=config, seed=42)
    assert not any(b["domain"] == "sound" for b in shot.bindings)
    assert any("Mono mix" in warning for warning in shot.warnings)


def test_invalid_stereo_has_no_partial_lock(config):
    config.pop("api_base")
    config["registry_mappings"] = [SECOND, dict(ROWS["sound"], domain="sound")]
    for name in ("Glass Chime", "Unknown"):
        shot = plan.compile_scene_plan(STEREO.replace("Copper Tone", name), 2, config=config, seed=42)
        assert not any(b["domain"] == "sound" for b in shot.bindings)
        assert any("distinct sound.L1" in warning for warning in shot.warnings)
    for other in (STEREO, STEREO.replace("Copper Tone", "Missing"), STEREO.split(",")[0]):
        shot = plan.compile_scene_plan(STEREO[:-1] + ", then at 1s " + other, 2, config=config, seed=42)
        assert not any(b["domain"] == "sound" for b in shot.bindings)


def test_sound_sequence_limit_has_no_partial_bindings(config):
    config.pop("api_base")
    config["registry_mappings"] = [SECOND, dict(ROWS["sound"], domain="sound")]
    cues = "Sound named Glass Chime"
    for i in range(1, 13):
        name = "Copper Tone" if i % 2 else "Glass Chime"
        cues += f", then at {i}s sound named {name}"
        if i >= 11:
            shot = plan.compile_scene_plan("A solid red frame. " + cues + ".", 13, config=config)
            assert len([b for b in shot.bindings if b["domain"] == "sound"]) == (12 if i == 11 else 0)
            if i == 12:
                assert any("12 timed sounds" in w for w in shot.warnings)


def test_sound_switch_search_agrees_with_all_short_partitions():
    from itertools import combinations
    from src.analysis.verification import _switch_ranges

    rng = np.random.default_rng(42)
    for count in range(2, 6):
        for _ in range(10):
            # Include missed frames and returns to a previous cell.
            observed = rng.integers(-1, 2, size=10)
            masks = np.array([observed == i % 2 for i in range(count)])
            scores = {}
            for cuts in combinations(range(1, 10), count-1):
                edges = (0, *cuts, 10)
                scores[cuts] = sum(m[a:b].sum() for m, a, b in zip(masks, edges, edges[1:]))
            best = max(scores.values())
            optima = [cuts for cuts in scores if scores[cuts] == best]
            assert list(_switch_ranges(masks)) == [(min(col), max(col)) for col in zip(*optima)]


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps", [24, 30])
def test_returning_sound_is_not_a_duplicate_survey_target(config, tmp_path, fps):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=320, height=192, fps=fps)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [SECOND, dict(ROWS["sound"], domain="sound")]
    prompt = ("A red ball moves right while a blue cube moves left. "
              "Sound named Glass Chime, then at 0.6s sound named Copper Tone, "
              "then at 1.5 seconds sound named Glass Chime, then at 2.4s sound named Copper Tone.")
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 3, seed=42)
    sounds = [b for b in shot.bindings if b["domain"] == "sound"]
    assert [b["startSeconds"] for b in sounds] == [0, .6, 1.5, 2.4]
    path = generate_full_video(prompt, 3, generator=gen, config=config, output_path=tmp_path / "sequence.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["motion_timing"]["status"] == "pass"
    for i, t in enumerate((.6, 1.5, 2.4), 1):
        assert report["checks"][f"sound_switch_{i}"]["expected"]["frame"] == round(t * fps)
    altered = [dict(b, startSeconds=0) for b in reversed(sounds)]
    assert verify_output(path, prompt, 3, bindings=altered)["status"] == "pass"
    late = verify_output(path, prompt.replace("1.5", "1.7"), 3, bindings=altered)
    assert [late["checks"][f"sound_switch_{i}"]["status"] for i in (1, 2, 3)] == ["pass", "fail", "pass"]
    assert verify_output(path, prompt.replace("1.5", "0.62"), 3, bindings=sounds)["status"] == "unsupported"
    altered[0]["recipe"] = altered[1]["recipe"]
    assert verify_output(path, prompt, 3, bindings=altered)["status"] == "unsupported"


@pytest.mark.parametrize("cues", [CUES.replace("1.25", "3"), CUES.replace("Copper Tone", "Missing"),
                                  CUES[:-1] + ", then at 1s sound named Glass Chime.",
                                  CUES[:-1] + ", then at 2s sound named Copper Tone.",
                                  CUES[:-1] + ", then at 2s sound named Missing.",
                                  CUES.replace("Copper Tone", "Glass Chime")])
def test_invalid_sound_change_warns_without_partial_lock(config, cues):
    config.pop("api_base")
    config["registry_mappings"] = [SECOND, dict(ROWS["sound"], domain="sound")]
    shot = plan.compile_scene_plan("A solid red frame. " + cues, 3, config=config)
    assert any("timed sound" in w for w in shot.warnings)
    assert not any(b["domain"] == "sound" for b in shot.bindings)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps", [24, 30])
def test_named_sound_must_survive_each_second(config, tmp_path, fps):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=256, height=144, fps=fps)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [dict(ROWS["sound"], domain="sound")]
    prompt = "A solid red frame. Sound named Glass Chime."
    generator = ProceduralVideoGenerator(config=config)
    shot = generator.prepare(prompt, 3, seed=42)
    path = generate_full_video(prompt, 3, generator=generator, config=config, output_path=tmp_path / "full.mp4")
    report = generator.last_verification
    assert report["fps"] == fps
    assert report["status"] == "pass", report
    assert report["checks"]["sound_window"]["observed"]["frames"] == fps
    muted = tmp_path / "dropout.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy",
                    "-af", "volume=0:enable='between(t,1,2)'", "-c:a", "aac", "-b:a", "192k", str(muted)],
                   check=True)
    result = verify_output(muted, prompt, 3, bindings=shot.bindings)
    checks = result["checks"]
    assert checks["sound_cell"]["status"] == "pass", result
    assert checks["sound_window"]["status"] == "fail"
    assert checks["sound_window"]["observed"]["startFrame"] == fps
    assert result["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("side,timed", [("left", True), ("right", False), ("right", True)])
def test_isolated_sound_requires_original_channel_and_silent_partner(config, tmp_path, side, timed):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=256, height=144, fps=24)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [SECOND, dict(ROWS["sound"], domain="sound")]
    cue = CUES if timed else "Sound named Glass Chime."
    prompt = f"{side.title()} channel only: {cue} A red cube moves right. Fixed camera."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=42)
    assert shot.spec.sound_pairing == "isolated"
    sounds = [b for b in shot.bindings if b["domain"] == "sound"]
    assert len(sounds) == (2 if timed else 1)
    assert all(b["channel"] == side and b["exclusive"] for b in sounds)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "solo.mp4")
    result = gen.last_verification
    assert result["status"] == "pass", result
    assert result["checks"]["channel_isolation"]["observed"] <= 1
    if timed:
        assert result["checks"]["sound_switch"]["observed"] == [30, 30]
    other = "left" if side == "right" else "right"
    swapped = prompt.replace(side.title(), other.title())
    checks = verify_output(path, swapped, 2, bindings=shot.bindings)["checks"]
    assert checks["channel_isolation"]["status"] == "fail"
    assert checks["sound_phase_1" if timed else "sound_cell"]["status"] == "fail"
    active = "c0" if side == "left" else "c1"
    for layout, key in [("stereo|c0={0}|c1={0}", "channel_isolation"), ("mono|c0={0}", "stereo_channels")]:
        changed = tmp_path / (key + ".mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy", "-af",
                        "pan=" + layout.format(active), "-c:a", "alac", str(changed)], check=True)
        report = verify_output(changed, prompt, 2, bindings=shot.bindings)
        assert report["checks"][key]["status"] == "fail", report


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps", [24, 30, 60])
def test_timed_channel_handoff_preserves_cell_and_switches(config, tmp_path, fps):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=256, height=144, fps=fps)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [SECOND, dict(ROWS["sound"], domain="sound")]
    prompt = ("Left channel only: sound named Glass Chime, then at 0.75s right channel only: "
              "sound named Glass Chime, then at 1.25s sound named Copper Tone, "
              "then at 1.6s left channel only: sound named Copper Tone. A red cube moves right.")
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=42)
    assert [b["channel"] for b in shot.bindings if b["domain"] == "sound"] == ["left", "right", "right", "left"]
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "swap.mp4")
    result = gen.last_verification
    assert result["status"] == "pass", result
    checks = result["checks"]
    assert max(checks["channel_isolation"]["observed"]) <= 1
    for i, time in enumerate((.75, 1.25, 1.6), 1):
        assert checks[f"sound_switch_{i}"]["expected"]["frame"] == round(time*fps)
    altered = [dict(b, startSeconds=0, channel="right") for b in reversed(shot.bindings)]
    assert verify_output(path, prompt, 2, bindings=altered)["status"] == "pass"
    late = verify_output(path, prompt.replace("0.75", "0.9"), 2, bindings=shot.bindings)["checks"]
    assert late["sound_switch_1"]["status"] == late["channel_isolation"]["status"] == "fail"
    leaked = tmp_path / "both.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy",
                    "-af", "pan=stereo|c0=c0+c1|c1=c0+c1", "-c:a", "alac", str(leaked)], check=True)
    copied = verify_output(leaked, prompt, 2, bindings=shot.bindings)["checks"]
    assert copied["channel_isolation"]["status"] == "fail"
    assert copied["sound_switch_1"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("isolated", [True, False])
def test_rapid_channel_changes_at_60_fps(config, tmp_path, isolated):
    from src.analysis.verification import verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=256, height=144, fps=60)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [SECOND, dict(ROWS["sound"], domain="sound")]
    if isolated:
        cues = ["Right channel only: sound named Glass Chime", "Left channel only: sound named Glass Chime"]*6
        key = "sound_switch_5"
    else:
        cues = ["Left channel: sound named Glass Chime, right channel: sound named Copper Tone",
                "Left channel: sound named Copper Tone, right channel: sound named Glass Chime"]*3
        key = "sound_right_switch_2"
    cuts = [round(120*i/len(cues)) for i in range(1, len(cues))]
    prompt = cues[0] + "".join(f", then at {cut/60:.8f} seconds {cue}" for cut, cue in zip(cuts, cues[1:]))
    prompt += ". A solid blue frame. No motion."
    gen = ProceduralVideoGenerator(config=config)
    shot = gen.prepare(prompt, 2, seed=8)
    path = generate_full_video(prompt, 2, generator=gen, config=config, output_path=tmp_path / "rapid.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", {k: v for k, v in report["checks"].items() if v["status"] != "pass"}
    assert report["frames"] == 120 and report["audioChannels"] == 2
    frame = report["checks"][key]["expected"]["frame"]
    late = prompt.replace(f"{frame/60:.8f} seconds", f"{(frame+3)/60:.8f} seconds")
    assert verify_output(path, late, 2, bindings=shot.bindings)["checks"][key]["status"] == "fail"


def test_isolated_wav_and_unresolved_cue(config, tmp_path):
    import wave

    from src.audio.sound import generate_audio_only

    config.pop("api_base")
    config["registry_mappings"] = [dict(ROWS["sound"], domain="sound")]
    prompt = "Right channel only: sound named Glass Chime."
    shot = plan.compile_scene_plan(prompt, 2, config=config, seed=42)
    path = generate_audio_only(2, tmp_path / "right.wav", pure_sounds=shot.spec.pure_sounds,
                               pairing_kind=shot.spec.sound_pairing, seed=42)
    with wave.open(str(path), "rb") as wav:
        assert wav.getnchannels() == 2
        data = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").reshape(-1, 2)
    assert not data[:, 0].any() and data[:, 1].any()
    handoff = prompt[:-1] + ", then at 0.75s left channel only: sound named Glass Chime."
    routed = plan.compile_scene_plan(handoff, 2, config=config, seed=42)
    path = generate_audio_only(2, tmp_path / "switched.wav", pure_sounds=routed.spec.pure_sounds,
                               pairing_kind=routed.spec.sound_pairing, seed=42)
    with wave.open(str(path), "rb") as wav:
        cut = round(.75*wav.getframerate())
        switched = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").reshape(-1, 2)
    np.testing.assert_array_equal(switched[:cut], data[:cut])
    np.testing.assert_array_equal(switched[cut:], data[cut:, ::-1])
    unchanged = plan.compile_scene_plan(handoff.replace("left", "right"), 2, config=config, seed=42)
    assert not any(b["domain"] == "sound" for b in unchanged.bindings)
    unresolved = plan.compile_scene_plan(prompt[:-1] + ", then at 1s sound named Missing.",
                                         2, config=config, seed=42)
    assert not any(b["domain"] == "sound" for b in unresolved.bindings)
    assert unresolved.warnings


def test_named_sound_fields_cannot_be_assembled_from_different_channels(monkeypatch):
    from src.analysis import verification

    target = dict(zip(verification.SOUND_V2_FIELDS, [8, 4, 0, 1, 0]))
    # Each channel fails a different field throughout the clip.
    measured = np.tile([[7, 4, 0, 1, 0], [8, 3, 0, 1, 0]], (48, 1, 1))
    monkeypatch.setattr(verification, "_measured_bins", lambda *_: measured)
    report, checks = {}, {}
    verification._acoustics(None, 24, 48, target, lambda k, ok, *_: checks.update({k: ok}), report)
    assert all(checks["sound_" + field] for field in target)
    assert not checks["sound_cell"] and not checks["sound_window"]
    assert report["soundChannelMatches"] == [[0, 0]]


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("sequence", [False, True])
@pytest.mark.parametrize("codec", ["aac", "alac"])
def test_unassigned_sound_needs_all_bins_in_one_delivered_channel(config, tmp_path, sequence, codec):
    from src.analysis.verification import _audio, verify_output
    from src.knowledge.extractor_per_instance import _extract_audio_segments
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=256, height=144, fps=24)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [SECOND, dict(ROWS["sound"], domain="sound")]
    prompt = CUES if sequence else "Sound named Glass Chime."
    generator = ProceduralVideoGenerator(config=config)
    shot = generator.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "mono.mp4")
    assert generator.last_verification["status"] == "pass"
    original = _audio(path)[0][:88200]
    rng = np.random.default_rng(42)
    # An exact mono downmix can conceal loud noise in both speakers.
    noise = rng.choice([-1, 1], size=len(original)) * np.minimum(15000, 32767-abs(original))
    noisy = np.column_stack([original+noise, original-noise])
    assert np.array_equal(noisy.mean(axis=1), original)
    moved = np.zeros((len(original), 6))
    cut = round(1.25*44100)
    moved[:cut, 1], moved[cut:, 4] = original[:cut], original[cut:]
    for name, pcm in [("opposite", np.column_stack([original, -original])), ("moved", moved), ("noisy", noisy)]:
        out = tmp_path / (name + ".mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ar", "44100",
                        "-ac", str(pcm.shape[1]), "-i", "-", "-map", "0:v", "-map", "1:a",
                        "-c:v", "copy", "-c:a", codec, "-b:a", "384k", str(out)],
                       input=pcm.astype("<i2").tobytes(), check=True)
        report = verify_output(out, prompt, 2, bindings=shot.bindings)
        checks = report["checks"]
        if name == "noisy":
            assert checks["sound_phase_1" if sequence else "sound_cell"]["status"] == "fail", report
        else:
            assert report["status"] == "pass", report
            if sequence:
                assert checks["sound_switch"]["observed"] == [30, 30]
        assert report["audioChannels"] == pcm.shape[1]
        counts = np.asarray(report["soundChannelMatches"])
        assert counts.shape == (2 if sequence else 1, pcm.shape[1])
        # Discovery must neither invent the clean downmix nor lose opposing channels.
        segments = _extract_audio_segments(out, 24, 48)
        assert len(segments) == 48
        assert all(keyspace.measured_sound_key(s) is None for s in segments)
        channels = {obs["channel"] for key, obs in keyspace.sound_observations(segments)
                    if key in (KEY, SECOND["key"])}
        assert channels == {"moved": {1, 4}, "opposite": {0, 1}, "noisy": set()}[name]
        if name == "moved":
            assert counts[:, 1].sum() >= 29 and counts[:, 4].sum() >= 17
            assert not counts[:, [0, 2, 3, 5]].any()
        elif name == "noisy":
            assert not counts.any()


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("sequence", [False, True])
def test_loss_straddling_sound_windows(config, tmp_path, sequence):
    from src.analysis.verification import _audio, _measured_bins, verify_output
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config.pop("api_base")
    config["output"].update(width=256, height=144, fps=24)
    config["render"] = {"engine": "procedural"}
    config["registry_mappings"] = [SECOND, dict(ROWS["sound"], domain="sound")]
    prompt = CUES.replace("1.25", "2") if sequence else "Sound named Glass Chime."
    generator = ProceduralVideoGenerator(config=config)
    shot = generator.prepare(prompt, 3, seed=42)
    path = generate_full_video(prompt, 3, generator=generator, config=config, output_path=tmp_path / "full.mp4")
    assert generator.last_verification["status"] == "pass"
    muted = tmp_path / "boundary.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-c:v", "copy",
                    "-af", "volume=0:enable='between(t,0.65,1.35)'", "-c:a", "aac", "-b:a", "192k", str(muted)],
                   check=True)
    measured = _measured_bins(_audio(muted)[0], 24, 48)
    matches = (measured == [8, 4, 0, 1, 0]).all(axis=1)
    assert matches[:24].mean() > .5 and matches[24:].mean() > .5
    checks = verify_output(muted, prompt, 3, bindings=shot.bindings)["checks"]
    if sequence:
        assert checks["sound_phase_1"]["status"] == "fail"
        assert checks["sound_phase_2"]["status"] == checks["sound_switch"]["status"] == "pass"
    else:
        assert checks["sound_cell"]["status"] == "pass"
        assert checks["sound_window"]["status"] == "fail"
        assert 0 < checks["sound_window"]["observed"]["startFrame"] < 24
