"""Stride sampling must preserve source timestamps and per-frame sound evidence."""
import shutil
import subprocess

import imageio_ffmpeg
import numpy as np
import pytest

from src.knowledge.extractor_per_instance import (
    extract_dynamic_per_window, extract_static_per_frame, read_video_once,
)


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    path = tmp_path_factory.mktemp("sampled") / "sample.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=s=128x80:r=25:d=2", "-f", "lavfi", "-i",
                    r"aevalsrc=if(lt(t\,1)\,0\,0.6*sin(2*PI*860*t)):s=44100:d=2",
                    "-c:v", "libx264", "-c:a", "alac", str(path)], check=True)
    return path


@pytest.mark.parametrize("stride,limit", [(1, None), (2, None), (3, None), (5, 8)])
def test_sampled_frames_keep_their_sound_cell_and_source_index(clip, stride, limit):
    original, _, _, _, audio = read_video_once(clip)
    options = dict(sample_every=stride, max_frames=limit)
    frames, fps, _, _, sound = read_video_once(clip, **options)
    assert fps == 25
    assert len(audio) == len(original) == 50
    assert sound == audio[::stride][:limit]
    assert np.array_equal(frames, original[::stride][:limit])
    static = list(extract_static_per_frame(clip, **options))
    indices = list(range(0, 50, stride))[:limit]
    assert [item["frame_index"] for item in static] == indices
    assert [item["time_seconds"] for item in static] == [i / 25 for i in indices]
    assert [item["sound"] for item in static] == sound
    assert all(bool(item.get("v2_key")) == (i >= 25) for item, i in zip(sound, indices))


@pytest.mark.parametrize("stride,limit,end", [(2, None, 2), (3, None, 2), (5, 8, 1.6)])
def test_windows_follow_source_clock_including_partial_tail(clip, stride, limit, end):
    first, last = extract_dynamic_per_window(clip, sample_every=stride, max_frames=limit)
    assert first["start_seconds"] == 0
    assert first["end_seconds"] == last["start_seconds"] == 1
    assert last["end_seconds"] == end
    assert last["time"]["duration"] == pytest.approx(end - 1)
    assert last["time"]["fps"] == 25
    assert first["audio_semantic"]["presence"] == "silence"
    assert last["audio_semantic"]["presence"] == "full"


def test_unified_growth_sees_second_window(clip, tmp_path, monkeypatch):
    from src import api_client
    from src.knowledge import growth_per_instance as growth

    monkeypatch.delenv("API_BASE", raising=False)
    monkeypatch.setattr(api_client, "api_request", lambda *a, **kw: pytest.fail("unexpected request"))
    windows = []

    record = growth.ensure_dynamic_audio_semantic_in_registry

    def capture(window, **kwargs):
        if "start_seconds" in window:
            windows.append((window["start_seconds"], window["audio_semantic"]["presence"]))
        return record(window, **kwargs)

    monkeypatch.setattr(growth, "ensure_dynamic_audio_semantic_in_registry", capture)
    cfg = {"output": {"dir": str(tmp_path / "output")}}
    counts, rows = growth.grow_all_from_video(clip, config=cfg, sample_every=3,
                                              static_focus="sound", collect_novel_for_sync=True)
    assert windows == [(0, "silence"), (1, "full")]
    assert counts["sound_v2"] > 0
    assert any(row["key"].startswith("s2.") for row in rows["static_sound"])


@pytest.mark.parametrize("limit", [None, 7])
def test_irregular_video_cannot_supply_sampled_evidence(tmp_path, limit):
    path = tmp_path / "irregular.mp4"
    # Frame eight is skipped at stride three. Validate its time before sampling.
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
                    "-i", "color=blue:s=128x80:r=24:d=2", "-vf",
                    r"settb=1/120000,setpts=PTS+0.4*eq(N\,8)/(FR*TB)", "-enc_time_base:v", "1:120000",
                    "-fps_mode", "passthrough", "-c:v", "libx264", "-bf", "0", str(path)], check=True)
    with pytest.raises(ValueError, match="Irregular video timing"):
        read_video_once(path, sample_every=3, max_frames=limit)


@pytest.mark.parametrize("limit", [None, 7])
def test_fractional_clock_for_b_frames_and_sound(tmp_path, limit):
    from src.analysis.verification import verify_output

    path = tmp_path / "fractional.mp4"
    samples = np.random.default_rng(17).integers(-6000, 6000, 90000, dtype="<i2")
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
                    "-i", "color=blue:s=128x80:r=24000/1001:d=2", "-f", "s16le", "-ar", "44100",
                    "-ac", "1", "-i", "-", "-c:v", "libx264", "-bf", "3", "-c:a", "alac", str(path)],
                   input=samples.tobytes(), check=True)
    frames, fps, _, _, audio = read_video_once(path, max_frames=limit, sample_every=3)
    report = verify_output(path, "A solid blue frame.", 2)
    assert report["status"] == "pass", report
    assert fps == report["fps"] == 24000/1001
    assert len(frames) == len(audio) == (limit or 16)
    for i, segment in enumerate(audio):
        start, end = [round(frame * 44100 * 1001 / 24000) for frame in (3*i, 3*i+1)]
        expected = np.sqrt(np.mean(samples[start:end].astype(float)**2))/32768
        assert segment["amplitude"] == pytest.approx(expected, abs=1e-12)


@pytest.mark.parametrize("layout", ["mono", "opposite", "surround"])
def test_window_presence_follows_active_channel(tmp_path, layout):
    path = tmp_path / "levels.mp4"
    tone = np.rint(22000*np.sin(2*np.pi*800*np.arange(44100)/44100)).astype("<i2")
    active = np.concatenate([tone*0, tone//100, tone])
    channels = {"mono": [active], "opposite": [active, -active],
                "surround": [active*0]*4 + [active, active*0]}[layout]
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
                    "-i", "color=blue:s=128x80:r=24:d=3", "-f", "s16le", "-ar", "44100",
                    "-ac", str(len(channels)), "-i", "-", "-c:v", "libx264", "-c:a", "alac", str(path)],
                   input=np.column_stack(channels).tobytes(), check=True)
    windows = list(extract_dynamic_per_window(path, sample_every=3))
    assert [w["audio_semantic"]["presence"] for w in windows] == ["silence", "ambient", "full"]


@pytest.mark.parametrize("kind", [
    "hold", "flash", "cut", "fade", "dissolve", "left", "right", "up", "down", "striped", "uneven"])
def test_transition_growth_requires_a_visible_edit(tmp_path, kind):
    from src.knowledge import growth_per_instance as growth

    path = tmp_path / "edit.mp4"
    # Same mean RGB across the two endpoints, except for the fade to black.
    a = np.full((96, 160, 3), [210, 32, 32], dtype=np.uint8)
    b = a[..., ::-1]
    frames = np.repeat(a[None], 48, axis=0)
    for i in range(48):
        t = np.clip((i-18)/12, 0, 1)
        if (kind == "cut" and i >= 24) or (kind == "flash" and i == 24):
            frames[i] = b
        elif kind == "fade":
            frames[i] = (1-t)*a
        elif kind == "dissolve":
            frames[i] = (1-t)*a + t*b
        elif kind in ("up", "down", "left", "right"):
            row, col = np.indices(a.shape[:2])
            mask = {"up": row >= (1-t)*96, "down": row < t*96,
                    "left": col >= (1-t)*160, "right": col < t*160}[kind]
            frames[i, mask] = b[mask]
        elif kind == "striped":
            # Reveal alternate columns within each half. The midpoint looks like a perfect wipe.
            x = np.arange(160)
            mask = x//80*80 + x%2*40 + (x%80)//2 < t*160
            frames[i][:, mask] = b[:, mask]
        elif kind == "uneven":
            # Independently fading halves meet at exactly 50% in the middle.
            mix = t + np.where(np.arange(160) < 80, 1, -1)[:, None]*.15*np.sin(2*np.pi*t)
            frames[i] = (1-mix)*a + mix*b
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "160x96", "-r", "24", "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    str(path)], input=frames.tobytes(), check=True)
    for stride in (1, 2):
        opening, second = extract_dynamic_per_window(path, sample_every=stride)
        assert not opening["transition"]
        rows = []
        cfg = {"output": {"dir": str(tmp_path / str(stride) / "output")}}
        growth.ensure_dynamic_transition_in_registry(second, config=cfg, out_novel=rows)
        if kind in ("hold", "flash", "striped", "uneven"):
            assert not second["transition"] and not rows
            continue
        row, = rows
        assert row["evidence_tier"] == "observed"
        assert row["duration_seconds"] == (0 if kind == "cut" else .5)
        if kind in ("left", "right", "up", "down"):
            assert row["type"] == "wipe" and row["direction"] == kind
            assert row["key"] == f"wipe_{kind}_0.5"
            assert row["name"] == f"Wipe {kind.title()} · 0.5 s"
        else:
            assert row["type"] == kind and kind.title() in row["name"]
            assert "direction" not in row


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_low_contrast_transition_at_60_fps(tmp_path):
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config = {"generation_mode": "production", "feedback_probe": True,
              "output": {"dir": str(tmp_path / "output"), "width": 256, "height": 144, "fps": 60},
              "render": {"engine": "procedural"},
              "registry_mappings": [dict(domain="color", name="Dark Ember", key="ember", r=215, g=0, b=0)]}
    prompt = "A solid red frame. Wipe left to solid Dark Ember at 0.75 seconds over 0.5 seconds. No sound."
    generator = ProceduralVideoGenerator(config=config)
    path = generate_full_video(prompt, 2, generator=generator, config=config, output_path=tmp_path / "edit.mp4")
    assert generator.last_verification["status"] == "pass"
    for stride in (1, 2):
        _, second = extract_dynamic_per_window(path, sample_every=stride)
        transition = second["transition"]
        assert transition["type"] == "wipe" and transition["direction"] == "left"
        assert transition["duration_seconds"] == pytest.approx(.5, abs=stride/60 + .001)


def test_transition_directions_coexist_with_primitive(tmp_path):
    from src.knowledge import growth_per_instance as growth

    rows = []
    cfg = {"output": {"dir": str(tmp_path / "output")}}
    for direction in (None, "up", "down", "left", "right", "up"):
        transition = {"type": "wipe", "duration_seconds": .5}
        if direction:
            transition["direction"] = direction
        growth.ensure_dynamic_transition_in_registry({"transition": transition}, config=cfg, out_novel=rows)
    assert [r["key"] for r in rows] == [
        "wipe_0.5", "wipe_up_0.5", "wipe_down_0.5", "wipe_left_0.5", "wipe_right_0.5"]
    assert len({r["name"] for r in rows}) == 5


def test_invalid_stride(clip):
    with pytest.raises(ValueError, match="sample_every"):
        read_video_once(clip, sample_every=0)
