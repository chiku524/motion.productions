"""Counterexamples are deliberately independent of the procedural renderer."""
import json
import shutil
import subprocess
from threading import Thread

import imageio_ffmpeg
import numpy as np
import pytest
import requests

from scripts import procedural_render_server as server
from scripts.verify_output import evaluate
from src.analysis.verification import header_value, verify_output
from src.pipeline import generate_full_video
from src.procedural.generator import ProceduralVideoGenerator

BRIEF = "A red ball bounces twice to the right with progressively quieter impact sounds. Fixed camera."


@pytest.mark.parametrize("start,length", [(0, 4410), (40900, 4409), (40900, 4410), (83790, 4410)])
def test_continuity_counts_exact_routed_samples(start, length):
    from src.analysis.verification import _sound_continuity

    pcm = np.full((88200, 2), -32768, dtype=np.int16)
    pcm[start:start+length, 0] = 1
    pcm[start:start+length, 1] = -1
    # The inactive speaker remains loud across the handoff.
    pcm[:44100, 1] = pcm[44100:, 0] = 100
    checks = {}

    def check(name, passed, observed, expected):
        checks[name] = passed, observed

    _sound_continuity(pcm, 24, 48, {"sound_sides": ["left", "right"], "sound_times": [1]}, check)
    passed, gap = checks["sound_continuity"]
    assert passed == (length < 4410)
    assert gap["startSample"] == start and gap["silentSamples"] == length
    _sound_continuity(pcm, 24, 48, {}, check)
    assert checks["sound_continuity"][0]


def test_weakest_window_matches_direct_scan():
    from src.analysis.verification import _weakest_window

    rng = np.random.default_rng(42)
    for frames, fps in [(6, 24), (41, 24), (73, 29.97), (232, 60)]:
        for count in (frames, frames-1):
            matches = rng.random(count) > .33
            groups = np.array_split(matches, max(1, round(frames / fps)))
            width = min(count, round(fps))
            groups.extend(matches[i:i+width] for i in range(count-width+1))
            start, hits, size = _weakest_window(matches, fps, frames)
            assert hits == matches[start:start+size].sum()
            assert hits / size == min(group.mean() for group in groups)


def test_crowded_background_requires_texture_and_preserves_core_drift():
    from src.analysis.verification import _background

    first = np.zeros((120, 120, 3), dtype=int)
    box = (28, 28, 64, 64)
    # Texture confined to the area near the actor cannot establish a fixed camera.
    first[10:110:2, 10:110] = 100
    assert _background(first, first, [box], {}, 1) is None
    first[::2] = 100
    assert _background(first, first, [(24, 24, 72, 72)], {}, 1) is None
    changed = first.copy()
    changed[:7] += 12
    changed[-7:] += 12
    # The larger sample averages below five, but the distant strips disagree.
    stats = {}
    assert _background(changed, first, [box], stats, 7) > 5
    assert stats["backgroundRecovery"]["minCoreFrame"] == 7
    changed = first.copy()
    changed[12:108, 12:108] += 32
    assert _background(changed, first, [box], {}, 8) > 5


def encode(path, *, delay=0, reverse=False, drift=False, solid=False, missing=False, mute=False, crossing=None,
           contrast=None, box=False, partner=False, texture=False, grid_width=12, grid_shift=0, swap_at=None,
           missing_at=None, perspective=.4, lateral=0., angle=0., full_height=False, front_pass=False,
           broken=False, panel_width=160, panel_height=112, wide_rows=False, cross_half=None):
    frames = []
    vertical = front_pass or texture in ("vertical_cross", "vertical_grid", "vertical_diamond", "vertical_perspective",
                           "vertical_panel")
    y, x = np.indices((144, 256))
    for i in range(48):
        background = ((x + (i * 2 if drift else 0)) % 200).astype(np.uint8)
        frame = np.repeat(background[..., None], 3, axis=2)
        if texture:
            # Independent patches of the subject's exact hue on a textured field.
            if texture == "bands":
                frame[((y >= 70) & (y < 74)) | ((x >= 104) & (x < 108))] = (12, 12, 225)
            elif texture == "rotated":
                co, si = np.cos(angle), np.sin(angle)
                u, v = co*x + si*y, co*y - si*x
                grid = ((u+grid_shift) % 52 < grid_width) | ((v+grid_shift) % 52 < grid_width)
                frame[grid] = (12, 12, 225)
            elif texture in ("tilt", "reverse_tilt", "shallow", "reverse_shallow", "oblique", "reverse_oblique"):
                v = 143-y if texture.startswith("reverse_") else y
                a, b, period = {"tilt": (1, 2, 112), "shallow": (1, 3, 160),
                                "oblique": (2, 3, 184)}[texture.removeprefix("reverse_")]
                grid = ((a*x+b*v+grid_shift) % period < grid_width) | ((b*x-a*v+grid_shift) % period < grid_width)
                frame[grid] = (12, 12, 225)
            elif texture in ("perspective", "vertical_perspective"):
                # A projective transform with one or two finite vanishing points.
                scale = 1 + perspective*(y-72)/144 + lateral*(x-128)/256
                u, v = (x-128)/scale, (y-72)/scale
                grid = (np.minimum(abs(abs(u+grid_shift)-26), abs(abs(u+grid_shift)-78)) < grid_width/2)
                cross = (abs((v+24) % 48 - 24) < grid_width/2)
                if lateral:
                    cross &= abs(v) < 60
                frame[grid | cross] = (12, 12, 225)
            elif texture in ("diamond", "vertical_diamond"):
                grid = ((x+y+grid_shift) % 64 < grid_width) | ((x-y+grid_shift) % 64 < grid_width)
                frame[grid] = (12, 12, 225)
            elif texture in ("panel", "vertical_panel"):
                panel = (x >= grid_shift) & (x < grid_shift+panel_width)
                if not full_height:
                    panel &= (y >= 72-panel_height//2) & (y < 72+panel_height//2)
                upright = (x-grid_shift+24) % 48 < grid_width
                pitch, phase = (40, 32) if wide_rows else (40, 12) if panel_height == 112 else (28, 2)
                across = (y+phase) % pitch < grid_width
                if broken == "long":
                    upright &= (y+14) % 56 >= 12
                    across &= (x-grid_shift+30) % 80 >= 16
                elif broken:
                    upright &= (y+4) % 32 >= 6
                    across &= (x-grid_shift+16) % 40 >= 8
                frame[panel & (upright | across)] = (12, 12, 225)
            elif texture in ("grid", "vertical_grid"):
                half = 5 if texture == "vertical_grid" else 4
                frame[(abs(y % 48 - 23.5) < half) | (abs(x % 64 - 31.5) < half)] = (12, 12, 225)
            elif texture in ("cross", "vertical_cross"):
                half = cross_half or (10 if texture == "vertical_cross" else 8)
                frame[72-half:72+half] = (12, 12, 225)
                frame[:, 128-half:128+half] = (12, 12, 225)
            elif texture == "broad":
                frame[64:80] = (12, 12, 225)
            elif texture == "curves":
                frame[(abs(y - 72 - 16*np.sin(x/18)) <= 2) | (abs(y - x + 48) <= 3)] = (12, 12, 225)
            else:
                frame[(y % 18 < 5) & (x % 16 < 5) & ((y < 50) | (y > 92))] = (12, 12, 225)
            dx, dy = x - (48 + 3*i), y - 72
            radius = 24 if texture in ("panel", "vertical_panel", "rotated", "cross", "vertical_cross",
                                       "grid", "vertical_grid",
                                       "diamond", "vertical_diamond", "tilt", "reverse_tilt", "shallow",
                                       "reverse_shallow", "oblique", "reverse_oblique",
                                       "perspective", "vertical_perspective") else 15
            square = not box if i == swap_at else box
            mask = np.maximum(abs(dx), abs(dy)) < radius if square else dx**2 + dy**2 < radius**2
            if not (missing and i == 20) and i != missing_at:
                frame[mask] = (12, 12, 225)
            if partner:
                frame[(x - 128)**2 + (y - 24)**2 < 15**2] = (12, 12, 225)
        elif contrast is not None:
            # The intensity gradient and subject share the same RGB channel spread.
            level = 60 + x // 16 + y // 24
            frame = (level[..., None] + [0, 0, 100]).astype(np.uint8)
            dx, dy = x - (48 + 3*i), y - 45
            mask = np.maximum(abs(dx), abs(dy)) < 15 if box else dx**2 + dy**2 < 15**2
            if not (missing and i == 20):
                frame[mask] = frame[mask].astype(int) + contrast
            if partner:
                frame[(x - (208 - 3*i))**2 + (y - 105)**2 < 15**2] = (225, 12, 12)
        elif crossing:
            distance = 4 * (i - 24)
            if crossing == "reverse" and i == 8:
                distance -= 16
            if crossing == "jump" and i < 10:
                distance = -96
            offset = 20 if crossing == "detour" and 6 <= i <= 10 else 0
            shift = 16 if crossing == "target" and 6 <= i <= 10 else 0
            mover = (x - 128 - distance) ** 2 + (y - 72 - offset) ** 2 < 16 ** 2
            target = (x - 128) ** 2 + (y - 72 - shift) ** 2 < 16 ** 2
            if (crossing == "cut" and abs(distance) < 32) or (crossing == "dropout" and i == 38):
                mover[:] = False
            frame[mover] = (240, 14, 14)
            frame[target & ~mover if front_pass else target] = (14, 14, 240)
        elif solid:
            frame[:] = (255, 0, 0)
        elif not (missing and i == 20):
            cy = 40 + 68 * (1 - abs(i % 24 - 12) / 12) ** 2
            frame[(x - (25 + 4 * i)) ** 2 + (y - cy) ** 2 < 16 ** 2] = (240, 14, 14)
        frames.append(frame.transpose(1, 0, 2) if vertical else frame)
    pcm = np.zeros(48000)
    for i, start in enumerate([12000, 36000]):
        amp = [12000, 5000][1 - i if reverse else i]
        pcm[start + delay:start + delay + 1200] = amp * np.sin(np.arange(1200) * .13)
    audio = path.with_suffix(".pcm")
    audio.write_bytes(pcm.astype("<i2").tobytes())
    args = [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-f", "rawvideo",
            "-s", "144x256" if vertical else "256x144",
            "-pix_fmt", "rgb24", "-framerate", "24", "-i", "-",
            "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", str(audio), "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-c:a", "aac"]
    if mute:
        args += ["-af", "volume=0"]
    subprocess.run([*args, str(path)], input=np.asarray(frames).tobytes(), check=True)
    return path


@pytest.mark.parametrize("fault", ["target", "detour", "reverse", "jump", "dropout"])
def test_crossing_checks_the_entire_visible_track(tmp_path, fault):
    path = encode(tmp_path / "pass.mp4", crossing=fault)
    checks = verify_output(path, "A red ball passes behind a blue ball.", 2)["checks"]
    assert checks["changes_sides"]["status"] == checks["occlusion"]["status"] == "pass"
    assert checks["crossing_continuity"]["status"] == "fail"


@pytest.mark.parametrize("fault", ["continuous", "target", "detour", "reverse", "jump"])
def test_vertical_pass_tracks_visible_mover_and_rear_target(tmp_path, fault):
    path = encode(tmp_path / "front.mp4", crossing=fault, front_pass=True)
    report = verify_output(path, "A red ball passes in front of a blue ball from top to bottom.", 2)
    assert report["checks"]["occlusion"]["status"] == "pass"
    expected = "pass" if fault == "continuous" else "fail"
    assert report["checks"]["crossing_continuity"]["status"] == report["status"] == expected


@pytest.mark.parametrize("crossing,expected", [("continuous", "pass"), ("cut", "fail")])
def test_occlusion_requires_partial_cover_and_reappearance(tmp_path, crossing, expected):
    path = encode(tmp_path / "pass.mp4", crossing=crossing)
    report = verify_output(path, "A red ball passes behind a blue ball.", 2)
    assert report["checks"]["changes_sides"]["status"] == "pass"
    assert report["checks"]["occlusion"]["status"] == expected, report
    assert json.loads(header_value(report)) == report


@pytest.fixture(scope="module")
def delivery(tmp_path_factory):
    return encode(tmp_path_factory.mktemp("delivery") / "reference.mp4")


@pytest.mark.parametrize("kind", ["audio", "video"])
@pytest.mark.parametrize("default", [0, 1])
def test_alternate_streams_cannot_certify_playback(tmp_path, kind, default):
    from src.knowledge.extractor_per_instance import read_audio_segments_only, read_video_once
    from src.media_streams import MultipleStreamsError

    path = tmp_path / "alternate.mp4"
    # Track zero satisfies the brief. A player choosing track one will
    # show a red frame or play a tone instead.
    video = "color=blue:s=256x144:r=24:d=2"
    other = video.replace("blue", "red") if kind == "video" else "sine=frequency=440:duration=2"
    stream = kind[0]
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i", video,
                    "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=2", "-f", "lavfi", "-i", other,
                    "-map", "0", "-map", "1", "-map", "2", "-disposition:"+stream+":0", "0" if default else "default",
                    "-disposition:"+stream+":1", "default" if default else "0", "-c:v", "libx264", "-c:a", "aac",
                    str(path)], check=True)
    report = verify_output(path, "A solid blue frame. No sound.", 2)
    assert report["status"] == "unsupported"
    assert report["checks"][kind+"_streams"] == {"status": "unsupported", "observed": 2, "expected": 1}
    assert "silence" not in report["checks"]
    if kind == "video":
        assert "solid_rgb" not in report["checks"]
        with pytest.raises(MultipleStreamsError):
            read_video_once(path, max_frames=12)
    else:
        assert read_video_once(path, max_frames=12)[-1] == []
        assert read_audio_segments_only(path, fps=24, num_frames=48) == []


@pytest.mark.parametrize("options,field", [
    (["-c:v", "copy", "-aspect", "32:9"], "sample_aspect_ratio"),
    (["-c:v", "libx264", "-vf", "setsar=1/2"], "sample_aspect_ratio"),
    (["-c:v", "libx264", "-flags", "+ilme+ildct", "-x264-params", "tff=1"], "field_order"),
    (["-c:v", "libx264", "-vf", "setsar=1"], None),
])
def test_playback_geometry_before_motion_and_discovery(tmp_path, delivery, options, field):
    from src.analysis.video_timing import VideoGeometryError
    from src.knowledge.extractor_per_instance import read_video_once

    path = tmp_path / "geometry.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(delivery), *options,
                    "-c:a", "copy", str(path)], check=True)
    report = verify_output(path, BRIEF, 2)
    if field is None:
        assert report["status"] == "pass", report
        assert len(read_video_once(path, max_frames=7, sample_every=3)[0]) == 7
        return
    assert report["status"] == "unsupported"
    assert field in report["checks"]["video_geometry"]["observed"]
    assert "direction" not in report["checks"] and "impact_sync" not in report["checks"]
    for limit in (None, 7):
        with pytest.raises(VideoGeometryError, match=field):
            read_video_once(path, max_frames=limit, sample_every=3)


@pytest.mark.parametrize("transform", ["translation", "shear", "turn", "mirror"])
def test_display_matrix_geometry(tmp_path, delivery, transform):
    import struct

    from src.analysis.video_timing import VideoGeometryError
    from src.knowledge.extractor_per_instance import read_video_once

    # Change only the first video track's fixed-point display matrix.
    data = bytearray(delivery.read_bytes())
    unit = 1 << 16
    matrix = [unit, 0, 0, 0, unit, 0, 0, 0, 1 << 30]
    offset = data.index(struct.pack(">9i", *matrix), data.index(b"tkhd"))
    if transform == "translation":
        matrix[6] = 20*unit
    elif transform == "shear":
        matrix[1] = unit//2
    elif transform == "turn":
        matrix[:5] = [0, -unit, 0, unit, 0]
    else:
        matrix[0] = -unit
    struct.pack_into(">9i", data, offset, *matrix)
    path = tmp_path / "matrix.mp4"
    path.write_bytes(data)
    report = verify_output(path, BRIEF, 2)
    if transform in ("translation", "shear"):
        assert report["status"] == report["checks"]["video_geometry"]["status"] == "unsupported"
        with pytest.raises(VideoGeometryError):
            read_video_once(path, max_frames=7)
    else:
        # FFmpeg applies these transforms, changing the visible trajectory.
        assert report["checks"]["direction"]["status"] == "fail"
        frames, _, width, height, _ = read_video_once(path, max_frames=7)
        assert len(frames) == 7
        assert (width, height) == ((144, 256) if transform == "turn" else (256, 144))


@pytest.mark.parametrize("shift", [-1.4, .4, 0])
@pytest.mark.parametrize("rate", ["24", "30000/1001"])
def test_video_timing_checks_presentation_order(tmp_path, rate, shift):
    # Vary only presentation times, returning to the original clock after frame 16.
    path = tmp_path / "clock.mp4"
    filt = rf"settb=1/120000,setpts=PTS+({shift})*sin(PI*min(N\,16)/16)/(FR*TB)"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
                    "-i", f"color=blue:s=256x144:r={rate}:d=2", "-f", "lavfi",
                    "-i", "anullsrc=r=44100:cl=mono:d=2", "-vf", filt, "-enc_time_base:v", "1:120000",
                    "-fps_mode", "passthrough", "-c:v", "libx264", "-bf", "0", "-c:a", "aac", str(path)],
                   check=True)
    result = verify_output(path, "A solid blue frame. No sound.", 2)
    assert result["checks"]["video_frames"]["status"] == "pass"
    timing = result["checks"]["video_timing"]
    assert result["status"] == timing["status"] == ("fail" if shift else "pass")
    if shift:
        assert timing["observed"]["frame"] == 8
        assert timing["observed"]["errorFrames"] == pytest.approx(abs(shift), abs=.001)
        assert "silence" not in result["checks"]


def test_missing_video_clock_cannot_pass(delivery, monkeypatch):
    def unavailable(*args, **kwargs):
        raise FileNotFoundError("ffprobe")

    monkeypatch.setattr(subprocess, "run", unavailable)
    result = verify_output(delivery, BRIEF, 2)
    assert result["status"] == result["checks"]["video_timing"]["status"] == "unsupported"


def test_measurements_come_from_media_and_prompt_not_planned_events(delivery):
    fake = [{"domain": "motion", "count": 7}, {"domain": "color", "name": "red", "rgb": [0, 0, 255]}]
    report = verify_output(delivery, BRIEF, 2, bindings=fake)
    assert report["status"] == "pass", report
    assert report["contactFrames"] == [12, 36]
    assert report["onsetSeconds"] == pytest.approx([.5, 1.5], abs=.01)
    assert json.loads(header_value(report)) == report


@pytest.mark.parametrize("pan,channels,silent", [
    ("stereo|c0=0*c0|c1=0*c0", 2, True),
    ("stereo|c0=c0|c1=-1*c0", 2, False),
    ("stereo|c0=0*c0|c1=c0", 2, False),
    ("5.1|LFE=c0", 6, False),
])
def test_silence_checks_every_channel(tmp_path, pan, channels, silent):
    path = tmp_path / "audio.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i",
                    "color=red:size=256x144:rate=24", "-f", "lavfi", "-i", "sine=frequency=120:sample_rate=44100",
                    "-t", "1", "-af", "pan=" + pan, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(path)], check=True)
    report = verify_output(path, "A solid red frame. Silent.", 1)
    assert report["audioChannels"] == channels
    assert report["checks"]["audio_duration"]["status"] == "pass"
    assert report["checks"]["silence"]["status"] == report["status"] == ("pass" if silent else "fail")
    assert (report["checks"]["silence"]["observed"] <= 1) == silent


def test_opposite_polarity_impacts_still_have_energy(delivery, tmp_path):
    path = tmp_path / "impacts.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(delivery), "-c:v", "copy",
                    "-af", "pan=stereo|c0=c0|c1=-1*c0", "-c:a", "alac", str(path)], check=True)
    report = verify_output(path, BRIEF, 2)
    assert report["status"] == "pass", report
    assert report["onsetSeconds"] == pytest.approx([.5, 1.5], abs=.01)
    assert verify_output(path, "A red ball. No audio.", 2)["checks"]["silence"]["status"] == "fail"


@pytest.mark.parametrize("codec", ["aac", "alac"])
@pytest.mark.parametrize("mode", ["split", "quiet", "extra", "late", "below", "spread"])
def test_impact_detection_across_unequal_channels(delivery, tmp_path, codec, mode):
    rate = 44100
    channels = 6 if mode in ("quiet", "spread") else 2
    pcm = np.zeros((2*rate, channels), dtype="<i2")
    tone = np.sin(2*np.pi*500*np.arange(1323)/rate)

    def hit(t, channel, amplitude):
        start = round(t*rate)
        pcm[start:start+len(tone), channel] = np.rint(amplitude*tone)

    hit(.5, 0, {"quiet": 300, "spread": 3000}.get(mode, 12000))
    if mode == "spread":
        for channel in (0, 1, 2, 4, 5):
            hit(1.5, channel, 2000)
    elif mode == "extra":
        hit(1.5, 0, 5000)
        hit(1., 1, 240)
    else:
        hit(1.65 if mode == "late" else 1.5, 1, 80 if mode == "below" else 240)
    path = tmp_path / "split.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(delivery),
                    "-f", "s16le", "-ar", str(rate), "-channel_layout", "5.1" if channels == 6 else "stereo",
                    "-i", "-", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", codec,
                    "-b:a", "384k", str(path)], input=pcm.tobytes(), check=True)
    report = verify_output(path, BRIEF, 2)
    assert report["audioChannels"] == channels
    checks = report["checks"]
    if mode in ("split", "quiet"):
        assert report["status"] == "pass", report
        assert report["onsetSeconds"] == pytest.approx([.5, 1.5], abs=.01)
        expected = .64 if mode == "quiet" else .0004
        assert checks["decreasing_energy"]["observed"][1] == pytest.approx(expected, rel=.2)
    elif mode == "spread":
        assert checks["impact_sync"]["status"] == "pass"
        assert checks["decreasing_energy"]["status"] == "fail"
    elif mode == "late":
        assert checks["audible_impacts"]["status"] == "pass"
        assert checks["impact_sync"]["status"] == "fail"
    else:
        assert checks["audible_impacts"]["status"] == "fail"
        assert len(report["onsetSeconds"]) == (3 if mode == "extra" else 1)


def test_final_partial_block_cannot_hide_an_extra_impact(delivery, tmp_path):
    rate = 44100
    pcm = np.zeros((2*rate + 220, 2), dtype="<i2")
    pcm[rate//2:rate//2+441, 0] = 5000
    pcm[3*rate//2:3*rate//2+441, 0] = 2000
    pcm[2*rate:, 1] = 400
    path = tmp_path / "tail.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(delivery),
                    "-f", "s16le", "-ar", str(rate), "-ac", "2", "-i", "-", "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-c:a", "alac", str(path)], input=pcm.tobytes(), check=True)
    report = verify_output(path, BRIEF, 2)
    assert report["checks"]["audio_duration"]["status"] == "pass"
    assert report["onsetSeconds"] == [.5, 1.5, 2.]
    assert report["checks"]["audible_impacts"]["status"] == "fail"


def test_unknown_channel_count_cannot_certify_silence(delivery, monkeypatch):
    from src.analysis import verification
    from src.audio.timing import AudioClock

    def unavailable(path, seconds):
        raise FileNotFoundError("ffprobe")

    for probe, key in [(unavailable, "audio_timing"), (lambda *_: AudioClock(9, 44100, 0, 0), "audio_channels")]:
        monkeypatch.setattr(verification, "inspect_audio", probe)
        report = verify_output(delivery, "A red ball. Silent.", 2)
        assert report["status"] == report["checks"][key]["status"] == "unsupported"


@pytest.mark.parametrize("codec", ["aac", "alac"])
@pytest.mark.parametrize("offset", [r"0.007*gte(T\,1)", "0.03*sin(PI*T/2)", "0"])
def test_audio_clock_before_impact_scoring(delivery, tmp_path, codec, offset):
    from src.knowledge.extractor_per_instance import read_audio_segments_only

    path = tmp_path / "audio-clock.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(delivery),
                    "-af", f"asetpts=PTS+({offset})/TB", "-c:v", "copy", "-c:a", codec, str(path)],
                   check=True)
    report = verify_output(path, BRIEF, 2)
    timing = report["checks"]["audio_timing"]
    segments = read_audio_segments_only(path, fps=24, num_frames=48)
    if offset == "0":
        assert timing["status"] == report["status"] == "pass", report
        assert len(segments) == 48
    else:
        assert timing["status"] == report["status"] == "fail"
        assert timing["observed"]["errorSamples"] > 100
        assert "impact_sync" not in report["checks"]
        assert segments == []


@pytest.mark.parametrize("prompt,key", [
    (BRIEF.replace("red", "blue"), "ball_hue_shape"),
    (BRIEF.replace("right", "left"), "direction"),
    (BRIEF.replace("twice", "three times"), "bounces"),
    ("A red ball. No audio.", "silence"),
    ("A solid red frame. No motion.", "stillness"),
])
def test_reject_wrong_brief(delivery, prompt, key):
    result = verify_output(delivery, prompt, 2)
    assert result["status"] == result["checks"][key]["status"] == "fail"


@pytest.mark.parametrize("changes,key", [
    ({"delay": 3600}, "impact_sync"), ({"reverse": True}, "decreasing_energy"),
    ({"drift": True}, "fixed_background"), ({"missing": True}, "ball_hue_shape"),
    ({"mute": True}, "audible_impacts"),
])
def test_reject_wrong_delivery(tmp_path, changes, key):
    report = verify_output(encode(tmp_path / "altered.mp4", **changes), BRIEF, 2)
    assert report["status"] == report["checks"][key]["status"] == "fail", report


def test_solid_and_silent_with_unsupported_camera(tmp_path):
    video = encode(tmp_path / "still.mp4", solid=True, mute=True)
    brief = "A solid red frame. No motion. Silent."
    report = verify_output(video, brief, 2)
    assert report["status"] == "pass", report
    assert verify_output(video, brief.replace("red", "blue"), 2)["status"] == "fail"
    assert verify_output(video, brief + " Fixed camera.", 2)["status"] == "unsupported"


@pytest.mark.parametrize("mode,solid,still", [
    ("clean", "pass", "pass"), ("static", "fail", "pass"), ("flash", "fail", "fail"),
    ("seven", "fail", "pass"), ("five", "pass", "pass"), ("flicker", "pass", "fail"),
])
def test_full_resolution_named_color_and_stillness(tmp_path, mode, solid, still):
    # The general tracking grid samples only even coordinates at this size.
    path = tmp_path / "field.mp4"
    frames = np.full((12, 360, 640, 3), 128, np.uint8)
    if mode == "static":
        frames[:, :, 1::2] = 192
    elif mode != "clean":
        stop = {"seven": 15, "five": 11}.get(mode)
        frames[6, :, 1:stop:2] = 134 if mode == "flicker" else 192
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "640x360", "-framerate", "12", "-i", "-", "-f", "lavfi", "-i",
                    "anullsrc=r=44100:cl=mono", "-t", "1", "-c:v", "libx264", "-crf", "0",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], input=frames.tobytes(), check=True)
    report = verify_output(path, "A solid Pebble Grey frame. No motion. Silent.", 1,
                           bindings=[dict(domain="color", name="Pebble Grey", rgb=[128]*3)])
    assert report["pixelStride"] == 2 and report["fullFrame"]["pixelStride"] == 1
    assert report["checks"]["solid_rgb"]["status"] == solid, report
    assert report["checks"]["stillness"]["status"] == still, report
    assert report["status"] == ("pass" if solid == still == "pass" else "fail")
    if mode in ("flash", "seven", "five"):
        assert report["fullFrame"]["lowestCoverageFrame"] == 6
    if still == "fail":
        assert report["fullFrame"]["largestChangeFrame"] == 6
    assert json.loads(header_value(report)) == report


def test_field_metrics_match_direct_scan_across_blocks():
    from src.analysis.verification import _field_metrics

    rng = np.random.default_rng(71)
    frame = rng.integers(0, 256, (513, 721, 3), dtype=np.uint8)
    previous = 255 - frame
    target = np.array([255., 0., 70.])
    frame[::3, ::5] = [247, 8, 62]
    fraction, delta = _field_metrics(frame, previous, target)
    assert fraction == np.all(abs(frame - target) <= 8, axis=2).mean()
    assert delta == abs(frame.astype(float) - previous).mean()


def test_unreadable_and_unsupported_clips_stay_in_denominator(delivery):
    suite = [{"video": delivery.name, "prompt": BRIEF, "duration": 2},
             {"video": delivery.name, "prompt": "A taxi in the forest.", "duration": 2},
             {"video": delivery.name, "prompt": "A taxi in the rain.", "duration": 2},
             {"video": delivery.name, "prompt": BRIEF, "duration": 1},
             {"video": "missing.mp4", "prompt": BRIEF, "duration": 2}]
    report = evaluate(suite, delivery.parent)
    assert report["counts"] == {"pass": 1, "unsupported": 1, "fail": 3}
    assert report["reports"][2]["checks"]["falling_rain"]["status"] == "fail"
    assert report["passRate"] == .2
    assert verify_output(delivery, BRIEF, 61)["status"] == "unsupported"


def test_acoustic_cell_requires_all_five_bins(delivery):
    bins = dict(amp=11, band=4, flat=0, attack=2, zcr=1)
    bindings = [{"domain": "sound", "text": "glass chime",
                 "recipe": {"space": "sound.L1", "bins": bins}}]
    result = verify_output(delivery, "Sound named glass chime.", 2, bindings=bindings)
    assert result["status"] == "fail"
    assert result["checks"]["sound_cell"]["status"] == "fail"
    assert all("sound_" + key in result["checks"] for key in bins)


def test_missing_audio_is_not_silence(delivery, tmp_path):
    muted = tmp_path / "no-track.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-i", str(delivery),
                    "-an", "-c:v", "copy", str(muted)], check=True)
    assert verify_output(muted, "Silent.", 2)["checks"]["audio_decode"]["status"] == "fail"


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs FFmpeg tools")
def test_renderer_returns_measured_report_for_same_plan(tmp_path, monkeypatch):
    monkeypatch.delenv("API_BASE", raising=False)
    monkeypatch.setenv("MOTION_API_SECRET", "test-only")
    monkeypatch.setattr(server, "_persist_discoveries", lambda *a: None)
    monkeypatch.setattr(server, "load_config", lambda _: {"output": {"dir": str(tmp_path)}})
    body = {"prompt": "A red ball bounces twice to the right. Fixed camera.",
            "duration_seconds": 2, "seed": 42, "width": 256, "height": 144, "fps": 24, "engine": "procedural"}
    with server.ThreadingHTTPServer(("127.0.0.1", 0), server.ProceduralRenderHandler) as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{http.server_port}/render"
            res = requests.post(url, json=body, headers={"Authorization": "Bearer test-only"}, timeout=60)
            assert res.status_code == 200
            report = json.loads(res.headers["X-Motion-Verification"])
            assert report["planId"] == res.headers["X-Motion-Plan"]
            assert report["status"] == "pass", report
            assert report["contactFrames"] == [16, 39]
        finally:
            http.shutdown()
            thread.join()


@pytest.mark.parametrize("weather,width,height", [("rain", 2, 12), ("snow", 5, 4)])
@pytest.mark.parametrize("step", [1, 3, 5])
def test_weather_camera_excludes_only_detected_marks(weather, width, height, step):
    from src.analysis.verification import _background
    from src.analysis.weather import particles

    y, x = np.indices((389, 643))
    clean = np.repeat((40+x//6)[..., None], 3, axis=2).astype(np.int16)
    wet = clean.copy()
    wet[131:131+height, 274:274+width] = 220
    before, after = clean[::step, ::step], wet[::step, ::step]
    excluded = np.zeros(before.shape[:2], dtype=bool)
    assert len(particles(wet, weather, step=step, excluded=excluded)) == 1
    assert np.array_equal(excluded, np.any(before != after, axis=2))
    assert _background(after, before, [], {}, 1, excluded) == 0
    assert _background(np.roll(after, 30, axis=1), before, [], {}, 1, excluded) > 5


def test_impact_cue_does_not_turn_rain_audio_into_weather():
    from src.analysis.verification import _requirements

    for phrase in ("Rain sounds.", "No snow.", "Without rain.", "Sound of rain."):
        wants, _ = _requirements("A red ball bounces twice with impact sounds. " + phrase, [])
        assert "weather" not in wants


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs mux tools")
@pytest.mark.parametrize("domain,label,weather,other", [
    ("interpretation", "Winter Veil", "snow", "rain"),
    ("semantic", "Cloud Burst", "rain", "snow"),
])
def test_setting_alias_requires_decoded_falling_motion(tmp_path, domain, label, weather, other):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural"},
           "output": {"dir": str(tmp_path), "width": 320, "height": 192, "fps": 24},
           "registry_mappings": [dict(domain=domain, target="setting", key=label.lower(),
                                      name=label, value=weather)]}
    gen = ProceduralVideoGenerator(config=cfg)
    prompt = label + "."
    plan = gen.prepare(prompt, 1, seed=42)
    assert plan.spec.setting == weather
    path = generate_full_video(prompt, 1, generator=gen, config=cfg, output_path=tmp_path / "weather.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    key = "falling_" + weather
    assert gen.last_verification["checks"][key]["status"] == "pass"
    assert verify_output(path, other, 1)["checks"]["falling_" + other]["status"] == "fail"
    rival = "semantic" if domain == "interpretation" else "interpretation"
    alias = dict(domain=rival, target="setting", text=label, value=other)
    for bindings in ([alias, *plan.bindings], [*plan.bindings, alias]):
        result = verify_output(path, prompt, 1, bindings=bindings)
        assert result["status"] == "unsupported", result
        assert "ambiguous_setting" in result["checks"] and key not in result["checks"]
    assert verify_output(path, prompt, 1, bindings=[dict(alias, value=weather), *plan.bindings])["status"] == "pass"
    assert verify_output(path, "Rain and snow.", 1)["status"] == "unsupported"
    partial = tmp_path / "partial.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(path), "-vf",
                    "tpad=stop_mode=clone:stop=24", "-c:a", "copy", str(partial)], check=True)
    assert verify_output(partial, weather, 2)["checks"][key]["observed"] == 0
    for effect in ["reverse", "loop=loop=23:size=1:start=0"]:
        modified = tmp_path / (effect[:4] + ".mp4")
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(path), "-vf",
                        effect, "-frames:v", "24", "-c:a", "copy", str(modified)], check=True)
        assert verify_output(modified, weather, 1)["checks"][key]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs mux tools")
@pytest.mark.parametrize("shape,travel,fps", [("ball", "up", 12), ("cube", "down", 24), ("ball", "right", 60)])
def test_rain_survives_small_frame_encoding(tmp_path, shape, travel, fps):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural"},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": fps},
           "registry_mappings": [dict(domain="color", key="ember", name="Private Ember", r=240, g=48, b=18),
                                 dict(domain="semantic", target="setting", key="vale", name="Private Vale", value="rain")]}
    prompt = f"A Private Ember {shape} moves {travel} in the Private Vale."
    gen = ProceduralVideoGenerator(config=cfg)
    plan = gen.prepare(prompt, 2, seed=8)
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, seed=8, output_path=tmp_path / "rain.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["falling_rain"]["status"] == "pass"
    assert json.loads(json.dumps(report["weatherRequest"])) == {
        "setting": "rain", "rgb": [240, 48, 18], "box": shape == "cube", "direction": travel}
    wrong = verify_output(path, prompt.replace("Private Vale", "snow"), 2, bindings=plan.bindings)
    assert wrong["checks"]["falling_snow"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs mux tools")
@pytest.mark.parametrize("color,weather", [("red", "rain"), ("red", "snow"), ("blue", "snow")])
def test_subject_color_does_not_tint_weather(tmp_path, color, weather):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural"},
           "output": {"dir": str(tmp_path), "width": 512, "height": 288, "fps": 24}}
    prompt = f"A {color} ball in the {weather}."
    gen = ProceduralVideoGenerator(config=cfg)
    plan = gen.prepare(prompt, 1, seed=42)
    assert plan.spec.palette_name == ("ocean" if weather == "rain" else "mono")
    generate_full_video(prompt, 1, generator=gen, config=cfg, output_path=tmp_path / "weather-ball.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report["checks"]
    assert report["checks"]["ball_hue_shape"]["observed"] == 24
    assert report["checks"]["falling_" + weather]["status"] == "pass"


def test_isolate_disk_from_same_hue_scenery_without_accepting_a_solid_or_stripe():
    from src.analysis.verification import _single_subject

    image = np.full((144, 256, 3), [60, 60, 100], dtype=np.int16)
    hue = np.array([0., 0., 1.])
    assert _single_subject(image, hue) is None
    image[:, 130:138] = (0, 0, 230)
    assert _single_subject(image, hue) is None
    image[:, 130:138] = (60, 60, 100)
    y, x = np.indices(image.shape[:2])
    image[(y-57)**2 + (x-183)**2 < 18**2] = (0, 0, 230)
    center = _single_subject(image, hue)
    assert center[:2] == pytest.approx((183/256, 57/144), abs=.01)


@pytest.mark.parametrize("contrast,box", [(55, False), (-50, True)])
def test_decoded_same_chroma_on_gradient(tmp_path, contrast, box):
    path = encode(tmp_path / "contrast.mp4", contrast=contrast, box=box)
    shape, wrong = ("cube", "ball") if box else ("ball", "cube")
    prompt = f"A Harbor Blue {shape} moves right."
    bindings = [{"domain": "color", "name": "Harbor Blue", "rgb": [10, 10, 110]}]
    report = verify_output(path, prompt, 2, bindings=bindings)
    assert report["status"] == "pass", report
    assert report["checks"]["box_hue_shape" if box else "ball_hue_shape"]["observed"] == 48
    for bad in [prompt.replace(shape, wrong), prompt.replace("right", "left"), prompt.replace("Harbor Blue", "red")]:
        assert verify_output(path, bad, 2, bindings=bindings)["status"] == "fail"


@pytest.mark.parametrize("contrast,missing", [(0, False), (10, False), (55, True)])
def test_same_chroma_requires_continuous_contrast(tmp_path, contrast, missing):
    path = encode(tmp_path / "control.mp4", contrast=contrast, missing=missing)
    report = verify_output(path, "A blue ball moves right.", 2)
    assert report["checks"]["ball_hue_shape"]["status"] == "fail"
    assert report["checks"]["ball_hue_shape"]["observed"] == (47 if missing else 0)


def test_matching_background_in_two_tracks(tmp_path):
    path = encode(tmp_path / "pair.mp4", contrast=-50, box=True, partner=True)
    prompt = "A blue cube moves right while a red ball moves left."
    report = verify_output(path, prompt, 2)
    assert report["status"] == "pass", report
    assert report["checks"]["two_subjects"]["observed"] == 48
    assert verify_output(path, prompt.replace("cube", "ball"), 2)["status"] == "fail"


def test_tilted_disk_support_rejects_boxes_and_rings():
    from src.analysis.verification import _ellipse_support

    y, x = np.indices((100, 100)) - 50
    for angle in (0., .35, .76):
        u = (x*np.cos(angle) + y*np.sin(angle))/20
        v = (y*np.cos(angle) - x*np.sin(angle))/15
        disk = u*u + v*v < 1
        assert _ellipse_support(*np.nonzero(disk))
        assert not _ellipse_support(*np.nonzero(disk & (u*u + v*v > .25)))
        assert not _ellipse_support(*np.nonzero(np.maximum(abs(u), abs(v)) < 1))
    assert not _ellipse_support(np.zeros(125), np.arange(125))


def test_component_merges_split_runs_and_bounds_fragmentation():
    from src.analysis.verification import _dominant_component

    mask = np.zeros((32, 32), dtype=bool)
    mask[1:9, 2:5] = mask[1:9, 10:14] = True
    mask[8, 2:14] = True
    expected = np.nonzero(mask)
    mask[20:22, 5:8] = True
    x, y = _dominant_component(*np.nonzero(mask)[::-1])
    np.testing.assert_array_equal((y, x), expected)
    noise = np.indices((100, 100)).sum(axis=0) % 2
    assert _dominant_component(*np.nonzero(noise)[::-1]) is None


@pytest.mark.parametrize("box", [False, True])
@pytest.mark.parametrize("texture", ["flecks", "bands", "curves", "broad", "cross", "grid"])
def test_exact_hue_texture_preserves_motion_and_shape(tmp_path, box, texture):
    path = encode(tmp_path / "texture.mp4", texture=texture, box=box)
    shape, wrong = ("cube", "ball") if box else ("ball", "cube")
    prompt = f"A Harbor Blue {shape} moves right. Fixed camera."
    bindings = [{"domain": "color", "name": "Harbor Blue", "rgb": [12, 12, 225]}]
    result = verify_output(path, prompt, 2, bindings=bindings)
    assert result["status"] == "pass", result
    for bad in (prompt.replace(shape, wrong), prompt.replace("right", "left")):
        assert verify_output(path, bad, 2, bindings=bindings)["status"] == "fail"


@pytest.mark.parametrize("options,visible", [({"missing": True}, 47), ({"partner": True}, 0)])
@pytest.mark.parametrize("texture", ["flecks", "bands", "curves", "broad", "cross", "grid"])
def test_texture_cannot_replace_missing_or_ambiguous_subject(tmp_path, options, visible, texture):
    path = encode(tmp_path / "control.mp4", texture=texture, **options)
    checks = verify_output(path, "A blue ball moves right.", 2)["checks"]
    assert checks["ball_hue_shape"]["status"] == "fail"
    assert checks["ball_hue_shape"]["observed"] == visible


@pytest.mark.parametrize("vertical", [False, True])
def test_broad_band_needs_two_aligned_ends_and_a_bridge(vertical):
    from src.analysis.verification import _single_subject

    y, x = np.indices((144, 256))
    stripe = abs(y-72) <= 7
    disk = (x-128)**2 + (y-72)**2 < 15**2
    aligned = stripe | disk
    shifted = stripe | (disk & (y < 72)) | (np.roll(disk, 12, axis=1) & (y > 72))
    gap = aligned & ~((abs(x-128) < 13) & (abs(y-72) < 3))
    hue = np.array([0., 0., 1.])
    for pattern in (aligned, stripe, stripe | (disk & (y < 72)), shifted, gap):
        frame = np.zeros((144, 256, 3), dtype=np.int16)
        frame[pattern] = (12, 12, 225)
        if vertical:
            frame = frame.transpose(1, 0, 2)
        point = _single_subject(frame, hue)
        if pattern is aligned:
            assert point[:2] == pytest.approx((.5, .5), abs=.01)
        else:
            assert point is None
        assert _single_subject(frame, hue, box=True) is None


@pytest.mark.parametrize("texture,direction,shift,width,full_height", [
    ("panel", "right", 0, 8, False), ("panel", "right", 48, 10, True),
    ("vertical_panel", "down", 96, 10, False), ("vertical_panel", "down", 48, 6, True),
])
@pytest.mark.parametrize("box", [False, True])
@pytest.mark.parametrize("broken", [False, True, "long"])
def test_subject_crosses_grid_panel(tmp_path, texture, direction, shift, width, full_height, box, broken):
    path = encode(tmp_path / "panel.mp4", texture=texture, grid_width=width, grid_shift=shift,
                  box=box, full_height=full_height, broken=broken)
    shape, other = ("cube", "ball") if box else ("ball", "cube")
    prompt = f"A blue {shape} moves {direction}. Fixed camera."
    result = verify_output(path, prompt, 2)
    assert result["status"] == "pass", result
    wrong = verify_output(path, prompt.replace(shape, other), 2)
    assert wrong["checks"]["ball_hue_shape" if box else "box_hue_shape"]["observed"] == 0


@pytest.mark.parametrize("edit,count", [({"missing_at": 17}, 47), ({"swap_at": 17}, 47), ({"partner": True}, 0)])
@pytest.mark.parametrize("box", [False, True])
@pytest.mark.parametrize("broken", [False, True, "long"])
def test_panel_cannot_substitute_for_subject(tmp_path, edit, count, box, broken):
    path = encode(tmp_path / "panel.mp4", texture="panel", grid_width=10, grid_shift=48, box=box,
                  full_height=True, broken=broken, **edit)
    shape = "cube" if box else "ball"
    result = verify_output(path, f"A blue {shape} moves right. Fixed camera.", 2)
    assert result["status"] == "fail"
    assert result["checks"]["box_hue_shape" if box else "ball_hue_shape"]["observed"] == count


@pytest.mark.parametrize("texture,direction,span,width,height", [
    ("panel", "right", 96, 6, 112), ("vertical_panel", "down", 112, 10, 112),
    ("panel", "right", 96, 6, 64), ("vertical_panel", "down", 112, 10, 68),
])
@pytest.mark.parametrize("box", [False, True])
def test_compact_panel_preserves_shape(tmp_path, texture, direction, span, width, height, box):
    path = encode(tmp_path / "small.mp4", texture=texture, grid_width=width, grid_shift=72,
                  box=box, panel_width=span, panel_height=height)
    shape, other = ("cube", "ball") if box else ("ball", "cube")
    prompt = f"A blue {shape} moves {direction}. Fixed camera."
    assert verify_output(path, prompt, 2)["status"] == "pass"
    wrong = verify_output(path, prompt.replace(shape, other), 2)
    assert wrong["checks"]["ball_hue_shape" if box else "box_hue_shape"]["observed"] == 0


@pytest.mark.parametrize("edit,count", [({"missing_at": 17}, 47), ({"swap_at": 17}, 47), ({"partner": True}, 0)])
@pytest.mark.parametrize("height", [112, 64])
def test_compact_panel_cannot_replace_a_subject(tmp_path, edit, count, height):
    path = encode(tmp_path / "small.mp4", texture="panel", grid_width=10, grid_shift=72,
                  panel_width=96, panel_height=height, **edit)
    report = verify_output(path, "A blue ball moves right. Fixed camera.", 2)
    assert report["status"] == "fail"
    assert report["checks"]["ball_hue_shape"]["observed"] == count


@pytest.mark.parametrize("texture,direction", [("panel", "right"), ("vertical_panel", "down")])
@pytest.mark.parametrize("box", [False, True])
def test_panel_obscuring_opposite_edges(tmp_path, texture, direction, box):
    path = encode(tmp_path / "edges.mp4", texture=texture, grid_width=6, grid_shift=72, box=box,
                  panel_width=112, panel_height=68, wide_rows=True)
    shape, other = ("cube", "ball") if box else ("ball", "cube")
    prompt = f"A blue {shape} moves {direction}. Fixed camera."
    assert verify_output(path, prompt, 2)["status"] == "pass"
    wrong = verify_output(path, prompt.replace(shape, other), 2)
    assert wrong["checks"]["ball_hue_shape" if box else "box_hue_shape"]["observed"] == 0


@pytest.mark.parametrize("box", [False, True])
def test_closed_grid_cell_cannot_identify_a_shape(box):
    from src.analysis.verification import _visible_shape

    y, x = np.indices((100, 100))
    visible = ~(((x >= 24) & (x < 32)) | ((x >= 68) & (x < 76))
                | ((y >= 24) & (y < 32)) | ((y >= 68) & (y < 76)))
    field = ~visible | ((x >= 32) & (x < 68) & (y >= 32) & (y < 68))
    assert _visible_shape(visible, *np.nonzero(field)[::-1], box, allow_hidden_side=True, panel=True) is None


def test_small_panel_requires_exposed_stripe_ends_and_consistent_widths():
    from src.analysis.verification import _panel_visibility

    frame = np.zeros((192, 256, 3), dtype=np.uint8)
    y, x = np.indices(frame.shape[:2])
    stripes = (x % 48 < 8) | (y % 40 < 8)
    for width, height in [(96, 80), (80, 128)]:
        mask = (x < width) & (y < height) & stripes
        assert _panel_visibility(frame, *np.nonzero(mask)[::-1]) is None

    crop = (x < 96) & (y < 80)
    regular = crop & (((x+24) % 48 < 8) | ((y+24) % 40 < 8))
    assert _panel_visibility(frame, *np.nonzero(regular)[::-1]) is not None
    uneven = regular | (crop & (x >= 32) & (x < 38))
    assert _panel_visibility(frame, *np.nonzero(uneven)[::-1]) is None


def test_long_panel_breaks_need_repetition_across_bands():
    from src.analysis.verification import _panel_axis

    y, x = np.indices((144, 256))
    bands = (y % 48 < 8) & (x >= 48) & (x < 208)
    one_gap = bands & (abs(x-128) > 7)
    assert _panel_axis(one_gap, repeated=True) is None
    repeated = bands & ((x-48+30) % 80 >= 16)
    assert _panel_axis(repeated, broken=True) is None
    rows, start, end = _panel_axis(repeated, repeated=True)
    assert (rows.sum(), start, end) == (24, 48, 208)
    assert _panel_axis(np.where(y < 48, repeated, one_gap), repeated=True) is None
    assert _panel_axis(bands & ((x-48+30) % 80 >= 20), repeated=True) is None


def test_broken_panel_requires_short_gaps_and_consistent_coverage():
    from src.analysis.verification import _panel_axis

    y, x = np.indices((144, 256))
    bands = (y % 48 < 8) & (x >= 48) & (x < 208)
    dashed = bands & ((x-48+16) % 40 >= 8)
    rows, start, end = _panel_axis(dashed, broken=True)
    assert (start, end) == (48, 208)
    assert rows.sum() == 24
    assert _panel_axis(dashed) is None
    # A long central break cannot be bridged even if almost all pixels match.
    assert _panel_axis(bands & (abs(x-128) > 5), broken=True) is None
    # Many short gaps can leave too little support for a stripe.
    assert _panel_axis(bands & (x % 24 >= 8), broken=True) is None
    sparse = dashed.copy()
    sparse[1, 48:208:4] = False
    assert _panel_axis(sparse, broken=True) is None


@pytest.mark.parametrize("box", [False, True])
def test_vertical_grid_preserves_shape_across_stripes(tmp_path, box):
    path = encode(tmp_path / "grid.mp4", texture="vertical_grid", box=box)
    shape, wrong = ("cube", "ball") if box else ("ball", "cube")
    prompt = f"A blue {shape} moves down. Fixed camera."
    result = verify_output(path, prompt, 2)
    assert result["status"] == "pass", result
    assert verify_output(path, prompt.replace(shape, wrong), 2)["status"] == "fail"


@pytest.mark.parametrize("box", [False, True])
@pytest.mark.parametrize("texture,direction,depth,width,shift,lateral", [
    ("perspective", "right", .25, 8, 0, 0),
    ("perspective", "right", -.5, 10, 8, 0),
    ("vertical_perspective", "down", .5, 6, -8, 0),
    ("vertical_perspective", "down", -.25, 8, 0, 0),
    *[(texture, direction, depth, width, 0, lateral)
      for texture, direction in [("perspective", "right"), ("vertical_perspective", "down")]
      for depth, width, lateral in [(-.3, 8, .16), (.18, 10, -.25), (.3, 6, .25)]],
])
def test_perspective_grid_preserves_shape(tmp_path, box, texture, direction, depth, width, shift, lateral):
    path = encode(tmp_path / "perspective.mp4", texture=texture, box=box, perspective=depth,
                  grid_width=width, grid_shift=shift, lateral=lateral)
    shape, other = ("cube", "ball") if box else ("ball", "cube")
    prompt = f"A blue {shape} moves {direction}. Fixed camera."
    assert verify_output(path, prompt, 2)["status"] == "pass"
    wrong = verify_output(path, prompt.replace(shape, other), 2)
    assert wrong["status"] == "fail"
    assert wrong["checks"]["ball_hue_shape" if box else "box_hue_shape"]["observed"] == 0


@pytest.mark.parametrize("edit,count", [({"missing_at": 27}, 47), ({"swap_at": 27}, 47), ({"partner": True}, 0)])
def test_perspective_grid_requires_visible_box(tmp_path, edit, count):
    # At frame 27 converging lines cover both upright edges of the square.
    path = encode(tmp_path / "hidden.mp4", texture="perspective", perspective=.25, box=True, grid_width=8, **edit)
    result = verify_output(path, "A blue cube moves right. Fixed camera.", 2)
    assert result["status"] == "fail"
    assert result["checks"]["box_hue_shape"]["observed"] == count



@pytest.mark.parametrize("edit,count", [({"missing_at": 27}, 47), ({"swap_at": 27}, 47), ({"partner": True}, 0)])
def test_two_point_perspective_grid_cannot_replace_a_ball(tmp_path, edit, count):
    path = encode(tmp_path / "altered.mp4", texture="perspective", perspective=-.3, lateral=-.25, grid_width=8, **edit)
    result = verify_output(path, "A blue ball moves right. Fixed camera.", 2)
    assert result["status"] == "fail"
    assert result["checks"]["ball_hue_shape"]["observed"] == count


@pytest.mark.parametrize("texture,depth,lateral,occluded", [
    ("perspective", -.24, -.25, 41),
    ("vertical_perspective", -.3, .25, 12),
    ("vertical_perspective", -.3, -.25, 41),
])
def test_perspective_box_with_hidden_side(tmp_path, texture, depth, lateral, occluded):
    direction = "down" if texture.startswith("vertical") else "right"
    prompt = f"A blue cube moves {direction}. Fixed camera."
    for name, edit in [("original", {}), ("missing", {"missing_at": occluded}), ("swap", {"swap_at": occluded})]:
        path = encode(tmp_path / f"{name}.mp4", texture=texture, perspective=depth, lateral=lateral,
                      box=True, grid_width=10, **edit)
        result = verify_output(path, prompt, 2)
        assert result["status"] == ("fail" if edit else "pass"), result
        assert result["checks"]["box_hue_shape"]["observed"] == (47 if edit else 48)


def test_opposing_edges_require_distinct_positions():
    from src.analysis.verification import _opposing_edges

    edge = np.repeat([19, 59], 30)
    assert _opposing_edges(edge, np.tile(np.arange(30), 2), 20, 40, 40)
    assert not _opposing_edges(edge, np.tile(np.arange(10), 6), 20, 40, 40)


def test_perspective_grid_rejects_unsupported_lines():
    from src.analysis.verification import _perspective_mask

    y, x = np.indices((144, 256))
    scale = 1 + .4*(y-72)/144
    u = (x-128)/scale
    mask = np.minimum(abs(abs(u)-26), abs(abs(u)-78)) < 4
    rows = np.arange(144) % 48 < 8
    mask[rows] = True
    assert _perspective_mask(mask, rows) is not None
    mask[50:94] = False
    assert _perspective_mask(mask, rows) is None


@pytest.mark.parametrize("box", [False, True])
@pytest.mark.parametrize("texture,direction,width,shift", [
    *[(texture, direction, width, shift)
      for texture, direction in [("diamond", "right"), ("vertical_diamond", "down")]
      for width, shift in [(12, 0), (14, 0), (12, 32)]],
    ("diamond", "right", 14, 20), ("vertical_diamond", "down", 14, 20),
    ("tilt", "right", 16, 0), ("reverse_tilt", "right", 16, 0),
    ("shallow", "right", 22, 84), ("reverse_shallow", "right", 22, 36),
    ("oblique", "right", 26, 72), ("reverse_oblique", "right", 26, 24),
])
def test_diagonal_grid_preserves_shape(tmp_path, box, texture, direction, width, shift):
    path = encode(tmp_path / "diamond.mp4", texture=texture, box=box, grid_width=width, grid_shift=shift)
    shape, wrong = ("cube", "ball") if box else ("ball", "cube")
    prompt = f"A blue {shape} moves {direction}. Fixed camera."
    result = verify_output(path, prompt, 2)
    assert result["status"] == "pass", result
    assert verify_output(path, prompt.replace(shape, wrong), 2)["status"] == "fail"


@pytest.mark.parametrize("missing,partner,expected", [(True, False, 47), (False, True, 0)])
@pytest.mark.parametrize("texture,width", [("diamond", 12), ("tilt", 16), ("reverse_tilt", 16),
                                           ("shallow", 22), ("oblique", 26)])
def test_diagonal_grid_cannot_supply_a_missing_or_ambiguous_ball(tmp_path, missing, partner, expected, texture, width):
    path = encode(tmp_path / "missing.mp4", texture=texture, grid_width=width, missing=missing, partner=partner)
    result = verify_output(path, "A blue ball moves right. Fixed camera.", 2)
    assert result["status"] == "fail"
    assert result["checks"]["ball_hue_shape"]["observed"] == expected


@pytest.mark.parametrize("box", [False, True])
@pytest.mark.parametrize("texture", ["tilt", "reverse_tilt"])
def test_tilted_grid_needs_distinguishable_edges(box, texture):
    from src.analysis.verification import _diagonal_grid

    y, x = np.indices((144, 256))
    v = y if texture == "tilt" else 143-y
    grid = ((x+2*v) % 112 < 16) | ((2*x-v) % 112 < 16)

    frame = np.zeros((144, 256, 3), dtype=np.uint8)
    # A grid or a single family of stripes cannot establish a subject.
    for mask in (grid, (x+2*v) % 112 < 16):
        assert _diagonal_grid(frame, *np.nonzero(mask)[::-1], box) is None


@pytest.mark.parametrize("box", [False, True])
@pytest.mark.parametrize("texture", ["tilt", "reverse_tilt"])
def test_shifted_grid_requires_consistent_measurements(tmp_path, box, texture):
    shape = "cube" if box else "ball"
    prompt = f"A blue {shape} moves right. Fixed camera."
    for name, edit in [("original", {}), ("absent", {"missing": True}), ("changed", {"swap_at": 20})]:
        path = encode(tmp_path / f"{name}.mp4", texture=texture, grid_width=16, grid_shift=32, box=box, **edit)
        result = verify_output(path, prompt, 2)
        if edit:
            assert result["status"] == "fail"
            assert 20 not in result.get("gridFrames", [])
        else:
            assert result["status"] == "pass", result
            assert 20 in result["gridFrames"]


@pytest.mark.parametrize("degrees,shift,box", [
    (.5, 19, False), (-.5, 19, True), (.5, 0, True), (-.5, 0, False),
    (1, 0, True), (-1, 19, True), (1.5, 19, False), (-1.5, 0, False),
    (.5, 19, True), (-.5, 0, True), (1, 19, True), (-1, 0, True),
    (1.5, 19, True), (-1.5, 0, True),
    (-.75, 8, True), (-.75, 8, False), (-1.25, 8, True), (-1.25, 8, False), (-1.75, 8, True),
])
def test_nearly_horizontal_grid(tmp_path, degrees, shift, box):
    path = encode(tmp_path / "shallow.mp4", texture="rotated", angle=np.deg2rad(degrees),
                  grid_width=7, grid_shift=shift, box=box)
    shape, other = ("cube", "ball") if box else ("ball", "cube")
    prompt = f"A blue {shape} moves right. Fixed camera."
    assert verify_output(path, prompt, 2)["status"] == "pass"
    wrong = verify_output(path, prompt.replace(shape, other), 2)
    assert wrong["checks"]["ball_hue_shape" if box else "box_hue_shape"]["observed"] == 0


@pytest.mark.parametrize("a,b,shift,box", [
    (1, 4, 0, False), (-3, 4, 19, True), (1, 5, 0, True),
    (-2, 5, 0, False), (3, 5, 19, True), (4, 5, 0, False),
    (1, 4, 0, True), (-1, 4, 0, True), (-1, 4, 19, True),
    (2, 5, 19, False), (2, 5, 19, True),
])
def test_rotated_grid_shape(tmp_path, a, b, shift, box):
    path = encode(tmp_path / "rotated.mp4", texture="rotated", angle=np.arctan(a/b),
                  grid_width=7, grid_shift=shift, box=box)
    shape, other = ("cube", "ball") if box else ("ball", "cube")
    prompt = f"A blue {shape} moves right. Fixed camera."
    result = verify_output(path, prompt, 2)
    assert result["status"] == "pass", result
    wrong = verify_output(path, prompt.replace(shape, other), 2)
    assert wrong["status"] == "fail"
    assert wrong["checks"]["ball_hue_shape" if box else "box_hue_shape"]["observed"] == 0


@pytest.mark.parametrize("edit,count", [({"missing_at": 0}, 47), ({"swap_at": 0}, 47), ({"partner": True}, 0)])
@pytest.mark.parametrize("angle", [np.arctan(4/5), np.deg2rad(.5), np.deg2rad(-1.5)])
def test_rotated_grid_cannot_supply_a_ball(tmp_path, edit, count, angle):
    path = encode(tmp_path / "edited.mp4", texture="rotated", angle=angle, grid_width=7,
                  grid_shift=19, **edit)
    result = verify_output(path, "A blue ball moves right. Fixed camera.", 2)
    assert result["status"] == "fail"
    assert result["checks"]["ball_hue_shape"]["observed"] == count


@pytest.mark.parametrize("a,b,shift,box,index", [
    (1, 4, 0, True, 42), (-1, 4, 0, True, 1), (-1, 4, 19, True, 46),
    (1, 5, 0, True, 43), (-1, 5, 0, True, 0), (1, 5, 19, True, 1), (2, 5, 19, False, 32),
])
def test_wide_rotated_stripes_require_visible_subject(tmp_path, a, b, shift, box, index):
    shape = "cube" if box else "ball"
    prompt = f"A blue {shape} moves right. Fixed camera."
    for name, edit in [("original", {}), ("swapped", {"swap_at": index}), ("missing", {"missing_at": index})]:
        path = encode(tmp_path / f"{name}.mp4", texture="rotated", angle=np.arctan(a/b), box=box,
                      grid_width=9, grid_shift=shift, **edit)
        result = verify_output(path, prompt, 2)
        assert result["status"] == ("fail" if edit else "pass"), result
        count = result["checks"]["box_hue_shape" if box else "ball_hue_shape"]["observed"]
        assert count in ((45, 46, 47) if edit else (48,))


@pytest.mark.parametrize("a,b,shift,box,index", [
    (1, 4, 0, True, 42), (-1, 4, 0, True, 1), (-1, 4, 19, True, 47),
    (2, 5, 19, True, 34), (2, 5, 19, False, 35),
])
@pytest.mark.parametrize("edit", ["missing_at", "swap_at"])
def test_rotated_grid_needs_actual_contours(tmp_path, a, b, shift, box, index, edit):
    path = encode(tmp_path / "changed.mp4", texture="rotated", angle=np.arctan(a/b), box=box,
                  grid_width=7, grid_shift=shift, **{edit: index})
    shape = "cube" if box else "ball"
    result = verify_output(path, f"A blue {shape} moves right. Fixed camera.", 2)
    assert result["status"] == "fail"
    # Losing a clear neighbor can also invalidate an adjacent edge candidate.
    assert result["checks"]["box_hue_shape" if box else "ball_hue_shape"]["observed"] in (46, 47)


@pytest.mark.parametrize("a,b", [(1, 1), (1, 2), (1, 3), (2, 3), (1, 4), (3, 4), (1, 5), (2, 5), (3, 5), (4, 5)])
def test_grid_line_lengths_match_pixel_counts(a, b):
    from src.analysis.verification import _line_lengths

    for width, height in [(256, 144), (145, 253), (2, 5)]:
        y, x = np.indices((height, width))
        actual = _line_lengths(width, height, a, b)
        assert np.array_equal(actual, np.bincount((a*x+b*y).ravel()))
        assert not actual.flags.writeable


def test_oblique_grid_requires_enough_reliable_lines():
    from src.analysis.verification import _angled_bands

    frame = np.zeros((31, 46, 3), dtype=np.int16)
    y, x = np.nonzero(frame[..., 0])
    with np.errstate(all="raise"):
        assert _angled_bands(frame, x, y, False, 2, 3) is None


@pytest.mark.parametrize("texture,shift,box,edge", [
    ("reverse_shallow", 0, False, [0, 1, 2]),
    ("oblique", 60, False, [45, 46, 47]),
    ("reverse_oblique", 60, True, [46, 47]),
])
def test_grid_edge_uses_only_measured_subjects(tmp_path, texture, shift, box, edge):
    shape = "cube" if box else "ball"
    prompt = f"A blue {shape} moves right. Fixed camera."
    for name, edit in [("original", {}), ("missing", {"missing_at": edge[0]}), ("swap", {"swap_at": edge[-1]})]:
        path = encode(tmp_path / f"{name}.mp4", texture=texture, grid_shift=shift, box=box,
                      grid_width=22 if texture == "reverse_shallow" else 26, **edit)
        result = verify_output(path, prompt, 2)
        if edit:
            assert result["status"] == "fail"
            assert not set(edge).intersection(result.get("gridFrames", []))
        else:
            assert result["status"] == "pass", result
            assert result["gridFrames"] == edge


def test_grid_edge_needs_independent_anchors_and_consistent_geometry():
    from src.analysis.verification import _grid_track

    def point(x, width=40):
        return (x/200, .5, (x-width//2, 80, width, 40))

    anchors = [(point(x), None) for x in (50, 55, 60, 65)]
    edge = [(None, point(x)) for x in (70, 75, 80)]
    shape = (200, 200, 3)
    for reverse in (False, True):
        def track(items):
            return _grid_track(items[::-1] if reverse else items, shape, {})

        # Preserve the measured displacement even when it differs from the fitted line.
        shifted = anchors + edge[:2] + [(None, point(81))]
        assert track(shifted)[0 if reverse else -1] == point(81)[:2]
        assert len(track(anchors[1:] + edge)) == 3
        assert len(track(anchors + edge + [(None, point(85))])) == 4
        assert len(track(anchors + [(None, None)] + edge)) == 4
        assert len(track(anchors + [(None, point(90))])) == 4
        assert len(track(anchors + [(None, point(70, 60))])) == 4
        # Interior confirmations cannot become independent edge anchors.
        assert len(track(anchors[:2] + [(None, point(57))] + anchors[2:] + edge)) == 5


@pytest.mark.parametrize("degrees,index", [(.5, 39), (-.5, 46), (1, 22), (-1, 29), (1.5, 4), (-1.5, 47)])
@pytest.mark.parametrize("edit", ["missing_at", "swap_at"])
def test_nearly_horizontal_grid_needs_box_pixels(tmp_path, degrees, index, edit):
    path = encode(tmp_path / "edited.mp4", texture="rotated", angle=np.deg2rad(degrees), box=True,
                  grid_width=7, grid_shift=19 if degrees > 0 else 0, **{edit: index})
    result = verify_output(path, "A blue cube moves right. Fixed camera.", 2)
    assert result["status"] == "fail"
    assert result["checks"]["box_hue_shape"]["observed"] < 48
    assert index not in result.get("gridFrames", [])


@pytest.mark.parametrize("degrees,index", [(-.75, 26), (-1.25, 43), (-1.75, 11)])
@pytest.mark.parametrize("edit", ["missing_at", "swap_at", "partner"])
def test_clipped_grid_requires_box_in_each_frame(tmp_path, degrees, index, edit):
    path = encode(tmp_path / "edited.mp4", texture="rotated", angle=np.deg2rad(degrees), box=True,
                  grid_width=7, grid_shift=8, **{edit: True if edit == "partner" else index})
    result = verify_output(path, "A blue cube moves right. Fixed camera.", 2)
    assert result["status"] == "fail"
    assert index not in result.get("gridFrames", [])


def test_grid_tip_needs_pitch_and_decoded_support():
    from src.analysis.verification import _exclude_grid_tips

    totals = np.full(160, 100)
    hits = np.zeros_like(totals)
    edges = np.array([45, 52, 97, 104, 149, 156])
    reliable = np.ones(160, dtype=bool)
    _exclude_grid_tips(reliable, edges, hits, totals)
    assert reliable.all()
    hits[:3] = 40
    _exclude_grid_tips(reliable, edges + [0, 0, 6, 6, 0, 0], hits, totals)
    assert reliable.all()
    _exclude_grid_tips(reliable, edges, hits, totals)
    assert np.flatnonzero(~reliable).tolist() == [0, 1]


def test_shallow_square_needs_matching_anchors_and_filled_interior():
    from src.analysis.verification import _consistent_grid_run, _shallow_square

    y, x = np.indices((100, 100))
    square = (abs(x-50) < 24) & (abs(y-50) < 24)
    visible = (abs(x-50) < 21) & (abs(y-50) < 21)
    candidate = _shallow_square(visible, square)
    assert candidate and candidate[3] == "shallow"
    assert _shallow_square(visible, square & (abs(y-50) > 1)) is None
    assert _shallow_square(visible, (x-50)**2 + (y-50)**2 < 24**2) is None
    before = (.45, .5, (21, 26, 50, 48))
    after = (.55, .5, (33, 26, 44, 48))
    assert _consistent_grid_run(before, [candidate], after, visible.shape)
    assert not _consistent_grid_run(before, [candidate[:3]], after, visible.shape)
    assert not _consistent_grid_run(before, [candidate], (.55, .5, (35, 26, 40, 48)), visible.shape)


def test_grid_run_rejects_jump_or_size_change():
    from src.analysis.verification import _consistent_grid_run

    start = (.3, .5, (40, 80, 40, 40))
    middle = (.4, .5, (60, 80, 40, 40))
    end = (.5, .5, (80, 80, 40, 40))
    large = (.4, .5, (45, 60, 70, 80))
    shape = (200, 200, 3)
    assert _consistent_grid_run(start, [middle], end, shape)
    assert not _consistent_grid_run(start, [end], end, shape)
    assert not _consistent_grid_run(start, [large], end, shape)
    assert not _consistent_grid_run(start, [middle], large, shape)


@pytest.mark.parametrize("texture,shift,box,frame", [
    ("vertical_diamond", 32, False, 7),
    ("vertical_diamond", 52, False, 0),
    ("diamond", 48, False, 45),
    ("diamond", 56, True, 0),
])
def test_diagonal_grid_compression_fringe(tmp_path, texture, shift, box, frame):
    direction = "down" if texture == "vertical_diamond" else "right"
    shape = "cube" if box else "ball"
    prompt = f"A blue {shape} moves {direction}. Fixed camera."
    for change in (None, frame):
        path = encode(tmp_path / f"edge-{change}.mp4", texture=texture, grid_width=14, grid_shift=shift,
                      box=box, swap_at=change)
        report = verify_output(path, prompt, 2)
        assert report["status"] == ("pass" if change is None else "fail"), report


def test_shifted_tilted_grid_cannot_turn_a_ball_into_a_box(tmp_path):
    path = encode(tmp_path / "shift.mp4", texture="tilt", grid_width=16, grid_shift=24)
    result = verify_output(path, "A blue cube moves right. Fixed camera.", 2)
    assert result["status"] == "fail"
    assert result["checks"]["box_hue_shape"]["observed"] == 0


@pytest.mark.parametrize("angle,box", [(7, False), (-17, True), (23.7, False), (-36.8, True), (42, False)])
def test_measured_grid_angle(tmp_path, angle, box):
    path = encode(tmp_path / "angle.mp4", texture="rotated", angle=np.deg2rad(angle), box=box, grid_width=7)
    shape, other = ("cube", "ball") if box else ("ball", "cube")
    prompt = f"A blue {shape} moves right. Fixed camera."
    report = verify_output(path, prompt, 2)
    assert report["status"] == "pass", report
    assert report["checks"]["box_hue_shape" if box else "ball_hue_shape"]["observed"] == 48
    wrong = verify_output(path, prompt.replace(shape, other), 2)
    assert wrong["checks"]["ball_hue_shape" if box else "box_hue_shape"]["observed"] == 0


@pytest.mark.parametrize("fault", [{"missing_at": 26}, {"swap_at": 26}, {"partner": True}])
def test_projected_grid_requires_exposed_subject(tmp_path, fault):
    path = encode(tmp_path / "fault.mp4", texture="rotated", angle=np.deg2rad(-23.7),
                  grid_width=7, grid_shift=19, **fault)
    report = verify_output(path, "A blue ball moves right. Fixed camera.", 2)
    assert report["checks"]["ball_hue_shape"]["status"] == "fail"
    assert 26 not in report.get("gridFrames", [])


def test_diagonal_grid_requires_separated_bands_on_both_axes():
    from src.analysis.verification import _diagonal_grid

    y, x = np.indices((144, 256))
    frame = np.zeros((144, 256, 3))
    disk = (x-128)**2 + (y-72)**2 < 24**2
    first = (x+y) % 64 < 12
    grid = first | ((x-y) % 64 < 12)
    crowded = grid | ((x+y) % 64 == 15)
    dense = ((x+y) % 64 < 25) | ((x-y) % 64 < 25)
    assert _diagonal_grid(frame, *np.nonzero(grid | disk)[::-1], False)
    for pattern in (grid, disk | first, disk | crowded, disk | dense):
        assert _diagonal_grid(frame, *np.nonzero(pattern)[::-1], False) is None


def test_box_emerging_from_a_broad_stripe_keeps_direction(tmp_path):
    path = encode(tmp_path / "vertical.mp4", texture="vertical_cross", box=True)
    result = verify_output(path, "A blue cube moves down. Fixed camera.", 2)
    assert result["status"] == "pass", result
    assert result["travel"]["largestStep"] <= result["travel"]["stepLimit"]


@pytest.mark.parametrize("texture,direction", [("cross", "right"), ("vertical_cross", "down")])
@pytest.mark.parametrize("fault", [{}, {"missing_at": 26}, {"swap_at": 27}])
def test_wide_cross_requires_measured_arcs(tmp_path, texture, direction, fault):
    path = encode(tmp_path / "wide.mp4", texture=texture, cross_half=12, **fault)
    result = verify_output(path, f"A blue ball moves {direction}. Fixed camera.", 2)
    if fault:
        assert result["checks"]["ball_hue_shape"]["status"] == "fail"
        assert not set(fault.values()).intersection(result.get("gridFrames", []))
    else:
        assert result["status"] == "pass", result
        assert result["checks"]["ball_hue_shape"]["observed"] == 48
        assert result["gridFrames"] == list(range(23, 31))
        assert verify_output(path, f"A blue cube moves {direction}.", 2)["status"] == "fail"


def test_cross_run_needs_two_anchors_and_consistent_evidence():
    from src.analysis.verification import _grid_track

    def point(i):
        return (.2+i*.03, .5, (20+6*i, 80, 40, 40))

    def track(run):
        return _grid_track([(point(0), None), *run, (point(len(run)+1), None)], (200, 200, 3), {})

    arcs = [(None, (*point(i), "cross")) for i in range(1, 10)]
    assert len(track(arcs[:8])) == 10
    assert len(track(arcs)) == 2
    assert len(track(arcs[:7] + [(None, point(8))])) == 2
    assert len(track(arcs[:7] + [(None, (*point(9), "cross"))])) == 2
    assert len(track(arcs[:7] + [(None, None)])) == 2


def test_vertical_cross_keeps_partly_hidden_arc(tmp_path):
    path = encode(tmp_path / "vertical.mp4", texture="vertical_cross")
    result = verify_output(path, "A blue ball moves down. Fixed camera.", 2)
    assert result["status"] == "pass", result
    assert result["checks"]["ball_hue_shape"]["observed"] == 48
    assert verify_output(path, "A blue cube moves down.", 2)["status"] == "fail"


@pytest.mark.parametrize("box", [False, True])
def test_crossed_bands_require_visible_shape_and_filled_center(box):
    from src.analysis.verification import _single_subject

    y, x = np.indices((144, 256))
    dx, dy = abs(x-128), abs(y-72)
    cross = (dx <= 9) | (dy <= 9)
    subject = np.maximum(dx, dy) < 24 if box else dx**2 + dy**2 < 24**2
    full = cross | subject
    gap = full & ~((dx < 7) & (dy < 7))
    hue = np.array([0., 0., 1.])
    for pattern in (full, cross, gap, cross | (subject & (y < 72))):
        frame = np.zeros((144, 256, 3), dtype=np.int16)
        frame[pattern] = (12, 12, 225)
        point = _single_subject(frame, hue, box=box)
        if pattern is full:
            assert point[:2] == pytest.approx((.5, .5), abs=.01)
        else:
            assert point is None
        assert _single_subject(frame, hue, box=not box) is None


def test_grid_fit_rejects_hidden_center_and_dense_patterns():
    from src.analysis.verification import _crossed_bands

    y, x = np.indices((144, 256))
    lines = abs(y % 48 - 23.5) < 4
    grid = lines | (abs(x % 64 - 31.5) < 4)
    disk = (x-128)**2 + (y-72)**2 < 24**2
    gap = (grid | disk) & ~((abs(x-128) < 6) & (abs(y-72) < 6))
    dense = lines | (x % 24 < 3) | disk
    narrow_gap = grid | ((x >= 38) & (x < 41)) | disk
    frame = np.zeros((144, 256, 3), dtype=np.int16)
    assert _crossed_bands(frame, *np.nonzero(grid | disk)[::-1], False)
    for pattern in (grid, gap, dense, narrow_gap):
        for box in (False, True):
            assert _crossed_bands(frame, *np.nonzero(pattern)[::-1], box) is None


def test_intersecting_bands_alone_never_create_a_subject():
    from src.analysis.verification import _single_subject

    y, x = np.indices((144, 256))
    for pattern in [(abs(y-72) <= 3) | (abs(x-128) <= 3), (x % 54 < 5) | (y % 48 < 4),
                    (abs(y - 72 - 16*np.sin(x/18)) <= 2) | (abs(y - x + 48) <= 3)]:
        frame = np.zeros((144, 256, 3), dtype=np.int16)
        frame[pattern] = (10, 10, 220)
        for box in (False, True):
            assert _single_subject(frame, np.array([0., 0., 1.]), box=box) is None


def test_connected_texture_requires_a_supported_center_and_unique_core():
    from src.analysis.verification import _thick_subject

    y, x = np.indices((144, 256))
    frame = np.zeros((144, 256, 3), dtype=np.int16)
    radius = np.hypot(x-128, y-72)
    line = abs(y - 72 - 9*np.sin(x/17)) < 3
    ring = (radius < 32) & (radius > 12)
    pair = (np.hypot(x-82, y-72) < 16) | (np.hypot(x-170, y-72) < 16)
    for mask in (ring | line, pair | line):
        for box in (False, True):
            assert _thick_subject(frame, *np.nonzero(mask)[::-1], box) is None


@pytest.mark.parametrize("box", [True, False])
def test_saturation_fallback_requires_a_single_filled_silhouette(box):
    from src.analysis.verification import _hue_pixels, _saturated_subject

    y, x = np.indices((144, 256))
    hue = np.array([0., .5, 1.])
    distance = np.maximum(abs(x-128), abs(y-72)) if box else np.hypot(x-128, y-72)
    shape = distance < 18
    hollow = shape & (distance > 9)
    pair = shape | np.roll(shape, 70, axis=1)
    for pattern in (shape, hollow, pair, distance < 6):
        frame = np.full((144, 256, 3), [105, 118, 131], dtype=np.int16)
        frame[pattern] = (32, 50, 68)
        pixels = _hue_pixels(frame, hue)
        result = _saturated_subject(frame, pixels, box)
        assert bool(result) == (pattern is shape)
        assert _saturated_subject(frame, pixels, not box) is None
    # An isolated patch of stronger color must not carry a faint silhouette.
    frame[shape] = (108, 126, 144)
    assert _saturated_subject(frame, _hue_pixels(frame, hue), box) is None


def test_small_saturated_box_against_a_similarly_tinted_landscape():
    from src.analysis.verification import _single_subject

    y, x = np.indices((180, 320))
    frame = np.zeros((180, 320, 3), dtype=np.int16)
    frame[..., 2] = 28 + y//6
    frame[..., 1] = frame[..., 2]//2
    hue = np.array([0., .5, 1.])
    assert _single_subject(frame, hue, box=True) is None
    frame[80:118, 110:148] = (10, 60, 110)
    assert _single_subject(frame, hue, box=True)[2] == (110, 80, 38, 38)
    assert _single_subject(frame, hue) is None
    frame[89:109, 119:139] = (0, 20, 40)
    assert _single_subject(frame, hue, box=True) is None


def test_same_chroma_rejects_hollow_ring_and_stripe():
    from src.analysis.verification import _single_subject

    y, x = np.indices((144, 256))
    radius = np.hypot(x - 128, y - 72)
    for mask in ((radius < 22) & (radius > 10), abs(x - 128) < 12):
        frame = np.full((144, 256, 3), [60, 60, 160], dtype=np.int16)
        frame[mask] += 55
        for box in (False, True):
            assert _single_subject(frame, np.array([0., 0., 1.]), box=box) is None


@pytest.mark.parametrize("subject", ["mountain range", "mountains", "mountain"])
def test_mountain_seed_and_studio_fallback(subject):
    from src.creation.plan import compile_scene_plan
    from src.procedural.renderer import render_frame
    from src.analysis.skyline import mountain_range, lit_skyline

    shot = compile_scene_plan(f"A {subject}. Fixed camera.", 1, config={"render": {"engine": "photoreal"}}, seed=42)
    assert shot.spec.setting == "mountain" and not shot.spec.scene_layers
    assert shot.spec.render_engine == "enhanced"
    first, repeat, other = [render_frame(shot.spec, 0, 256, 144, seed=s) for s in (42, 42, 7)]
    assert mountain_range(first) and mountain_range(other)
    assert not lit_skyline(first)
    assert np.array_equal(first, repeat) and not np.array_equal(first, other)


def test_edge_peaks_need_a_bright_sky_and_cannot_be_tracked_actors():
    from src.analysis.skyline import ridge_peaks

    y, x = np.indices((144, 300))
    ridge = 36 + abs(x % 100 - 50)
    sky = np.where((x < 75) | (x > 225), 120, 190)
    frame = np.repeat(np.where(y < ridge, sky, 45)[..., None], 3, axis=2)
    assert len(ridge_peaks(frame)) == 3
    assert len(ridge_peaks(frame, boxes=[(.4, .2, .2, .2)])) == 2
    assert len(ridge_peaks(np.minimum(frame, 120))) < 3
    assert len(ridge_peaks(np.maximum(frame, 90))) < 3


def test_disk_outline_rejects_hollow_and_angular_regions():
    from src.analysis.verification import _disk_outline

    y, x = np.indices((96, 96))
    radius = np.hypot(x-48, y-48)
    for mask in [(radius < 32) & (radius > 14), np.maximum(abs(x-48), abs(y-48)) < 25,
                 abs(x-48) + abs(y-48) < 32]:
        assert not _disk_outline(*np.nonzero(mask)[::-1])


def test_stepped_roofs_cannot_substitute_for_sloping_peaks():
    from src.creation.plan import compile_scene_plan
    from src.procedural.renderer import render_frame
    from src.analysis.skyline import mountain_range

    shot = compile_scene_plan("City. Fixed camera.", 2, config={"render": {"engine": "procedural"}}, seed=42)
    for seed in range(20):
        assert not mountain_range(render_frame(shot.spec, 0, 256, 144, seed=seed))


def test_city_skyline_replays_seed_and_reports_studio_fallback():
    from src.creation.plan import compile_scene_plan
    from src.procedural.renderer import render_frame
    from src.analysis.skyline import lit_skyline

    shot = compile_scene_plan("A city skyline. Fixed camera.", 1, config={"render": {"engine": "photoreal"}}, seed=42)
    assert shot.spec.setting == "city" and not shot.spec.scene_layers
    assert shot.spec.render_engine == "enhanced"
    assert any("studio cannot" in warning for warning in shot.warnings)
    first, repeat, other = [render_frame(shot.spec, 0, 256, 144, seed=s) for s in (42, 42, 7)]
    assert lit_skyline(first) and lit_skyline(other)
    assert np.array_equal(first, repeat) and not np.array_equal(first, other)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("domain", ["semantic", "interpretation"])
@pytest.mark.parametrize("setting,key", [("city", "skyline"), ("mountain", "mountain_range")])
def test_decoded_landscape_alias_preserves_motion(tmp_path, domain, setting, key):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural"},
           "output": {"dir": str(tmp_path), "width": 320, "height": 192, "fps": 24},
           "registry_mappings": [dict(domain=domain, target="setting", key="evening district",
                                      name="Evening District", value=setting)]}
    gen = ProceduralVideoGenerator(config=cfg)
    prompt = "A red ball moves right in Evening District. Fixed camera."
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "city.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"][key]["observed"]["matches"] == 24
    other = "Mountain range." if setting == "city" else "City."
    assert verify_output(path, other, 2)["status"] == "fail"
    assert verify_output(path, "Space.", 2)["status"] == "fail"
    assert verify_output(path, "City and snow.", 2)["status"] == "unsupported"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("setting,side", [("mountain", "left"), ("city", "right")])
def test_decoded_camera_pan(tmp_path, setting, side):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural"},
           "output": {"dir": str(tmp_path), "width": 320, "height": 192, "fps": 24},
           "registry_mappings": [dict(domain="interpretation", target="setting", key="evening district",
                                      name="Evening District", value=setting)]}
    gen = ProceduralVideoGenerator(config=cfg)
    prompt = f"Evening District. Camera pans {side}."
    shot = gen.prepare(prompt, 2, seed=42)
    assert shot.spec.camera_motion == "pan" and not shot.spec.scene_layers
    assert any(b.get("direction") == side and b.get("locked") for b in shot.bindings)
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "pan.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert .12 < report["checks"]["camera_pan"]["observed"]["progress"][-1] < .16
    wrong = "left" if side == "right" else "right"
    reversed_pan = verify_output(path, f"Evening District. Pan the camera to the {wrong}.", 2, bindings=shot.bindings)
    assert reversed_pan["checks"]["camera_pan"]["status"] == "fail"
    fixed = verify_output(path, "Evening District. Fixed camera.", 2, bindings=shot.bindings)
    assert fixed["checks"]["fixed_background"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("setting,shape,side", [("city", "cube", "right"), ("mountain", "ball", "left")])
def test_camera_pan_and_actor_have_separate_directions(tmp_path, setting, shape, side):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural"},
           "output": {"dir": str(tmp_path), "width": 320, "height": 192, "fps": 24}}
    prompt = f"A red {shape} moves right in a {setting} setting. Camera pans {side}."
    gen = ProceduralVideoGenerator(config=cfg)
    shot = gen.prepare(prompt, 2, seed=42)
    assert shot.spec.camera_motion == "pan" and len(shot.spec.scene_layers) == 1
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "actor-pan.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    observed = report["checks"]["direction"]["observed"]
    assert .63 < observed["relativeToScene"] < .73
    assert (observed["screen"] > observed["relativeToScene"]) == (side == "left")
    wrong = verify_output(path, prompt.replace("moves right", "moves left"), 2)
    assert wrong["checks"]["direction"]["status"] == "fail"
    assert wrong["checks"]["camera_pan"]["status"] == "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("seed,shape,side", [(8, "ball", "left"), (8, "cube", "left"),
                                            (16, "ball", "right"), (24, "ball", "left")])
def test_low_resolution_city_pan_rejects_false_corners(tmp_path, seed, shape, side):
    cfg = {"generation_mode": "production", "feedback_probe": True, "render": {"engine": "procedural"},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": 24}}
    prompt = f"A red {shape} moves right in a city setting. Camera pans {side}."
    gen = ProceduralVideoGenerator(config=cfg)
    gen.prepare(prompt, 2, seed=seed)
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "small.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert .66 < report["checks"]["direction"]["observed"]["relativeToScene"] < .71
    wrong = "ball" if shape == "cube" else "cube"
    assert verify_output(path, prompt.replace(shape, wrong), 2)["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("shape,verb,side", [("ball", "moves", "left"), ("cube", "curves", "right")])
def test_camera_pan_follows_screen_path(tmp_path, shape, verb, side):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural"},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": 24}}
    prompt = (f"A red {shape} {verb} from (20%, 60%) via (48%, 30%) at 0.75 seconds "
              f"to (80%, 65%) in a mountain setting. Camera pans {side}.")
    gen = ProceduralVideoGenerator(config=cfg)
    shot = gen.prepare(prompt, 2, seed=8)
    assert shot.spec.instance["directed_pan"]["screen_path"]
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "route.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["waypoints"]["observed"]["maxError"] < .025
    late = verify_output(path, prompt.replace("0.75 seconds", "1.25 seconds"), 2)
    assert late["checks"]["waypoints"]["status"] == "fail"
    assert late["checks"]["camera_pan"]["status"] == "pass"
    wrong_side = "right" if side == "left" else "left"
    reversed_pan = verify_output(path, prompt.replace(side, wrong_side), 2)
    assert reversed_pan["checks"]["camera_pan"]["status"] == "fail"
    assert reversed_pan["checks"]["waypoints"]["status"] == "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
def test_camera_pan_does_not_change_vertical_travel(tmp_path):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural"},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": 24}}
    prompt = "A red ball moves up in a city setting. Camera pans right."
    gen = ProceduralVideoGenerator(config=cfg)
    gen.prepare(prompt, 2, seed=8)
    generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "up.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    delta = report["checks"]["direction"]["observed"]
    assert delta["screen"] == delta["relativeToScene"] < -.5


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("scene,link,side", [("mountain", "while", "left"),
                                            ("city", "then at 0.75 seconds", "right")])
def test_camera_pan_and_two_screen_paths(tmp_path, scene, link, side):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural"},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": 24}}
    prompt = ("A red cube curves from (20%, 78%) via (50%, 56%) to (80%, 78%), "
              f"{link} a green ball moves from (80%, 18%) to (20%, 18%) in a {scene} setting. Camera pans {side}.")
    gen = ProceduralVideoGenerator(config=cfg)
    shot = gen.prepare(prompt, 2, seed=8)
    assert len(shot.spec.scene_layers) == 2 and shot.spec.instance["directed_pan"]["screen_path"]
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "routes.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["two_subjects"]["observed"] == 48
    other = "left" if side == "right" else "right"
    for changed, key in [(prompt.replace(side, other), "camera_pan"),
                         (prompt.replace("50%, 56%", "50%, 36%"), "waypoints_1"),
                         (prompt.replace("20%, 18%", "35%, 18%"), "waypoints_2")]:
        checks = verify_output(path, changed, 2)["checks"]
        assert {k for k, v in checks.items() if v["status"] != "pass"} == {key}, checks
        assert checks[key]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("scene,link,side", [("city", "then at 0.75 seconds", "left"),
                                            ("mountain", "while", "left")])
def test_camera_pan_with_two_directional_moves(tmp_path, scene, link, side):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural"},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": 24}}
    prompt = f"A red ball moves right, {link} a green cube moves left in a {scene} setting. Camera pans {side}."
    gen = ProceduralVideoGenerator(config=cfg)
    shot = gen.prepare(prompt, 2, seed=8)
    assert not shot.spec.instance["directed_pan"]["screen_path"]
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "moves.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    checks = report["checks"]
    assert checks["two_subjects"]["observed"] == 48
    for i in (1, 2):
        motion = checks[f"direction_{i}"]["observed"]
        assert .12 < motion["screen"] - motion["relativeToScene"] < .15
    timing = "then at 1.25 seconds" if link != "while" else "then"
    for changed, key in [(prompt.replace(link, timing), "motion_timing"),
                         (prompt.replace("moves right", "moves left"), "direction_1"),
                         (prompt.replace("pans left", "pans right"), "camera_pan")]:
        changed_checks = verify_output(path, changed, 2)["checks"]
        assert changed_checks[key]["status"] == "fail", changed_checks
        assert changed_checks["direction_2"]["status"] == "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("scene,radius,side", [("city", 20, "left"), ("mountain", 36, "right")])
def test_orbit_during_pan(tmp_path, scene, radius, side):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural", "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 320, "height": 192, "fps": 24}}
    prompt = (f"A red ball orbits a green cube twice counterclockwise with a radius of {radius}% "
              f"in a {scene} setting. Camera pans {side}.")
    gen = ProceduralVideoGenerator(config=cfg)
    gen.prepare(prompt, 2, seed=42)
    generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "orbit.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    checks = report["checks"]
    for key in ("camera_pan", "orbit_center", "orbit_direction", "orbit_turns", "orbit_distance"):
        assert checks[key]["status"] == "pass"
    assert checks["orbit_center"]["observed"]["screen"] > .12
    assert checks["orbit_center"]["observed"]["relativeToScene"] <= .035


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("scene,heading,side", [("city", "up", "right"), ("mountain", "left", "right"),
                                                ("city", "down", "left"), ("mountain", "right", "left")])
def test_follow_during_pan(tmp_path, scene, heading, side):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural", "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 320, "height": 192, "fps": 24}}
    prompt = (f"A red ball follows a green cube {heading} with centers 40% apart "
              f"in a {scene} setting. Camera pans {side}.")
    gen = ProceduralVideoGenerator(config=cfg)
    gen.prepare(prompt, 2, seed=42)
    generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "follow.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    checks = report["checks"]
    for key in ("camera_pan", "follow_motion", "follow_order", "follow_spacing"):
        assert checks[key]["status"] == "pass"
    assert checks["two_subjects"]["observed"] == 48
    motion = checks["follow_motion"]["observed"]
    delta = np.subtract(motion["relativeToScene"], motion["screen"])
    assert np.allclose(delta, 0 if heading in ("up", "down") else (.14 if side == "right" else -.14), atol=.01)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("scene,link", [("city", "while"), ("city", "then at 0.75 seconds"),
                                       ("mountain", "then at 0.75 seconds")])
def test_vertical_pair_during_pan(tmp_path, scene, link):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural", "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 320, "height": 192, "fps": 24}}
    prompt = f"A red ball moves up, {link} a green cube moves down in a {scene} setting. Camera pans left."
    gen = ProceduralVideoGenerator(config=cfg)
    gen.prepare(prompt, 2, seed=42)
    generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "vertical.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["two_subjects"]["observed"] == 48
    if scene == "mountain":
        assert report["checks"]["mountain_range"]["observed"]["matches"] >= 20


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine", ["procedural", "photoreal"])
@pytest.mark.parametrize("parallel", [False, True])
def test_percentage_path_with_directional_partner(tmp_path, engine, parallel):
    cfg = {"generation_mode": "production", "render": {"engine": engine, "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 320, "height": 192, "fps": 24}}
    if parallel:
        prompt = "A red ball moves right while a green cube moves from (80%, 72%) via (60%, 85%) to (20%, 72%)."
        move, waypoint, wrong = "direction_1", "waypoints_2", ("right", "left")
    else:
        prompt = ("A red ball curves from (20%, 30%) via (50%, 13%) to (80%, 30%), "
                  "then at 0.75 seconds a green cube moves left.")
        move, waypoint, wrong = "direction_2", "waypoints_1", ("left", "right")
    gen = ProceduralVideoGenerator(config=cfg)
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "mixed.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["two_subjects"]["observed"] == 48
    for changed, key in [(prompt.replace(*wrong), move), (prompt.replace("80%", "45%"), waypoint),
                         (prompt.replace("while", "then at 1 second") if parallel else
                          prompt.replace("0.75", "1.25"), "motion_timing")]:
        checks = verify_output(path, changed, 2)["checks"]
        assert checks[key]["status"] == "fail", checks


def test_mixed_parallel_travel_requires_real_overlap():
    from src.analysis.verification import _paired_paths, _requirements

    prompt = ("A red ball moves from (20%, 25%) via (80%, 25%) at 1s to (80%, 25%), "
              "while a green cube moves left.")
    wants, issues = _requirements(prompt, [])
    assert not issues
    # Both fulfill their spatial instructions. The cube starts only after
    # the ball reaches its final position and holds for the second half.
    paired = [([(.2 + .6*min(i/24, 1), .25), (.8 - .6*max(i/24-1, 0), .75)], None)
              for i in range(48)]
    checks = {}
    _paired_paths(wants, paired, 48, 24, 2, lambda key, ok, *_: checks.update({key: bool(ok)}))
    assert checks == {"waypoints_1": True, "direction_2": True, "motion_timing": False}
    moving, issues = _requirements(prompt + " City. Camera pans right.", [])
    assert not issues and moving["pan"] == "right"
    checks.clear()
    _paired_paths(moving, paired, 48, 24, 2, lambda key, ok, *_: checks.update({key: ok}), [None]*47)
    assert checks["waypoints_1"] and checks["direction_2"] is None and checks["motion_timing"] is None


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("route_first", [True, False])
def test_mixed_pan_uses_separate_coordinate_systems(tmp_path, route_first):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural", "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 320, "height": 192, "fps": 24}}
    if route_first:
        prompt = ("A red ball curves from (20%, 30%) via (50%, 13%) to (80%, 30%), "
                  "then at 0.75 seconds a green cube moves left in a mountain setting. Camera pans left.")
        side, other, actor, waypoint = "left", "right", 2, "50%, 13%"
    else:
        prompt = ("A red ball moves right while a green cube moves from (80%, 72%) via (60%, 85%) "
                  "to (20%, 72%) in a city setting. Camera pans right.")
        side, other, actor, waypoint = "right", "left", 1, "60%, 85%"
    gen = ProceduralVideoGenerator(config=cfg)
    shot = gen.prepare(prompt, 2, seed=42)
    assert [layer["screen_path"] for layer in shot.spec.scene_layers] == [route_first, not route_first]
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "mixed-pan.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    motion = report["checks"][f"direction_{actor}"]["observed"]
    assert abs(motion["relativeToScene"] - motion["screen"]) == pytest.approx(.138, abs=.01)
    for changed, key in [(prompt.replace("pans " + side, "pans " + other), "camera_pan"),
                         (prompt.replace("moves " + side, "moves " + other), f"direction_{actor}"),
                         (prompt.replace(waypoint, "50%, 50%"), f"waypoints_{3-actor}")]:
        checks = verify_output(path, changed, 2)["checks"]
        assert checks[key]["status"] == "fail", checks


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("prompt", [
    "A red ball moves up while a green cube moves from (75%, 70%) to (75%, 25%) in a city setting. Camera pans left.",
    "A red ball moves right, then at 0.75 seconds a green cube moves from (80%, 72%) via (60%, 85%) "
    "to (20%, 72%) in a city setting. Camera pans left.",
    "A red ball curves from (20%, 30%) via (50%, 13%) to (80%, 30%), then at 0.75 seconds "
    "a green cube moves left in a mountain setting. Camera pans right.",
])
def test_mixed_pan_preserves_dim_silhouettes_and_edge_peaks(tmp_path, prompt):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural", "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 320, "height": 192, "fps": 24}}
    gen = ProceduralVideoGenerator(config=cfg)
    gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, output_path=tmp_path / "edge.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    assert gen.last_verification["checks"]["two_subjects"]["observed"] == 48
    assert verify_output(path, prompt.replace("ball", "cube"), 2)["checks"]["two_subjects"]["status"] == "fail"


def test_covered_peak_needs_camera_alignment_and_obstruction():
    from src.analysis.skyline import covered_peak

    reference = [(.2, .3), (.5, .4), (.8, .35)]
    current = [(.15, .3), (.75, .35)]
    boxes = [(.4, .3, .1, .2)]
    assert covered_peak(reference, current, .05, boxes)
    assert not covered_peak(reference, current, -.05, boxes)
    assert not covered_peak(reference, current[:1], .05, boxes)
    assert not covered_peak(reference, current, .05, [(.4, .6, .1, .2)])
    assert not covered_peak(reference[:2], current, .05, boxes)

    # The actor covers only the right slope, leaving the summit in view.
    boxes = [(.47, .43, .1, .1)]
    slopes = {(.5, -1): [], (.5, 1): [(.53, .44), (.54, .46), (.55, .48)]}
    left = {-1: [(.45, .4)], 1: []}
    assert covered_peak(reference, current, .05, boxes, slopes, left)
    assert not covered_peak(reference, current, .05, boxes, slopes, {-1: [], 1: [(.45, .4)]})
    assert not covered_peak(reference, current, .05, boxes, slopes, {-1: [(.35, .4)], 1: []})
    assert not covered_peak(reference, current, .05, [(.49, .43, .1, .1)], slopes, left)


def _mountain_crop_source():
    y, x = np.indices((144, 320))
    ridge = 30 + abs(x % 64 - 32) + np.array([2, 20, 0, 16, 7])[x // 64]
    frame = np.full((144, 320, 3), 205, dtype=np.uint8)
    frame[y >= ridge] = 60
    return frame, np.rint(np.linspace(0, 36, 48)).astype(int)


def test_orbit_cannot_lock_to_screen_during_pan(tmp_path, monkeypatch):
    source, offsets = _mountain_crop_source()
    frames = np.stack([source[:, i:i+256] for i in offsets])
    y, x = np.indices((144, 256))
    for frame, angle in zip(frames, np.arange(48)*np.pi/24):
        frame[(abs(x-128) < 11) & (abs(y-72) < 11)] = (10, 230, 10)
        cx, cy = 128 + 64*np.cos(angle), 72 + 36*np.sin(angle)
        frame[(x-cx)**2 + (y-cy)**2 < 11**2] = (230, 10, 10)
    prompt = "A red ball orbits a green cube once clockwise in a mountain setting. Camera pans right."
    checks = _verify_landscape(tmp_path, frames, prompt)["checks"]
    for key in ("camera_pan", "orbit_direction", "orbit_turns", "orbit_radius"):
        assert checks[key]["status"] == "pass", checks
    anchor = checks["orbit_center"]
    assert anchor["status"] == "fail" and anchor["observed"]["screen"] < .01
    assert anchor["observed"]["relativeToScene"] > .1

    # The radius and winding still have direct evidence when the background is unmeasurable.
    monkeypatch.setattr("src.analysis.verification.pan_offset", lambda *args: None)
    checks = verify_output(tmp_path / "landscape.mp4", prompt, 2)["checks"]
    assert checks["orbit_center"]["status"] == checks["camera_pan"]["status"] == "unsupported"
    assert checks["orbit_radius"]["status"] == checks["orbit_turns"]["status"] == "pass"


@pytest.mark.parametrize("mode", ["pan", "stationary", "jump", "steps", "reversal", "landmark", "pair", "mixed", "following"])
def test_independent_camera_pan_requires_progress(tmp_path, mode):
    frame, offsets = _mountain_crop_source()
    y, x = np.indices(frame.shape[:2])
    if mode == "stationary":
        offsets[:] = 0
    elif mode == "jump":
        offsets[:24], offsets[24:] = 0, 36
    elif mode == "steps":
        offsets = np.repeat([0, 12, 24, 36], 12)
    elif mode == "reversal":
        offsets[20:25] -= 11
    prompt = "Mountains. Camera pans right."
    if mode in ("landmark", "pair", "mixed", "following"):
        # The ball travels left on screen solely because the camera pans.
        frame[(x-152)**2 + (y-97)**2 < 13**2] = (230, 10, 10)
        prompt = "A red ball moves left in a mountain setting. Camera pans right."
        if mode in ("pair", "mixed", "following"):
            frame[(abs(x-84) < 12) & (abs(y-97) < 12)] = (10, 230, 10)
            prompt = prompt.replace("left in", "left while a green cube moves left in")
            if mode == "following":
                prompt = "A red ball follows a green cube left in a mountain setting. Camera pans right."
            if mode == "mixed":
                prompt = prompt.replace("cube moves left", "cube moves from (33%, 67%) to (19%, 67%)")
    frames = np.stack([frame[:, i:i+256] for i in offsets])
    result = _verify_landscape(tmp_path, frames, prompt)
    assert result["checks"]["mountain_range"]["status"] == "pass"
    moving = mode in ("pan", "landmark", "pair", "mixed", "following")
    assert result["checks"]["camera_pan"]["status"] == ("pass" if moving else "fail"), result
    if mode == "following":
        checks = result["checks"]
        assert checks["follow_order"]["status"] == checks["follow_spacing"]["status"] == "pass"
        motion = checks["follow_motion"]
        assert motion["status"] == "fail" and max(motion["observed"]["screen"]) < -.1
        assert np.allclose(motion["observed"]["relativeToScene"], 0, atol=.01)
    if mode in ("pair", "mixed"):
        if mode == "mixed":
            assert result["checks"]["waypoints_2"]["status"] == "pass"
        for key in (("direction_1", "direction_2") if mode == "pair" else ("direction_1",)):
            motion = result["checks"][key]
            assert motion["status"] == "fail" and motion["observed"]["screen"] < -.1
            assert abs(motion["observed"]["relativeToScene"]) < .01
        assert result["checks"]["motion_timing"]["status"] == "fail"
    if mode == "landmark":
        motion = result["checks"]["direction"]
        assert motion["status"] == "fail" and motion["observed"]["screen"] < -.1
        assert abs(motion["observed"]["relativeToScene"]) < .01


@pytest.mark.parametrize("mode", ["smooth", "reversal", "jump"])
@pytest.mark.parametrize("pan", [False, True])
def test_single_travel_checks_intermediate_frames(tmp_path, mode, pan):
    y, x = np.indices((144, 320))
    ridge = 30 + abs(x % 64 - 32) + np.array([2, 20, 0, 16, 7])[x // 64]
    scene = np.full((144, 320, 3), 205, dtype=np.uint8)
    scene[y >= ridge] = 60
    frames = []
    # All three trajectories start and end at the same positions.
    progress = np.linspace(0, 1, 48)
    if mode == "jump":
        progress = np.repeat([0, 1], 24)
    elif mode == "reversal":
        progress = np.interp(np.arange(48), [0, 16, 28, 47], [0, .55, .35, 1])
    for i, fraction in enumerate(progress):
        frame = scene.copy()
        if pan:
            frame[(x-round(55+150*fraction))**2 + (y-104)**2 < 13**2] = (230, 10, 10)
        else:
            frame[(abs(x-128) < 12) & (abs(y-round(115-85*fraction)) < 12)] = (230, 10, 10)
        offset = round(i*36/47) if pan else 0
        frames.append(frame[:, offset:offset+256])
    prompt = ("A red ball moves right in a mountain setting. Camera pans right." if pan
              else "A red cube moves up. Fixed camera.")
    result = _verify_landscape(tmp_path, np.stack(frames), prompt)
    checks = result["checks"]
    assert checks["camera_pan" if pan else "fixed_background"]["status"] == "pass", result
    assert checks["direction"]["status"] == ("pass" if mode == "smooth" else "fail"), result
    continuity = result["travel"]
    if mode == "jump":
        assert continuity["largestStep"] > .5 and continuity["stepFrame"] == 24
    elif mode == "reversal":
        assert continuity["backtrack"] > .1 and continuity["largestStep"] < .05
    else:
        assert continuity["backtrack"] < .01 and continuity["largestStep"] < .03


@pytest.mark.parametrize("mode", ["parallel", "jump", "mixed", "handoff", "early", "late"])
def test_pair_requires_continuous_travel_and_stationary_holds(tmp_path, mode):
    y, x = np.indices((144, 256))
    frames = []
    sequential = mode in ("handoff", "early", "late")
    for i in range(48):
        a = min(i/24, 1) if sequential else i/48
        b = max(i/24-1, 0) if sequential else i/48
        if mode == "jump":
            a = b = int(i >= 24)
        if mode == "mixed":
            b = .5*b + .5*int(i >= 24)
        # Move a waiting actor sideways and back without changing its
        # measured start or end along the requested axis.
        ay = 36 + (12 if mode == "late" and 32 <= i < 40 else 0)
        by = 108 - (12 if mode == "early" and 8 <= i < 16 else 0)
        frame = np.zeros((144, 256, 3), dtype=np.uint8)
        frame[(x-round(51+154*a))**2 + (y-ay)**2 < 13**2] = (230, 10, 10)
        frame[(abs(x-round(205-154*b)) < 12) & (abs(y-by) < 12)] = (10, 230, 10)
        frames.append(frame)
    first = "A red ball moves right"
    if mode == "mixed":
        first = "A red ball moves from (20%, 25%) to (80%, 25%)"
    prompt = first + (", then " if sequential else " while ") + "a green cube moves left."
    report = _verify_landscape(tmp_path, np.stack(frames), prompt)
    checks = report["checks"]
    assert checks["two_subjects"]["status"] == "pass", report
    if mode in ("parallel", "handoff"):
        assert report["status"] == "pass", report
    elif mode == "mixed":
        assert checks["waypoints_1"]["status"] == "pass", report
        assert checks["direction_2"]["status"] == "fail", report
    elif mode == "jump":
        assert all(t["stepFrame"] == 24 and t["largestStep"] > .55 for t in report["pairTravel"].values())
        for key in ("direction_1", "direction_2", "motion_timing"):
            assert checks[key]["status"] == "fail", report
    else:
        waiting = "2" if mode == "early" else "1"
        assert report["pairTravel"][waiting]["holdDrift"] > .07
        assert checks["direction_1"]["status"] == checks["direction_2"]["status"] == "pass"
        assert checks["motion_timing"]["status"] == "fail", report


def test_flat_background_cannot_establish_camera_pan():
    from src.analysis.skyline import pan_offset

    blank = np.zeros((144, 256, 3), dtype=np.int16)
    assert pan_offset(blank, blank) is None
    blank[:, ::8] = 255
    assert pan_offset(blank, np.roll(blank, 4, axis=1)) is None


@pytest.mark.parametrize("mode", ["range", "single", "outline", "dropout"])
def test_independent_mountain_profiles(tmp_path, mode):
    y, x = np.indices((144, 256))
    # Build slopes directly from coordinates without the scene renderer.
    period = 256 if mode == "single" else 64
    ridge = 32 + abs(x % period - period//2)
    land = y >= ridge
    if mode == "outline":
        land &= y < ridge + 6
    frame = np.full((144, 256, 3), 196, dtype=np.uint8)
    frame[land] = 65
    frames = np.repeat(frame[None], 48, axis=0)
    if mode == "dropout":
        frames[20:28] = 0
    result = _verify_landscape(tmp_path, frames, "Mountain range.")
    check = result["checks"]["mountain_range"]
    assert check["status"] == ("pass" if mode == "range" else "fail"), result
    if mode == "dropout":
        assert check["observed"]["matches"] == 16


@pytest.mark.parametrize("mode", ["city", "flat", "unlit", "dropout"])
def test_skyline_requires_roof_steps_and_lights_throughout(tmp_path, mode):
    frame = np.full((144, 256, 3), 168, dtype=np.uint8)
    for x, roof in enumerate([54, 88, 44, 60, 80, 40, 62, 75]):
        top = 62 if mode == "flat" else roof
        left = x * 32
        frame[top:, left:left+32] = 30
        if mode != "unlit":
            frame[top+5::7, left+4:left+32:7] = 250
    frames = np.repeat(frame[None], 48, axis=0)
    if mode == "dropout":
        frames[19:29] = 0
    result = _verify_landscape(tmp_path, frames, "City.")
    assert result["checks"]["skyline"]["status"] == ("pass" if mode == "city" else "fail"), result


def _verify_landscape(tmp_path, frames, prompt):
    path = tmp_path / "landscape.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "256x144", "-framerate", "24", "-i", "-", "-f", "lavfi", "-i",
                    "anullsrc=r=44100:cl=mono", "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(path)], input=frames.tobytes(), check=True)
    return verify_output(path, prompt, 2)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine,subject,side", [
    ("procedural", "A red ball follows a green cube left in ", "left"),
    ("photoreal", "A red ball orbits a green cube once clockwise in ", "right"),
    ("photoreal", "A red cube moves from (20%, 60%) to (70%, 65%) in ", "left"),
    ("photoreal", "", "right"),
])
def test_decoded_starfield_pan(tmp_path, engine, subject, side):
    cfg = {"generation_mode": "production", "feedback_probe": True,
           "render": {"engine": engine, "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": 12},
           "registry_mappings": [dict(domain="interpretation", target="setting", key="deep orbit",
                                      name="Deep Orbit", value="space")]}
    gen = ProceduralVideoGenerator(config=cfg)
    prompt = f"{subject}Deep Orbit. Camera pans {side}."
    plan = gen.prepare(prompt, 2, seed=8)
    assert plan.spec.instance["directed_pan"]["side"] == side
    if engine == "photoreal":
        assert plan.preview()["studio"]["starfield"]
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, seed=8, output_path=tmp_path / "pan.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["starfield"]["status"] == "pass"
    assert .12 < report["checks"]["camera_pan"]["observed"]["progress"][-1] < .15
    opposite = "right" if side == "left" else "left"
    wrong = verify_output(path, prompt.replace("pans " + side, "pans " + opposite), 2, bindings=plan.bindings)
    assert wrong["checks"]["camera_pan"]["status"] == "fail"
    assert verify_output(path, "Space. Fixed camera.", 2)["status"] != "pass"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine,shape,side,camera,fps", [
    ("procedural", "cube", "left", "Follow the cube.", 12),
    ("photoreal", "ball", "right", "Tracking camera.", 60),
    ("procedural", "ball", "down", "Tracking camera.", 24),
    ("photoreal", "cube", "up", "Follow the cube.", 12),
])
def test_tracking_in_space_needs_camera_and_subject(tmp_path, engine, shape, side, camera, fps):
    cfg = {"generation_mode": "production", "feedback_probe": True,
           "render": {"engine": engine, "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": fps},
           "registry_mappings": [
               dict(domain="color", key="fire", name="Private Ember", r=240, g=48, b=18),
               dict(domain="semantic", target="setting", key="private", name="Private Vale", value="space")]}
    gen = ProceduralVideoGenerator(config=cfg)
    brief = f"A Private Ember {shape} moves {side} in the Private Vale. "
    prompt = brief + camera
    plan = gen.prepare(prompt, 2, seed=8)
    assert not plan.warnings
    assert plan.spec.instance["track_subject"]
    assert any(b["domain"] == "camera" and b["key"] == "tracking" for b in plan.bindings)
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, seed=8, output_path=tmp_path / "track.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["camera_tracking"]["observed"]["maxOffset"] <= .035
    direction = report["checks"]["direction"]["observed"]
    vertical = side in ("up", "down")
    assert abs(direction["screen"]) < .02 and abs(direction["relativeToScene"]) > (.55 if vertical else .6)
    dimension = "height" if vertical else "width"
    assert dimension in report["checks"]["camera_pan"]["expected"]
    opposite = {"left": "right", "right": "left", "up": "down", "down": "up"}[side]
    wrong = verify_output(path, prompt.replace(side, opposite), 2, bindings=plan.bindings)
    assert wrong["checks"]["camera_tracking"]["status"] == "fail"
    assert wrong["checks"]["direction"]["status"] == "fail"
    # Translate the decoded picture across the travel axis, preserving
    # apparent camera motion but taking the subject out of center.
    shifted = tmp_path / "shifted.mp4"
    filters = "crop=240:144:0:0,pad=256:144:16:0" if vertical else "crop=256:134:0:0,pad=256:144:0:10"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(path), "-vf", filters,
                    "-c:v", "libx264", "-crf", "12", "-c:a", "copy", str(shifted)], check=True)
    offset = verify_output(shifted, prompt, 2, bindings=plan.bindings)
    assert offset["checks"]["camera_pan"]["status"] == "pass"
    assert offset["checks"]["direction"]["status"] == "pass"
    assert offset["checks"]["camera_tracking"]["status"] == "fail"
    if vertical:
        return
    gen = ProceduralVideoGenerator(config=cfg)
    pan = generate_full_video(brief + f"Camera pans {side}.", 2, generator=gen, config=cfg,
                              seed=8, output_path=tmp_path / "pan.mp4")
    untracked = verify_output(pan, prompt, 2, bindings=plan.bindings)
    assert untracked["checks"]["camera_pan"]["status"] == "pass"
    assert untracked["checks"]["camera_tracking"]["status"] == "fail"


@pytest.mark.parametrize("brief", [
    "A red ball moves left in space. Follow the cube.",
    "A red ball moves up in space. Tracking camera. Fixed camera.",
    "A red ball moves right in space. Tracking camera. Fixed camera.",
    "A red ball moves right in space. Tracking camera. Camera pans right.",
])
def test_unsupported_space_tracking_is_explicit(brief):
    from src.analysis.verification import _requirements
    from src.creation.plan import compile_scene_plan

    plan = compile_scene_plan(brief, 2, config={}, seed=8)
    assert plan.warnings and not plan.spec.instance.get("track_subject")
    wants, issues = _requirements(brief, plan.bindings)
    assert "camera_tracking" in issues and not wants.get("tracking")


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine,domain,fps", [
    ("procedural", "semantic", 12), ("photoreal", "interpretation", 60),
])
def test_registry_ocean_delivery(tmp_path, engine, domain, fps):
    cfg = {"generation_mode": "production", "feedback_probe": True,
           "render": {"engine": engine, "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": fps},
           "registry_mappings": [dict(domain=domain, target="setting", key="private",
                                      name="Private Vale", value="ocean")]}
    gen = ProceduralVideoGenerator(config=cfg)
    prompt = "Private Vale. Fixed camera."
    plan = gen.prepare(prompt, 2, seed=8)
    assert plan.spec.instance["ocean_view"] and not plan.warnings
    if engine == "photoreal":
        assert plan.preview()["studio"]["ocean"]
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, seed=8, output_path=tmp_path / "sea.mp4")
    assert gen.last_verification["status"] == "pass", gen.last_verification
    assert gen.last_verification["checks"]["ocean"]["status"] == "pass"
    assert verify_output(path, "Sea waves. Fixed camera.", 2)["status"] == "pass"
    assert verify_output(path, "Mountain range.", 2)["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine,shape,motion,appearance,fps", [
    ("procedural", "ball", "", "", 24),
    ("procedural", "cube", " moves left", "", 12),
    ("photoreal", "ball", " moves up", " Diameter 22% of frame width. Light from the right.", 60),
    ("photoreal", "cube", " moves down", " Width 22% of frame width. Light from the right.", 24),
])
def test_ocean_foreground_and_waves(tmp_path, engine, shape, motion, appearance, fps):
    cfg = {"generation_mode": "production", "feedback_probe": True,
           "render": {"engine": engine, "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": fps},
           "registry_mappings": [
               dict(domain="color", key="fire", name="Private Ember", r=240, g=48, b=18),
               dict(domain="interpretation", target="setting", key="private", name="Private Vale", value="ocean")]}
    gen = ProceduralVideoGenerator(config=cfg)
    finish = "matte " if appearance else ""
    prompt = f"A {finish}Private Ember {shape}{motion} in the Private Vale. Fixed camera.{appearance}"
    plan = gen.prepare(prompt, 2, seed=8)
    assert plan.spec.instance["ocean_view"] and len(plan.spec.scene_layers) == 1
    if appearance:
        assert plan.preview()["studio"]["ocean"]
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, seed=8, output_path=tmp_path / "actor.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["ocean"]["status"] == "pass"
    assert report["checks"]["fixed_background"]["status"] == "pass"
    wrong = verify_output(path, prompt.replace("Private Vale", "snow"), 2, bindings=plan.bindings)
    assert wrong["checks"]["falling_snow"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("engine,action,kind,fps", [
    ("procedural", "moves right while a green cube moves left", "tracks", 12),
    ("photoreal", "moves up, then at 0.75 seconds a green cube moves down", "tracks", 24),
    ("photoreal", "orbits a green cube once clockwise", "orbit", 60),
    ("procedural", "follows a green cube left", "following", 24),
])
def test_ocean_pair_keeps_waves_and_both_actors(tmp_path, engine, action, kind, fps):
    cfg = {"generation_mode": "production", "feedback_probe": True,
           "render": {"engine": engine, "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": fps},
           "registry_mappings": [
               dict(domain="color", key="fire", name="Private Ember", r=240, g=48, b=18),
               dict(domain="semantic", target="setting", key="private", name="Private Vale", value="ocean")]}
    gen = ProceduralVideoGenerator(config=cfg)
    prompt = f"A Private Ember ball {action} in the Private Vale. Fixed camera."
    plan = gen.prepare(prompt, 2, seed=8)
    assert plan.spec.instance["ocean_view"] and len(plan.spec.scene_layers) == 2
    if engine == "photoreal":
        assert plan.preview()["studio"]["ocean"]
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, seed=8, output_path=tmp_path / "pair.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["oceanRequest"]["group"] == kind
    assert report["oceanRequest"]["boxes"] == [False, True]
    for key in ("two_subjects", "fixed_background", "ocean"):
        assert report["checks"][key]["status"] == "pass"
    wrong = verify_output(path, prompt.replace("Private Vale", "snow"), 2, bindings=plan.bindings)
    assert wrong["checks"]["falling_snow"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs mux tools")
@pytest.mark.parametrize("engine,setting,fps,count", [
    ("procedural", "ocean", 12, 3), ("photoreal", "ocean", 60, 3), ("procedural", "snow", 24, 3),
    ("procedural", "ocean", 24, 4), ("photoreal", "ocean", 12, 5), ("photoreal", "ocean", 24, 6),
])
def test_chain_setting_keeps_all_contacts(tmp_path, engine, setting, fps, count):
    cfg = {"generation_mode": "production", "feedback_probe": True,
           "render": {"engine": engine, "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": fps},
           "registry_mappings": [
               dict(domain="color", key="fire", name="Private Ember", r=240, g=48, b=18),
               dict(domain="interpretation", target="setting", key="private", name="Private Vale", value=setting)]}
    gen = ProceduralVideoGenerator(config=cfg)
    hits = ["green ball at 0.5s", "blue ball at 1.4s"] if count == 3 else [
        f"{color} ball at {2*i/count:.4f}s"
        for i, color in enumerate(["green", "blue", "yellow", "cyan", "magenta"][:count-1], 1)
    ]
    chain = ", which ".join(f"hits a {hit}" for hit in hits)
    prompt = f"A Private Ember ball {chain} with impact sounds in the Private Vale. Fixed camera."
    plan = gen.prepare(prompt, 2, seed=8)
    assert not plan.warnings and len(plan.spec.scene_layers) == count
    if engine == "photoreal":
        assert plan.preview()["studio"]["ocean"]
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, seed=8, output_path=tmp_path / "three.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    key = "ocean" if setting == "ocean" else "falling_snow"
    visibility = "three_subjects" if count == 3 else "group_visibility"
    for check in (key, visibility, "fixed_background", "motion_transfer", "impact_sync", "contact_timing"):
        assert report["checks"][check]["status"] == "pass"
    if count == 4:
        wrong = verify_output(path, prompt.replace("yellow", "cyan"), 2, bindings=plan.bindings)
        assert wrong["checks"][visibility]["status"] == "fail"
    wrong = verify_output(path, prompt.replace(hits[0], "green ball at 0.15s"), 2, bindings=plan.bindings)
    assert wrong["checks"]["contact_timing"]["status"] == "fail"
    wrong = verify_output(path, prompt.replace("Private Vale", "rain"), 2, bindings=plan.bindings)
    assert wrong["checks"]["falling_rain"]["status"] == "fail"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs mux tools")
def test_low_rate_ocean_contact_keeps_the_measured_rim(tmp_path):
    cfg = {"generation_mode": "production", "feedback_probe": True,
           "render": {"engine": "procedural", "upgrade_resolution": False},
           "output": {"dir": str(tmp_path), "width": 256, "height": 144, "fps": 12},
           "registry_mappings": [
               dict(domain="color", key="fire", name="Private Ember", r=240, g=48, b=18),
               dict(domain="interpretation", target="setting", key="private", name="Private Vale", value="ocean")]}
    gen = ProceduralVideoGenerator(config=cfg)
    prompt = ("A Private Ember ball hits a green ball, which hits a blue ball, which hits a yellow ball, "
              "which hits a cyan ball, which hits a magenta ball with impact sounds in the Private Vale. Fixed camera.")
    plan = gen.prepare(prompt, 2, seed=42)
    path = generate_full_video(prompt, 2, generator=gen, config=cfg, seed=42, output_path=tmp_path / "rim.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["group_visibility"]["observed"] == 24
    wrong = prompt.replace("green ball", "green ball at 0.15s")
    assert verify_output(path, wrong, 2, bindings=plan.bindings)["checks"]["contact_timing"]["status"] == "fail"

    # Change only frame four, keeping the original audio and both neighbors.
    erase = "x=36:y=66:w=20:h=26:color=gray"
    square = "x=38:y=68:w=18:h=18:color=0xf03012"
    hole = "x=42:y=72:w=12:h=12:color=gray"
    for name, boxes in (("control", []), ("missing", [erase]), ("square", [erase, square]), ("hole", [hole])):
        target = tmp_path / f"{name}.mp4"
        filters = ",".join(f"drawbox={box}:t=fill:enable='eq(n,4)'" for box in boxes)
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-i", str(path), "-vf", filters or "null",
                        "-c:v", "libx264", "-crf", "0", "-c:a", "copy", str(target)], check=True)
        result = verify_output(target, prompt, 2, bindings=plan.bindings)
        assert result["status"] == ("pass" if name == "control" else "fail"), name
        assert result["checks"]["group_visibility"]["observed"] == (24 if name == "control" else 23)


def test_disk_rim_rejects_outliers_and_wide_halos():
    from src.analysis.verification import _disk_rim

    y, x = np.mgrid[:40, :40]
    point = (.5, .5, (12, 12, 16, 16))
    radius = np.hypot(x-19.5, y-19.5)
    disk = radius <= 9
    assert _disk_rim(point, x[disk], y[disk]) == (.5, .5, (11, 11, 18, 18))
    speck = radius <= 8
    speck[20, 11] = True
    for mask in (speck, radius <= 11, (abs(x-19.5) < 9) & (abs(y-19.5) < 9)):
        assert _disk_rim(point, x[mask], y[mask]) == point


def test_water_hue_requires_a_disk_with_a_filled_center():
    from src.analysis.verification import _contrast_disk

    y, x = np.mgrid[:144, :256]
    radius = np.hypot(x-128, y-80)
    for mask, valid in [(radius <= 10, True), ((radius >= 6) & (radius <= 10), False),
                        ((abs(x-128) <= 9) & (abs(y-80) <= 9), False)]:
        frame = np.empty((144, 256, 3), dtype=np.int16)
        frame[:] = [30, 95, 115]
        frame[mask] = [20, 200, 205]
        point = _contrast_disk(frame, (x.ravel(), y.ravel()))
        assert (point is not None) == valid


def test_moving_foreground_cannot_supply_wave_motion():
    from src.analysis.ocean import sky_drift, water_view, wave_motion

    y, x = np.mgrid[:144, :256]
    sky = 175 + 50*np.exp(-((x-70)/30)**2)
    ripple = 22*np.sin(.15*x + .9*y)
    still = np.where((y < 54)[..., None], sky[..., None] + [0, 10, 25],
                     ripple[..., None] + [35, 100, 145]).astype(np.int16)
    views = []
    for left in (70, 82):
        frame = still.copy()
        boxes = [(left, 26, 40, 40), (235-left, 47, 42, 42)]
        for (x, y, w, h), color in zip(boxes, ([245, 35, 18], [20, 246, 25])):
            frame[y:y+h, x:x+w] = color
        views.append(water_view(frame, boxes))
    assert all(v is not None for v in views)
    assert not wave_motion(*views)
    assert sky_drift(*views) == 0
    # Changing the crop cannot create motion by shifting the compared rows.
    trio = [(x, 64, 36, 28) for x in (15, 95, 172)]
    lower = water_view(still, trio)
    assert lower is not None and len(lower[3]) < len(views[0][3])
    assert not wave_motion(views[0], lower)
    assert sky_drift(views[0], lower) == 0
    chain = [(x, 68, 18, 18) for x in range(15, 235, 40)]
    band = water_view(still, chain)
    assert band is not None and not wave_motion(views[0], band)
    assert water_view(still, chain + [(235, 68, 18, 18)]) is None
    for y in (35, 90):
        assert water_view(still, [(x, y, w, h) for x, _, w, h in trio]) is None
    assert water_view(still, [(0, 20, 140, 70)]) is None
    assert water_view(still, [(10, 20, 50, 70), (120, 30, 50, 60)]) is None


def test_ocean_setting_preserves_requested_foreground():
    from src.creation.plan import compile_scene_plan
    from src.procedural.ocean import ocean_view

    for prompt in ("Ocean.", "The sea.", "Ocean waves. Fixed camera."):
        plan = compile_scene_plan(prompt, 2, seed=8)
        assert plan.spec.instance["ocean_view"] and not plan.spec.scene_layers
    actor = compile_scene_plan("A red ball moves right in the ocean.", 2, seed=8)
    assert actor.spec.scene_layers and actor.spec.instance["ocean_view"]
    fish = compile_scene_plan("A fish jumping in the ocean.", 2, seed=8)
    assert fish.spec.scene_layers and not fish.spec.instance.get("ocean_view")
    first = ocean_view(256, 144, 8, 0)
    assert np.array_equal(first, ocean_view(256, 144, 8, 0))
    assert not np.array_equal(first, ocean_view(256, 144, 42, 0))


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fault", ["none", "frozen", "interruption", "flicker", "flat", "sky_drift"])
def test_ocean_requires_coherent_surface_motion_and_stable_sky(tmp_path, fault):
    # Independent synthetic wave field and sky, with no renderer inputs.
    y, x = np.mgrid[:144, :256]
    frames = []
    rng = np.random.default_rng(524)
    for i in range(48):
        time = 0 if fault == "frozen" else 18 if fault == "interruption" and 18 <= i < 30 else i
        sun = 70 + (2*i if fault == "sky_drift" else 0)
        sky = 175 + 50*np.exp(-((x-sun)/30)**2)
        phase = rng.uniform(0, 2*np.pi) if fault == "flicker" else time*.25
        ripple = 22*np.sin(.15*x + .9*y + phase)
        if fault == "flat":
            ripple = np.full_like(ripple, 12*np.sin(phase))
        frame = np.where((y < 54)[..., None], sky[..., None] + [0, 10, 25],
                         ripple[..., None] + [35, 100, 145])
        frames.append(frame.astype(np.uint8))
    path = tmp_path / "sea.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "256x144", "-framerate", "24", "-i", "-", "-f", "lavfi", "-i",
                    "anullsrc=r=44100:cl=mono", "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(path)], input=np.asarray(frames).tobytes(), check=True)
    report = verify_output(path, "Ocean. Fixed camera.", 2)
    assert report["checks"]["ocean"]["status"] == ("pass" if fault in ("none", "sky_drift") else "fail"), report
    if fault == "sky_drift":
        assert report["checks"]["fixed_background"]["status"] == "fail"
    assert report["status"] == ("pass" if fault == "none" else "fail")


def test_starfield_pan_rejects_ambiguous_or_local_motion():
    from src.analysis.starfield import star_pan_offset

    rng = np.random.default_rng(52)
    stars = np.zeros((144, 256), bool)
    stars[rng.integers(5, 139, 100), rng.integers(40, 216, 100)] = True
    assert star_pan_offset(stars, np.roll(stars, -26, axis=1)) == pytest.approx(26/256, abs=.004)
    assert star_pan_offset(stars, np.roll(stars, 10, axis=0)) is None
    assert star_pan_offset(stars, stars) == pytest.approx(0, abs=.004)
    stars[55:, :] = False
    assert star_pan_offset(stars, np.roll(stars, -26, axis=1)) is None
    stars[5::12, 5::12] = True
    assert star_pan_offset(stars, np.roll(stars, 12, axis=1)) is None


def test_starfield_excludes_tracked_foreground_and_requires_visible_sky():
    from src.analysis.starfield import star_centers

    frame = np.full((144, 256, 3), 8, np.uint8)
    for y in range(12, 144, 24):
        for x in range(12, 256, 32):
            frame[y-1:y+2, x-1:x+2] = 65
            frame[y, x] = 140 if x < 128 else 200
    frame[36:108, 92:164] = 210
    assert star_centers(frame) is None
    marks = star_centers(frame, boxes=[(46, 18, 36, 36)], sample_step=2)
    assert marks is not None and not marks[36:108, 92:164].any()
    assert star_centers(frame, boxes=[(0, 0, 130, 144)]) is None


@pytest.mark.parametrize("prompt", ["Outer space.", "A starfield.", "Space."])
def test_starfield_has_no_spurious_foreground_and_replays_seed(prompt):
    from src.creation.plan import compile_scene_plan
    from src.procedural.renderer import render_frame
    from src.analysis.starfield import star_centers

    shot = compile_scene_plan(prompt, 1, config={"render": {"engine": "procedural"}}, seed=42)
    assert shot.spec.setting == "space" and not shot.spec.scene_layers
    first, repeat, other = [render_frame(shot.spec, 0, 256, 144, seed=s) for s in (42, 42, 7)]
    assert star_centers(first) is not None
    assert np.array_equal(first, repeat)
    assert not np.array_equal(first, other)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("domain", ["semantic", "interpretation"])
def test_decoded_starfield_alias_preserves_independent_motion(tmp_path, domain):
    cfg = {"generation_mode": "production", "render": {"engine": "procedural"},
           "output": {"dir": str(tmp_path), "width": 320, "height": 192, "fps": 24},
           "registry_mappings": [dict(domain=domain, target="setting", key="deep orbit",
                                      name="Deep Orbit", value="space")]}
    gen = ProceduralVideoGenerator(config=cfg)
    literal = gen.prepare("Space.", 1, seed=42)
    assert literal.spec.setting == "space"
    assert not any("ambiguous" in w for w in literal.warnings)
    prompt = "A red ball moves right in Deep Orbit. Fixed camera."
    plan = gen.prepare(prompt, 1, seed=42)
    assert plan.spec.setting == "space"
    assert len(plan.spec.scene_layers) == 1
    path = generate_full_video(prompt, 1, generator=gen, config=cfg, output_path=tmp_path / "stars.mp4")
    report = gen.last_verification
    assert report["status"] == "pass", report
    assert report["checks"]["starfield"]["observed"] >= .9
    assert report["checks"]["ball_hue_shape"]["observed"] == 24
    assert verify_output(path, "Snow.", 1)["status"] == "fail"
    assert verify_output(path, "Space and rain.", 1)["status"] == "unsupported"


@pytest.mark.parametrize("mode", ["steady", "flicker", "cluster", "dropout", "boundary", "blank"])
def test_starfield_requires_distributed_persistent_lights_in_each_window(tmp_path, mode):
    # Independent synthetic point sources with no access to rendering code.
    rng = np.random.default_rng(123)
    frames = []
    for i in range(48):
        if i == 0 or mode == "flicker":
            field = np.full((144, 256, 3), 8, dtype=np.uint8)
            limit = (65, 120) if mode == "cluster" else (140, 252)
            for y, x in rng.integers(5, limit, size=(70, 2)):
                field[y-1:y+2, x-1:x+2] = 65
                field[y, x] = rng.integers(120, 250)
        missing = mode == "blank" or (mode == "dropout" and i >= 24) or (mode == "boundary" and 18 <= i < 30)
        frames.append(np.zeros_like(field) if missing else field)
    path = tmp_path / "lights.mp4"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "256x144", "-framerate", "24", "-i", "-", "-f", "lavfi", "-i",
                    "anullsrc=r=44100:cl=mono", "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(path)], input=np.asarray(frames).tobytes(), check=True)
    report = verify_output(path, "Space.", 2)
    assert report["checks"]["starfield"]["status"] == ("pass" if mode == "steady" else "fail"), report


def test_discovery_does_not_verify_or_promote(tmp_path, monkeypatch):
    from src.analysis import verification
    # This is a routing test. It must also run in a Python-only installation.
    monkeypatch.setattr("src.pipeline._add_audio", lambda path, *a, **kw: path)
    monkeypatch.setattr(verification, "verify_render", lambda *a: pytest.fail("verified discovery"))
    config = {"generation_mode": "discovery", "output": {"dir": str(tmp_path), "width": 128,
                                                          "height": 96, "fps": 12}}
    gen = ProceduralVideoGenerator(config=config)
    generate_full_video("A solid blue frame.", 1, generator=gen, config=config, output_path=tmp_path / "d.mp4")
    assert gen.last_verification is None
