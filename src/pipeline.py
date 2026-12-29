"""
Pipeline: one prompt → one full video file. No user-facing "scenes"; output is always a single file.
For long durations we use temporal continuation (generate segments that continue from previous
frames) and concatenate internally, then return one path.
"""
from pathlib import Path
from typing import Any

from .config import load_config, get_output_dir
from .concat import concat_segments
from .prompt import enrich_prompt
from .video_generator.base import VideoGenerator


def _verify_delivery(generator, path, prompt, duration, config, *, segmented=False):
    plan = getattr(generator, "last_plan", None)
    if plan is None or plan.spec.instance.get("generation_mode") != "production":
        return
    from .analysis.verification import verify_render
    # No single plan ID or registry binding covers the assembled timeline.
    generator.last_verification = verify_render(path, None if segmented else plan, prompt, duration)
    if not segmented and not config.get("feedback_probe"):
        from .knowledge.feedback import capture
        capture(prompt, plan, generator.last_verification)


def generate_full_video(
    prompt: str,
    duration_seconds: float,
    *,
    generator: VideoGenerator,
    output_path: Path | None = None,
    style: str | None = None,
    tone: str | None = None,
    seed: int | None = None,
    config: dict[str, Any] | None = None,
) -> Path:
    """
    Generate one full video from one prompt. Returns the path to the single output file.
    - If duration <= model max: one generator call → one file.
    - If duration > model max: generate segments with temporal continuation, concat, return one file.
    """
    if config is None:
        config = load_config()
    out_dir = get_output_dir(config)
    out_dir.mkdir(parents=True, exist_ok=True)

    effective_prompt = enrich_prompt(
        prompt,
        style=style,
        tone=tone,
        duration_seconds=duration_seconds,
        config=config,
    )

    max_clip = generator.max_clip_seconds()
    if duration_seconds <= max_clip:
        # Single clip = full video in one call
        if output_path is None:
            output_path = out_dir / _next_filename(config, "video")
        output_path = Path(output_path)
        if output_path.suffix == "":
            output_path = output_path.with_suffix(".mp4")
        generator.generate_clip(
            effective_prompt,
            output_path,
            duration_seconds,
            seed=seed,
            config=config,
        )
        # Phase 6: mandatory audio (every mp4 has an audio track); use spec.pure_sounds when available
        spec = getattr(generator, "_last_spec", None)
        cut_times = getattr(generator, "_last_cut_times", None) or getattr(spec, "cut_times", None)
        instruction = getattr(generator, "_last_instruction", None)
        output_path = _add_audio(
            output_path, config, prompt, spec=spec, instruction=instruction, cut_times=cut_times
        )
        _verify_delivery(generator, output_path, prompt, duration_seconds, config)
        return output_path

    # Long-form: segments with temporal continuation, then concat
    segment_paths: list[Path] = []
    segment_duration = min(max_clip, duration_seconds)  # could split evenly
    total = 0.0
    index = 0

    import math
    total_segments = max(1, math.ceil(duration_seconds / segment_duration))
    while total < duration_seconds:
        index += 1
        remaining = duration_seconds - total
        seg_dur = min(segment_duration, remaining)
        seg_path = out_dir / f"_seg_{index:04d}.mp4"
        generator.generate_clip(
            effective_prompt,
            seg_path,
            seg_dur,
            seed=seed,
            config=config,
            segment_index=index,
            total_segments=total_segments,
        )
        segment_paths.append(seg_path)
        total += seg_dur

    if output_path is None:
        output_path = out_dir / _next_filename(config, "video")
    output_path = Path(output_path)
    if output_path.suffix == "":
        output_path = output_path.with_suffix(".mp4")

    concat_segments(segment_paths, output_path)

    # Phase 6: mandatory audio (every mp4 has an audio track)
    spec = getattr(generator, "_last_spec", None)
    cut_times = getattr(generator, "_last_cut_times", None) or getattr(spec, "cut_times", None)
    instruction = getattr(generator, "_last_instruction", None)
    output_path = _add_audio(
        output_path, config, effective_prompt, spec=spec, instruction=instruction, cut_times=cut_times
    )

    _verify_delivery(generator, output_path, prompt, duration_seconds, config, segmented=True)
    for p in segment_paths:
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass

    return output_path


def _add_audio(
    output_path: Path,
    config: dict[str, Any],
    prompt: str,
    *,
    instruction: Any = None,
    spec: Any = None,
    cut_times: list[float] | None = None,
) -> Path:
    """Always add procedural audio to the video. When spec.pure_sounds is set, mixes multiple
    pure sounds from the registry; else uses mood, tempo, presence (from instruction or prompt)."""
    import logging
    logger = logging.getLogger(__name__)
    try:
        from .audio import mix_audio_to_video
    except ImportError as e:
        logger.error("Audio requires pydub. pip install pydub — not skipping audio.", exc_info=True)
        raise RuntimeError(
            "Audio is mandatory but pydub could not be imported. Install with: pip install pydub"
        ) from e

    mood = "neutral"
    tempo = "medium"
    presence = "ambient"
    audio_genre = "none"
    audio_vocals = False
    sfx_events = None
    vocal_phrase = None
    pure_sounds = getattr(spec, "pure_sounds", None) if spec else None
    if cut_times is None and spec is not None:
        cut_times = getattr(spec, "cut_times", None)
    if spec is not None and instruction is None and hasattr(spec, "audio_mood"):
        instruction = spec
    if instruction is not None:
        mood = getattr(instruction, "audio_mood", None) or "neutral"
        tempo = getattr(instruction, "audio_tempo", None) or "medium"
        presence = getattr(instruction, "audio_presence", None) or "ambient"
        audio_genre = getattr(instruction, "audio_genre", None) or "none"
        audio_vocals = bool(getattr(instruction, "audio_vocals", False))
        sfx_events = getattr(instruction, "sfx_events", None)
        vocal_phrase = getattr(instruction, "text_overlay", None)
    elif prompt and not pure_sounds:
        try:
            from .interpretation import interpret_user_prompt
            inst = interpret_user_prompt(prompt, default_duration=6)
            mood = getattr(inst, "audio_mood", None) or "neutral"
            tempo = getattr(inst, "audio_tempo", None) or "medium"
            presence = getattr(inst, "audio_presence", None) or "ambient"
            audio_genre = getattr(inst, "audio_genre", None) or "none"
            audio_vocals = bool(getattr(inst, "audio_vocals", False))
            sfx_events = getattr(inst, "sfx_events", None)
            vocal_phrase = getattr(inst, "text_overlay", None)
        except Exception as e:
            logger.debug("Could not interpret prompt for audio params: %s — using defaults", e)
            if any(w in prompt.lower() for w in ("moody", "noir", "dark")):
                mood = "moody"

    if spec is not None:
        sfx_events = getattr(spec, "sfx_events", None) or sfx_events
        audio_genre = getattr(spec, "audio_genre", None) or audio_genre
        audio_vocals = bool(getattr(spec, "audio_vocals", False) or audio_vocals)

    music_sections = getattr(spec, "music_sections", None) if spec is not None else None

    try:
        out = mix_audio_to_video(
            output_path, output_path=output_path,
            mood=mood, tempo=tempo, presence=presence,
            pure_sounds=pure_sounds,
            sound_pairing=getattr(spec, "sound_pairing", None) if spec is not None else None,
            cut_times=cut_times,
            audio_genre=audio_genre,
            audio_vocals=audio_vocals,
            sfx_events=sfx_events,
            vocal_phrase=vocal_phrase,
            music_sections=music_sections,
            script_beats=getattr(spec, "script_beats", None) if spec is not None else None,
            cut_transitions=getattr(spec, "cut_transitions", None) if spec is not None else None,
            seed=getattr(spec, "creation_seed", None) if spec is not None else None,
        )
        out_path = Path(out)
        _verify_audio_track(out_path)
        return out_path
    except Exception as e:
        logger.error(
            "Adding audio to %s failed (mood=%s, tempo=%s, presence=%s): %s",
            output_path, mood, tempo, presence, e,
            exc_info=True,
        )
        raise


def _verify_audio_track(video_path: Path) -> None:
    """Verify the file has at least one audio stream. Raises RuntimeError if not (so we never upload video-only)."""
    import subprocess
    try:
        r = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                "-of", "default=noprint_wrappers=1:nokey=1", str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except FileNotFoundError:
        return  # ffprobe missing; skip check
    if r.returncode != 0:
        raise RuntimeError(f"Video has no audio track or is invalid: ffprobe failed for {video_path}")
    if "audio" not in (r.stdout or ""):
        raise RuntimeError(f"Video has no audio stream: {video_path}. Pipeline must add audio before upload.")


def _next_filename(config: dict[str, Any], default_prefix: str) -> str:
    """Simple next filename: prefix + timestamp to avoid overwrites."""
    from datetime import datetime
    prefix = config.get("output", {}).get("filename_prefix", default_prefix)
    return f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"
