"""Sound v2: widened synth range, peak limiter, closed-loop cell synth (deterministic by seed)."""
from __future__ import annotations

import shutil

import numpy as np
import pytest

from src.audio import sound as S
from src.audio.features import measure_audio_frame
from src.audio.v2_synth import plan_cell, synth_v2_cells
from src.knowledge import keyspace as K

# Cells the synth reaches with 100% of its trial frames (found by calibration; stable by seed).
REACHABLE = [43, 746, 1407, 2015, 2539, 3190, 3938, 4620, 5136, 5656]


def _pcm(seg) -> np.ndarray:
    return np.array(seg.get_array_of_samples(), dtype=np.float64)


def test_amp_to_db_is_monotonic_capped_and_silent_floor():
    xs = [0.0005, 0.001, 0.01, 0.1, 0.3, 0.6, 1.0, 5.0]
    dbs = [S.amp_to_db(x) for x in xs]
    assert dbs[0] == S.SILENT_DB
    assert all(a <= b for a, b in zip(dbs, dbs[1:]))
    assert max(dbs) <= S.PEAK_CEILING_DB + 1e-9


def test_tone_db_range_is_wider_than_the_old_twelve_db_span():
    _, lo = S._tone_to_freq_db("mid", 0.01)
    _, hi = S._tone_to_freq_db("mid", 1.0)
    assert hi - lo > 30.0  # was 12 dB (-30..-18)


def test_pure_sound_mix_tracks_amplitude_and_never_clips():
    def entry(amp):
        return {"amplitude": amp, "tone": "mid", "timbre": "hum", "weight": "medium", "name": "x"}

    quiet = S.generate_audio_from_pure_sounds([entry(0.02)], 1000, seed=3)
    loud = S.generate_audio_from_pure_sounds([entry(0.95)], 1000, seed=3)
    assert loud.dBFS - quiet.dBFS > 20.0  # old mapping: <= 10 dB
    for seg in (quiet, loud):
        assert seg.max_dBFS <= S.PEAK_CEILING_DB + 0.2


def test_limit_peak_only_attenuates_and_is_deterministic():
    from pydub.generators import Sine

    hot = Sine(440).to_audio_segment(duration=500, volume=-0.1)
    out = S.limit_peak(hot)
    assert out.max_dBFS <= S.PEAK_CEILING_DB + 0.2
    assert S.limit_peak(hot).raw_data == out.raw_data
    soft = Sine(440).to_audio_segment(duration=500, volume=-30.0)
    assert S.limit_peak(soft).raw_data == soft.raw_data


def test_synth_is_deterministic_by_seed_and_varies_across_seeds():
    a, pa = synth_v2_cells(REACHABLE[:4], 1000, seed=7)
    b, pb = synth_v2_cells(REACHABLE[:4], 1000, seed=7)
    c, _ = synth_v2_cells(REACHABLE[:4], 1000, seed=8)
    assert a.raw_data == b.raw_data and pa == pb
    assert a.raw_data != c.raw_data


def test_synth_clips_are_one_second_non_clipping_and_cover_all_amp_bins():
    seg, plans = synth_v2_cells(REACHABLE, 3000, seed=1)
    assert len(seg) == 3000 and seg.channels == 1
    pcm = _pcm(seg)
    assert np.abs(pcm).max() <= 32767 * 10 ** (S.PEAK_CEILING_DB / 20.0) + 2
    assert {K.decode_sound_v2_ordinal(p["ordinal"])[0] for p in plans} == {K.decode_sound_v2_ordinal(o)[0] for o in REACHABLE}


def test_closed_loop_frames_measure_into_their_target_cells():
    sr = 44100
    seg, plans = synth_v2_cells(REACHABLE[:6], 2000, seed=2)
    pcm = _pcm(seg).astype(np.float64)
    per = 48 // len(plans)
    hits = total = 0
    for pi, p in enumerate(plans):
        for fi in range(per):
            i = pi * per + fi
            m = measure_audio_frame(pcm[round(i * sr / 24):round((i + 1) * sr / 24)], sr)
            key = K.sound_v2_key(m["amplitude"], m["peak_hz"], m["spectral_flatness"], m["attack_ratio"], m["zcr"])
            hits += int(K.sound_v2_key_to_ordinal(key) == p["ordinal"])
            total += 1
    assert total >= 12
    assert hits / total >= 0.5  # honest closed loop: most frames land in the target cell


def test_survey_distributes_remainder_and_extracts_exact_frames(tmp_path):
    from src.knowledge.extractor_per_instance import _extract_audio_segments

    audio, plans = synth_v2_cells(REACHABLE[:5], 1000, seed=42)
    pcm = _pcm(audio)
    assert len(pcm) == 44100
    wav = tmp_path / "survey.wav"
    audio.export(wav, format="wav").close()
    extracted = _extract_audio_segments(wav, 24, 24)
    assert len(extracted) == 24
    # Five targets receive 5, 5, 5, 5 and 4 frames, including the last four.
    for i, entry in enumerate(extracted):
        frame = pcm[round(i * 44100 / 24):round((i + 1) * 44100 / 24)]
        assert np.any(frame)
        measured = measure_audio_frame(frame, 44100)
        assert entry["amplitude"] == measured["amplitude"]
        assert abs(entry["amplitude"] - plans[i // 5]["amplitude"]) < .001


def test_fractional_frame_rate_keeps_last_survey_frame(tmp_path):
    from src.knowledge.extractor_per_instance import read_audio_segments_only

    fps = 30000 / 1001
    audio, _ = synth_v2_cells(REACHABLE[:4], 1000, fps=fps)
    wav = tmp_path / "fractional.wav"
    audio.export(wav, format="wav").close()
    entries = read_audio_segments_only(wav, fps=fps, duration_seconds=1)
    assert len(entries) == 30
    tail = _pcm(audio)[round(29 * 44100 / fps):]
    assert entries[-1]["amplitude"] == measure_audio_frame(tail, 44100)["amplitude"] > 0


def test_high_pitch_with_slow_zero_crossings_survives_frame_measurement():
    key = "s2.08-4-0-1-0"
    segment, plans = synth_v2_cells([K.sound_v2_key_to_ordinal(key)], 1000, seed=42)
    assert plans[0]["expected_hit_rate"] == 1
    pcm = _pcm(segment)
    for i in range(24):
        m = measure_audio_frame(pcm[round(i * 44100 / 24):round((i + 1) * 44100 / 24)], 44100)
        assert K.sound_v2_key(m["amplitude"], m["peak_hz"], m["spectral_flatness"], m["attack_ratio"], m["zcr"]) == key


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="requires mux tools")
@pytest.mark.parametrize("fps,key", [
    (24, "s2.08-3-0-1-1"), (30, "s2.08-6-0-1-2"), (48, "s2.08-6-0-1-3"), (60, "s2.08-7-0-1-3"),
    (30, "s2.08-6-0-3-2"), (30, "s2.08-7-0-3-3"), (60, "s2.08-4-0-3-0"),
    (12, "s2.08-4-1-1-3"), (24, "s2.08-5-3-1-2"), (60, "s2.08-4-2-1-3"),
    (48, "s2.08-4-3-0-1"), (60, "s2.08-3-3-0-1"), (60, "s2.08-4-3-0-1"),
    (60, "s2.08-3-1-1-1"), (60, "s2.08-6-3-1-3")])
def test_whole_cycle_tones_survive_aac_and_discovery(tmp_path, fps, key):
    from src.knowledge.extractor_per_instance import read_audio_segments_only
    from src.pipeline import generate_full_video
    from src.procedural.generator import ProceduralVideoGenerator

    config = {"generation_mode": "production", "feedback_probe": True,
              "output": {"dir": str(tmp_path), "width": 160, "height": 96, "fps": fps},
              "render": {"engine": "procedural"},
              "registry_mappings": [dict(domain="sound", name="Silver Bell", key=key)]}
    prompt = "A solid red frame. Sound named Silver Bell."
    generator = ProceduralVideoGenerator(config=config)
    path = generate_full_video(prompt, 2, generator=generator, config=config, seed=8, output_path=tmp_path / "tone.mp4")
    report = generator.last_verification
    assert report["status"] == "pass", report
    frames = read_audio_segments_only(path, fps=fps, duration_seconds=2)
    assert len(frames) == 2*fps
    matches = sum(K.measured_sound_key(frame) == key for frame in frames)
    assert matches > fps
    assert report["checks"]["sound_cell"]["observed"] == round(matches / len(frames), 3)
    assert report["checks"]["sound_window"]["observed"]["matches"] > fps/2


@pytest.mark.parametrize("attack", range(4))
def test_short_gated_frames_keep_the_requested_attack_and_crossing_bins(attack):
    key = f"s2.08-4-0-{attack}-0"
    ordinal = K.sound_v2_key_to_ordinal(key)
    for fps in (48, 56, 59, 60):
        segment, _ = synth_v2_cells([ordinal], 1000, fps=fps, seed=8)
        pcm = _pcm(segment)
        for i in range(fps):
            frame = pcm[round(i*44100/fps):round((i+1)*44100/fps)]
            m = measure_audio_frame(frame, 44100)
            assert K.sound_v2_key(m["amplitude"], m["peak_hz"], m["spectral_flatness"],
                                  m["attack_ratio"], m["zcr"]) == key


@pytest.mark.parametrize("fps", [12, 24, 60])
@pytest.mark.parametrize("flat", [1, 2, 3])
def test_noisy_carriers_are_seeded_and_measured(fps, flat):
    keys = [f"s2.08-4-{flat}-1-1", f"s2.08-5-{flat}-1-3"]
    ordinals = [K.sound_v2_key_to_ordinal(key) for key in keys]
    segment, plans = synth_v2_cells(ordinals, 1000, fps=fps, seed=8)
    assert segment.raw_data == synth_v2_cells(ordinals, 1000, fps=fps, seed=8)[0].raw_data
    assert segment.raw_data != synth_v2_cells(ordinals, 1000, fps=fps, seed=9)[0].raw_data
    assert all(p["noise_ratio"] > 0 for p in plans)
    pcm = _pcm(segment)
    assert segment.max_dBFS <= S.PEAK_CEILING_DB + .01
    hits = [0, 0]
    for i in range(fps):
        source = int(i >= fps//2)
        m = measure_audio_frame(pcm[round(i*44100/fps):round((i+1)*44100/fps)], 44100)
        actual = K.sound_v2_key(m["amplitude"], m["peak_hz"], m["spectral_flatness"], m["attack_ratio"], m["zcr"])
        hits[source] += int(actual == keys[source])
    assert min(hits) > fps/4


def test_plan_cell_reports_expected_hit_rate_honestly():
    p = plan_cell(REACHABLE[0])
    assert 0.0 <= p["expected_hit_rate"] <= 1.0
    assert p["cell_id"] == K.sound_v2_cell_id(REACHABLE[0])


def test_generate_audio_only_target_v2_cells(tmp_path):
    out = S.generate_audio_only(1.0, tmp_path / "a.wav", target_v2_cells=REACHABLE[:3], seed=4)
    assert out.exists() and out.stat().st_size > 1000
