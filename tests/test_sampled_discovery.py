"""Stride sampling must preserve source timestamps and per-frame sound evidence."""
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


def test_invalid_stride(clip):
    with pytest.raises(ValueError, match="sample_every"):
        read_video_once(clip, sample_every=0)
