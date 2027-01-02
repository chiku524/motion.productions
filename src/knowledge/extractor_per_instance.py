"""
Per-instance extraction: every frame (static) and every combined-frames window (dynamic).
Used to find new values that do not reside in any registry and add them to the
respective static or dynamic registry.
"""
from io import BytesIO
from pathlib import Path
import subprocess
import wave
from typing import Any, Iterator

import numpy as np

from ..analysis.video_timing import PROBE_FRAMES, inspect_video
from ..analysis.transitions import measure_transition
from ..audio.features import CELL_SAMPLE_RATE, has_cell_signal, measure_audio_frame, to_mono
from .evidence import DECLARED, OBSERVED
from ..analysis.metrics import (
    brightness_and_contrast,
    color_variance,
    dominant_colors,
    frame_difference,
    saturation_and_hue,
    center_of_mass,
    edge_density,
    spatial_variance,
    gradient_strength,
    gradient_direction,
)


def read_video_once(
    video_path: str | Path,
    *,
    max_frames: int | None = None,
    sample_every: int = 1,
) -> tuple[list[np.ndarray], float, int, int, list[dict[str, Any]]]:
    """
    Read video once and return frames + metadata + per-frame audio segments.
    Use this when both static and dynamic extraction are needed to avoid double decoding.
    Returns: (frames, fps, width, height, audio_segments)
    """
    return _sampled_video(video_path, max_frames=max_frames, sample_every=sample_every)[:5]


def _sampled_video(video_path, *, max_frames, sample_every):
    frames, fps, width, height, count = _decode_frames(
        video_path, max_frames=max_frames, sample_every=sample_every, validate_clock=True
    )
    audio = _extract_audio_segments(video_path, fps, count, sample_every=sample_every)
    return frames, fps, width, height, audio, count


def _read_frames(
    video_path: str | Path,
    *,
    max_frames: int | None = None,
    sample_every: int = 1,
) -> tuple[list[np.ndarray], float, int, int]:
    """Read frames and return (frames_list, fps, width, height)."""
    return _decode_frames(video_path, max_frames=max_frames, sample_every=sample_every)[:4]


def _decode_frames(video_path, *, max_frames, sample_every, validate_clock=False):
    """Keep the decoded source length, including a partial final sampling interval."""
    if sample_every < 1:
        raise ValueError("sample_every must be positive")
    path = Path(video_path)
    if not path.exists():
        raise FileNotFoundError(f"Video not found: {path}")
    try:
        import imageio
    except ImportError:
        raise ImportError("extract_from_video needs imageio. pip install imageio imageio-ffmpeg") from None

    timed = validate_clock and path.suffix.lower() in (".mp4", ".mov", ".m4v")
    if timed:
        # Probe before opening the decoder so unsupported display transforms
        # never supply frames. Bound the first read even on long imports.
        limit = PROBE_FRAMES
        prefix = max_frames is not None and 0 < max_frames * sample_every <= limit
        if prefix:
            limit = max_frames * sample_every
        clock = inspect_video(path, limit, prefix=prefix)
    options = {"format": "FFMPEG", "input_params": ["-xerror"],
               "output_params": ["-map", "0:v:0", "-fps_mode", "passthrough"]} if timed else {}
    reader = imageio.get_reader(str(path), **options)
    try:
        meta = reader.get_meta_data()
    except Exception:
        meta = {}
    fps = 24.0
    fps_raw = meta.get("fps", 24.0)
    if isinstance(fps_raw, (int, float)) and fps_raw > 0:
        fps = float(fps_raw)
    elif isinstance(fps_raw, dict):
        try:
            num = fps_raw.get("num") or fps_raw.get("numerator", 24)
            den = fps_raw.get("den") or fps_raw.get("denominator", 1)
            fps = float(num) / float(den) if den else 24.0
        except (TypeError, ValueError, ZeroDivisionError):
            pass

    frames_list: list = []
    count = 0
    truncated = False
    try:
        for i, fr in enumerate(reader):
            if max_frames is not None and i >= max_frames * sample_every:
                truncated = True
                break
            count = i + 1
            if i % sample_every == 0:
                frames_list.append(fr)
    finally:
        reader.close()

    if not frames_list:
        raise ValueError(f"No frames could be read from {path}")

    if timed:
        if count > limit:
            clock = inspect_video(path, count, prefix=truncated)
        if clock.packets != count or not clock.continuous or (clock.read_ahead and not truncated):
            raise ValueError("Irregular video timing prevents synchronized discovery")
        fps = clock.rate
    frames = [np.asarray(f) for f in frames_list]
    if frames[0].ndim == 2:
        frames = [np.stack([f, f, f], axis=-1) for f in frames]
    elif frames[0].shape[-1] == 4:
        frames = [f[:, :, :3].copy() for f in frames]

    h, w = frames[0].shape[:2]
    return frames, fps, w, h, count


def _frame_cells(samples, channels, rate, mono_features):
    """Keep v1 downmix metadata separate from evidence on each delivered channel."""
    from .keyspace import sound_v2_key

    observations = []
    for index, pcm in enumerate(samples.reshape(-1, channels).T):
        if not has_cell_signal(pcm):
            continue
        features = mono_features if channels == 1 else measure_audio_frame(pcm, rate)
        key = sound_v2_key(features["amplitude"], features["peak_hz"], features["spectral_flatness"],
                           features["attack_ratio"], features["zcr"])
        if channels == 1:
            return {"v2_key": key, "evidence_tier": OBSERVED}
        observations.append({"channel": index, "v2_key": key, "evidence_tier": OBSERVED,
                             "amplitude": features["amplitude"], "peak_hz": features["peak_hz"]})
    # Never fall back to re-binning the downmix, even when all channels were silent.
    return {"v2_eligible": False, "v2_channels": observations}


def _discovery_pcm(path, duration):
    """Decode the first audio stream on the same sample clock as delivery checks."""
    from pydub import AudioSegment
    import imageio_ffmpeg

    # Native survey WAVs already have the right format. Avoid a process per loop.
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as wav:
                if wav.getframerate() == CELL_SAMPLE_RATE and wav.getsampwidth() == 2:
                    return AudioSegment(wav.readframes(round(duration * CELL_SAMPLE_RATE)),
                                        sample_width=2, frame_rate=CELL_SAMPLE_RATE, channels=wav.getnchannels())
        except (wave.Error, EOFError):
            pass  # Older Python versions cannot read extensible WAV headers.
    from ..audio.timing import inspect_audio
    if not inspect_audio(path, duration).continuous:
        raise ValueError("discontinuous audio cannot supply frame-level evidence")
    # WAV retains the channel count. first_pts inserts
    # leading silence for a delayed stream instead of shifting its observations.
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error", "-xerror",
               "-i", str(path), "-map", "0:a:0", "-t", str(duration),
               "-af", f"aresample={CELL_SAMPLE_RATE}:first_pts=0", "-c:a", "pcm_s16le", "-f", "wav", "-"]
    decoded = subprocess.run(command, capture_output=True, timeout=30, check=True)
    return AudioSegment.from_wav(BytesIO(decoded.stdout))


def _extract_audio_segments(
    video_path: str | Path,
    fps: float,
    num_frames: int,
    *,
    sample_every: int = 1,
) -> list[dict[str, Any]]:
    """
    Extract pure sound per frame: any form of noise within a single instant (one frame).
    One frame = one instant in time (e.g. 1/24 s at 24 fps), not a 1-second window.
    Returns one dict per frame: {"amplitude", "weight", "tone", "timbre"}.
    Returns [] on failure or if no audio (so callers get empty sound for each frame).
    """
    if fps <= 0 or num_frames <= 0:
        return []
    path = Path(video_path)
    if not path.exists():
        return []
    try:
        audio = _discovery_pcm(path, num_frames / fps)
    except Exception:
        return []
    if audio.frame_count() == 0:
        return []
    out: list[dict[str, Any]] = []
    # Millisecond slicing can shift an attack by dozens of samples.
    for i in range(0, num_frames, sample_every):
        start = round(i * audio.frame_rate / fps)
        end = round((i + 1) * audio.frame_rate / fps)
        if start >= audio.frame_count():
            out.append({})
            continue
        segment = audio.get_sample_slice(start, end)
        samples = np.array(segment.get_array_of_samples())
        if len(samples) == 0:
            out.append({"amplitude": 0.0, "weight": 0.0, "tone": "silent", "timbre": "silent"})
            continue
        # One shared measurement (also used by the sound v2 synth to aim at a cell): RMS amplitude, peak_hz,
        # spectral flatness, attack ratio, zcr. Stereo is mixed down; the FFT axis uses the real chunk length.
        mono = to_mono(samples, segment.channels)
        m = measure_audio_frame(mono, segment.frame_rate)
        amplitude = m["amplitude"]
        weight = amplitude
        tone = "silent" if amplitude < 0.01 else "mid"
        peak_hz = m["peak_hz"]
        spectral_flatness = m["spectral_flatness"]
        attack_ratio = m["attack_ratio"]
        zcr = m["zcr"]
        if peak_hz > 0:
            tone = "low" if peak_hz < 200 else ("mid" if peak_hz < 2000 else "high")
        from .blend_depth import classify_sound_primitive
        primitive = classify_sound_primitive(
            amplitude, tone,
            spectral_flatness=spectral_flatness,
            attack_ratio=attack_ratio,
            zcr=zcr,
        )
        out.append({
            "amplitude": amplitude,
            "weight": weight,
            "tone": tone,
            "timbre": primitive,
            "primitive": primitive,
            "spectral_flatness": round(spectral_flatness, 3),
            "attack_ratio": round(attack_ratio, 3),
            "zcr": round(zcr, 3),
            "peak_hz": round(peak_hz, 1),
            **_frame_cells(samples, segment.channels, segment.frame_rate, m),
        })
    return out


def read_audio_segments_only(
    audio_path: str | Path,
    fps: float = 24.0,
    duration_seconds: float | None = None,
    num_frames: int | None = None,
) -> list[dict[str, Any]]:
    """
    Extract pure sound per frame (one instant per frame) from an audio file (WAV or video).
    Each segment = one frame = one instant of noise (amplitude, tone, timbre). Used by the
    sound-only workflow to build the mesh of per-instant sounds. Either duration_seconds
    or num_frames must be provided.
    """
    if duration_seconds is not None:
        num_frames = round(duration_seconds * fps)
    if num_frames is None or num_frames <= 0:
        return []
    return _extract_audio_segments(audio_path, fps, num_frames)


def _extract_static_from_preloaded(
    frames: list[np.ndarray],
    fps: float,
    audio_segments: list[dict[str, Any]],
    *,
    sample_every: int = 1,
) -> Iterator[dict[str, Any]]:
    """Yield one static instance per frame from pre-loaded frames and audio. Internal use."""
    for i, fr in enumerate(frames):
        bc = brightness_and_contrast(fr)
        sh = saturation_and_hue(fr)
        dom = dominant_colors(fr, n=1)
        dominant_rgb = dom[0] if dom else (0.0, 0.0, 0.0)
        sound = audio_segments[i] if i < len(audio_segments) else {}
        brightness_val = bc["brightness"]
        sat_val = sh["saturation"]
        yield {
            "frame_index": i * sample_every,
            "time_seconds": i * sample_every / fps if fps > 0 else 0.0,
            "color": {
                "r": float(dominant_rgb[0]),
                "g": float(dominant_rgb[1]),
                "b": float(dominant_rgb[2]),
                "brightness": brightness_val,
                "luminance": brightness_val,  # same as brightness (Y); explicit for coverage
                "contrast": bc["contrast"],
                "saturation": sat_val,
                "chroma": sat_val,  # chroma proxy; explicit for coverage
                "hue": sh["hue"],
                "color_variance": float(color_variance(fr)),
                "opacity": 1.0,  # we decode RGB only; set 1.0 (alpha would go here if RGBA)
            },
            "sound": sound,
        }


def extract_static_per_frame(
    video_path: str | Path,
    *,
    max_frames: int | None = None,
    sample_every: int = 1,
) -> Iterator[dict[str, Any]]:
    """
    Yield one static instance per frame. Each instance contains COLOR and SOUND.
    Uses read_video_once internally. For unified extraction, prefer read_video_once + _extract_static_from_preloaded.
    """
    frames, fps, _, _, audio_segments = read_video_once(
        video_path, max_frames=max_frames, sample_every=sample_every
    )
    yield from _extract_static_from_preloaded(frames, fps, audio_segments, sample_every=sample_every)


def _derive_audio_semantic_from_segments(
    audio_segments: list[dict[str, Any]],
    start_i: int,
    end_i: int,
) -> dict[str, Any]:
    """Infer audio_semantic (role, mood, tempo) from per-frame audio segments in the window."""
    segs = audio_segments[start_i:end_i]
    if not segs or len(segs) != end_i - start_i or not all(segs):
        return {}
    # A downmix cancels opposite signals and attenuates isolated speakers.
    # Use one RMS value per sampled instant, independent of channel count.
    amps = [max((float(c.get("amplitude") or c.get("weight") or 0)
                 for c in frame.get("v2_channels", (frame,))), default=0.) for frame in segs]
    mean_amp = sum(amps) / len(amps)
    amp_std = (sum((a - mean_amp) ** 2 for a in amps) / len(amps)) ** 0.5 if len(amps) > 1 else 0
    if max(amps) <= 1 / 32768:
        role, presence = "ambient", "silence"
    elif mean_amp > 0.3:
        role, presence = "music", "full"
    else:
        role, presence = "ambient", "ambient"
    tempo = "medium" if amp_std > 0.05 else "slow"
    mood = "calm" if mean_amp < 0.1 else ("energetic" if mean_amp > 0.4 else "neutral")
    return {"role": role, "type": role, "mood": mood, "tempo": tempo, "presence": presence}


def measure_transition_duration(frames: list[np.ndarray], boundary: int, fps: float) -> float | None:
    """Return zero for an observed cut and None when no event can be established."""
    return measure_transition(frames, boundary, fps).get("duration_seconds")


def measure_depth_proxy(grid_motion: list[np.ndarray]) -> dict[str, Any] | None:
    """
    Depth proxy from motion parallax: how differently the 3x3 image regions move over the window (near things
    move more than far things). Returns {parallax_strength, layer_count, proxy} or None without motion data.
    This is a measured proxy, not true depth.
    """
    if not grid_motion:
        return None
    g = np.mean(np.stack(grid_motion), axis=0).ravel()  # mean motion per region
    top = float(g.max())
    if top < 0.5:
        return {"parallax_strength": 0.0, "layer_count": 1, "proxy": "motion_parallax_grid"}
    spread = float(np.std(g) / (np.mean(g) + 1e-9))
    strength = round(min(1.0, spread) * 10) / 10  # 0.1 steps keep the key space small
    levels = {int(v) for v in np.floor(g / top * 3.999)}  # 4 relative motion levels
    return {"parallax_strength": float(strength), "layer_count": int(max(1, len(levels))), "proxy": "motion_parallax_grid"}


def _extract_dynamic_from_preloaded(
    frames: list[np.ndarray],
    fps: float,
    width: int,
    height: int,
    *,
    window_seconds: float = 1.0,
    audio_segments: list[dict[str, Any]] | None = None,
    sample_every: int = 1,
    source_count: int | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield one dynamic instance per window from pre-loaded frames. Internal use."""
    if not frames or fps <= 0:
        return
    n = len(frames)
    total = source_count if source_count is not None else n * sample_every
    frames_per_window = max(1, int(round(window_seconds * fps)))
    # Partition the source timeline first. Rounding a sampled rate such as
    # 25/2 down to 12 samples per window would drift by one frame per second.
    for w, start in enumerate(range(0, total, frames_per_window)):
        end = min(start + frames_per_window, total)
        start_i = (start + sample_every - 1) // sample_every
        end_i = (end + sample_every - 1) // sample_every
        if start_i == end_i:
            continue
        window_frames = frames[start_i:end_i]

        # Motion over window (level, trend, direction, rhythm)
        per_motion: list[float] = []
        grid_motion: list[np.ndarray] = []
        direction_scores: list[tuple[float, float]] = []
        for j in range(1, len(window_frames)):
            fa = window_frames[j - 1].astype(np.float64)
            fb = window_frames[j].astype(np.float64)
            if fa.shape == fb.shape and fa.ndim >= 2:
                diff = np.abs(fa - fb)
                if diff.ndim == 3:
                    diff = diff.mean(axis=-1)
                per_motion.append(float(diff.mean()))
                h, ww = diff.shape[:2]
                if h >= 3 and ww >= 3:
                    gh, gw = (h // 3) * 3, (ww // 3) * 3
                    grid_motion.append(diff[:gh, :gw].reshape(3, gh // 3, 3, gw // 3).mean(axis=(1, 3)))
                if ww >= 2 and h >= 2:
                    left = float(diff[:, : ww // 2].sum())
                    right = float(diff[:, ww // 2 :].sum())
                    top = float(diff[: h // 2, :].sum())
                    bottom = float(diff[h // 2 :, :].sum())
                    horiz = abs(left - right)
                    vert = abs(top - bottom)
                    direction_scores.append((horiz, vert))
            else:
                per_motion.append(frame_difference(window_frames[j - 1], window_frames[j]))
        motion_level = sum(per_motion) / len(per_motion) if per_motion else 0.0
        motion_std = float(np.std(per_motion)) if per_motion else 0.0
        if len(per_motion) >= 3:
            first_third = sum(per_motion[: len(per_motion) // 3]) / max(1, len(per_motion) // 3)
            last_third = sum(per_motion[-len(per_motion) // 3 :]) / max(1, len(per_motion) // 3)
            diff = last_third - first_third
            motion_trend = "increasing" if diff > 2.0 else ("decreasing" if diff < -2.0 else "steady")
        else:
            motion_trend = "steady"
        if direction_scores:
            mean_h = sum(s[0] for s in direction_scores) / len(direction_scores)
            mean_v = sum(s[1] for s in direction_scores) / len(direction_scores)
            motion_direction = "horizontal" if mean_h > mean_v * 1.2 else ("vertical" if mean_v > mean_h * 1.2 else "neutral")
        else:
            motion_direction = "neutral"
        motion_rhythm = "pulsing" if (per_motion and motion_std > max(2.0, motion_level * 0.5)) else "steady"

        mid_idx = len(window_frames) // 2
        mid_fr = window_frames[mid_idx]
        bc = brightness_and_contrast(mid_fr)
        sh = saturation_and_hue(mid_fr)
        cx, cy = center_of_mass(mid_fr)
        edge_den = edge_density(mid_fr)
        spat_var = spatial_variance(mid_fr)
        lum_bal = min(1.0, max(0.0, bc["brightness"] / 255.0))
        grad_str = gradient_strength(mid_fr)
        grad_dir = gradient_direction(mid_fr)
        gradient_type = grad_dir if grad_str > 0.05 else "static"
        if motion_level < 1.0:
            camera_motion = "static"
        elif motion_direction == "horizontal":
            camera_motion = "pan"
        elif motion_direction == "vertical":
            camera_motion = "tilt"
        elif motion_trend == "increasing" and motion_level > 5.0:
            camera_motion = "zoom"
        elif motion_trend == "decreasing" and motion_level > 5.0:
            camera_motion = "zoom_out"
        else:
            camera_motion = "static"

        audio_semantic = {}
        if audio_segments:
            audio_semantic = _derive_audio_semantic_from_segments(audio_segments, start_i, end_i)

        # Temporal blend (strict): mean of per-frame dominant colors in this window.
        # Motion over the window "combines" pixels → this blend can be recorded as new pure (e.g. black+white→grey).
        r_list, g_list, b_list = [], [], []
        for fr in window_frames:
            dom = dominant_colors(fr, n=1)
            if dom:
                r_list.append(float(dom[0][0]))
                g_list.append(float(dom[0][1]))
                b_list.append(float(dom[0][2]))
        if r_list:
            temporal_blend_rgb = (
                sum(r_list) / len(r_list),
                sum(g_list) / len(g_list),
                sum(b_list) / len(b_list),
            )
        else:
            temporal_blend_rgb = None

        transition_dict = measure_transition(frames, start_i, fps / sample_every)
        depth_proxy = measure_depth_proxy(grid_motion)
        # Evidence per category: only what was measured from pixels/samples is observed. Camera is still a
        # guess from frame differences and audio_semantic a guess from loudness, so both stay declared.
        evidence = {
            "camera": DECLARED,
            "audio_semantic": DECLARED,
            "transition": OBSERVED if transition_dict else DECLARED,
            "depth": OBSERVED if depth_proxy else DECLARED,
        }

        yield {
            "window_index": w,
            "temporal_blend_rgb": temporal_blend_rgb,
            "start_seconds": start / fps,
            "end_seconds": end / fps,
            "motion": {
                "level": motion_level,
                "std": motion_std,
                "trend": motion_trend,
                "direction": motion_direction,
                "rhythm": motion_rhythm,
            },
            "time": {"duration": (end - start) / fps, "fps": fps, "rate": fps},
            "gradient": {"gradient_type": gradient_type, "strength": grad_str},
            "camera": {"motion_type": camera_motion, "speed": "medium" if motion_level > 5 else "slow"},
            "lighting": {"brightness": bc["brightness"], "contrast": bc["contrast"], "saturation": sh["saturation"]},
            "composition": {"center_x": cx / width if width else 0.5, "center_y": cy / height if height else 0.5, "luminance_balance": lum_bal},
            "graphics": {"edge_density": edge_den, "spatial_variance": spat_var, "busyness": 0.5 * edge_den + 0.5 * spat_var},
            "audio_semantic": audio_semantic,
            "transition": transition_dict,
            "depth": depth_proxy or {},
            "evidence": evidence,
        }


def extract_dynamic_per_window(
    video_path: str | Path,
    *,
    window_seconds: float = 1.0,
    max_frames: int | None = None,
    sample_every: int = 1,
) -> Iterator[dict[str, Any]]:
    """
    Yield one dynamic instance per window of combined frames (e.g. 1 second).
    For unified extraction, prefer read_video_once + _extract_dynamic_from_preloaded.
    Includes audio_semantic inferred from per-frame audio when available.
    """
    frames, fps, width, height, audio_segments, count = _sampled_video(
        video_path, max_frames=max_frames, sample_every=sample_every
    )
    yield from _extract_dynamic_from_preloaded(
        frames, fps, width, height,
        window_seconds=window_seconds,
        audio_segments=audio_segments, sample_every=sample_every, source_count=count,
    )
