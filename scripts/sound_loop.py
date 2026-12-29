#!/usr/bin/env python3
"""
Sound-only workflow: no video create/render.

Sounds live on their own spectrum, same idea as color:
  frame  — pair two registry instants and hold them still (static_sound growth)
  window — rematch 3–4 sounds over ~1s (dynamic blends of those instants)

Each cycle picks a new pairing from primitives + discoveries, not a mood catalog.

Usage:
  python scripts/sound_loop.py
  python scripts/sound_loop.py --api-base https://motion.productions
  SOUND_LOOP_DELAY_SECONDS=20 python scripts/sound_loop.py
"""
import argparse
import logging
import os
import random
import time

logger = logging.getLogger(__name__)

DEFAULT_DELAY_SECONDS = 15
DEFAULT_DURATION_SECONDS = 2.5
SOUND_LOOP_FPS = 24
# Share of cycles that survey unseen sound.L1 (v2) cells instead of pairing v1 primitives; cells per survey clip.
DEFAULT_V2_SURVEY_RATE = 0.5
DEFAULT_V2_CELLS_PER_CLIP = 8


def _v2_survey_rate() -> float:
    try:
        return max(0.0, min(1.0, float(os.environ.get("SOUND_V2_SURVEY_RATE", DEFAULT_V2_SURVEY_RATE))))
    except ValueError:
        return DEFAULT_V2_SURVEY_RATE


def _pick_audio_params(knowledge: dict) -> tuple[str, str, str]:
    """Pick mood, tempo, presence: prefer learned_audio when available, else full AUDIO_ORIGINS."""
    learned = knowledge.get("learned_audio") or []
    if learned and isinstance(learned, list):
        entry = random.choice(learned)
        if isinstance(entry, dict):
            mood = entry.get("mood") or entry.get("output", {}).get("mood", "neutral")
            tempo = entry.get("tempo") or entry.get("output", {}).get("tempo", "medium")
            presence = entry.get("presence") or entry.get("output", {}).get("presence", "ambient")
            return (str(mood), str(tempo), str(presence))
    try:
        from src.knowledge.origins import AUDIO_ORIGINS
        mood = random.choice(list(AUDIO_ORIGINS.get("mood") or ["neutral"]))
        tempo = random.choice(list(AUDIO_ORIGINS.get("tempo") or ["medium"]))
        presence = random.choice(list(AUDIO_ORIGINS.get("presence") or ["ambient"]))
        return (mood, tempo, presence)
    except Exception:
        from src.procedural.data.keywords import (
            KEYWORD_TO_AUDIO_MOOD,
            KEYWORD_TO_AUDIO_TEMPO,
            KEYWORD_TO_AUDIO_PRESENCE,
        )
        mood = random.choice(list(KEYWORD_TO_AUDIO_MOOD.values()))
        tempo = random.choice(list(KEYWORD_TO_AUDIO_TEMPO.values()))
        presence = random.choice(list(KEYWORD_TO_AUDIO_PRESENCE.values()))
        return (mood, tempo, presence)


def _fresh_audio_seed(cycle: int) -> int:
    """Entropy-backed seed so the same pairing never renders the same waveform twice."""
    from src.random_utils import fresh_seed

    return fresh_seed("sound_loop", cycle)


def _pick_target_primitive(api_base: str) -> str | None:
    """Prefer missing sound origins from mission, then coverage gaps."""
    from src.knowledge.mission_targets import pick_target_sound_origin

    targeted = pick_target_sound_origin(api_base)
    if targeted:
        return targeted
    from src.knowledge.blend_depth import SOUND_ORIGIN_PRIMITIVES

    missing: list[str] = []
    if api_base:
        try:
            from src.api_client import api_get
            cov = api_get(api_base, "/api/registries/coverage") or {}
            missing = list(cov.get("static_sound_primitives_missing") or [])
        except Exception:
            missing = []
    underused = ["rustle", "click", "whoosh", "drip", "hiss", "hum", "thump"]
    pool = [p for p in underused if p in (missing or underused)]
    if missing:
        pool = [p for p in missing if p != "silence"] or underused
    if not pool:
        pool = [p for p in SOUND_ORIGIN_PRIMITIVES if p != "silence"]
    return random.choice(pool)


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="Sound-only loop (no video; pure sound discovery).")
    parser.add_argument(
        "--api-base",
        default=os.environ.get("API_BASE", "https://motion.productions"),
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=None,
        help="Seconds between cycles (env SOUND_LOOP_DELAY_SECONDS)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="Audio duration per cycle in seconds (env SOUND_LOOP_DURATION_SECONDS)",
    )
    parser.add_argument("--health-port", type=int, default=None, help="Port for health HTTP server (0=disabled); env HEALTH_PORT")
    args = parser.parse_args()
    delay = (
        args.delay
        if args.delay is not None
        else float(os.environ.get("SOUND_LOOP_DELAY_SECONDS", DEFAULT_DELAY_SECONDS))
    )
    duration = (
        args.duration
        if args.duration is not None
        else float(os.environ.get("SOUND_LOOP_DURATION_SECONDS", DEFAULT_DURATION_SECONDS))
    )

    from src.api_client import APIError
    from src.config import load_config, get_output_dir
    from src.audio import generate_audio_only
    from src.knowledge.extractor_per_instance import read_audio_segments_only
    from src.knowledge.growth_per_instance import grow_static_sound_from_audio_segments
    from src.knowledge.remote_sync import post_static_discoveries
    from src.knowledge.lookup import get_knowledge_for_creation
    from src.workflow_utils import setup_graceful_shutdown, start_health_server, request_shutdown

    setup_graceful_shutdown()
    health_port = args.health_port if args.health_port is not None else int(os.environ.get("HEALTH_PORT", "0"))
    if health_port > 0:
        start_health_server(health_port)

    api_base = args.api_base.rstrip("/") if args.api_base else ""
    config = load_config()
    out_dir = get_output_dir(config)
    out_dir.mkdir(parents=True, exist_ok=True)

    print("Sound-only worker started (no create/render)")
    print(f"API: {api_base or '(none — local only)'}")
    print(f"Delay: {delay}s, duration: {duration}s per cycle\n")

    cycle = 0
    while True:
        if request_shutdown():
            print("Shutdown requested, exiting")
            break
        cycle += 1
        if api_base:
            # Pacing: stay on this container's share of the daily D1 write allowance (sleeps in short chunks; WRITE_PACING=0 disables)
            from src.knowledge.write_budget import wait_for_pace
            if wait_for_pace(request_shutdown) > 0 and request_shutdown():
                print("Shutdown requested, exiting")
                break
        if api_base:
            # Novel cells are buffered locally and posted in small capped batches on SOUND/DISCOVERY_FLUSH_INTERVAL_S,
            # only while the shared daily D1 write budget allows; synthesis + the local registry never stop.
            try:
                from src.knowledge.write_buffers import flush_all, idle_when_exhausted
                flush_all(api_base)
                idle = idle_when_exhausted()
                if idle > 0:
                    logger.info("D1 write budget used up / backing off: sleeping %.0fs", idle)
                    time.sleep(idle)
            except Exception as e:
                logger.debug("write buffer flush skipped: %s", e)
        wav_path = out_dir / f"sound_loop_{cycle}.wav"
        try:
            knowledge = {}
            if api_base:
                try:
                    knowledge = get_knowledge_for_creation(config, api_base=api_base)
                except APIError as e:
                    logger.warning("Knowledge fetch failed (status=%s): %s — using empty", e.status_code, e)
                except Exception as e:
                    logger.warning("Knowledge fetch failed: %s — using empty", e)

            mood, tempo, presence = _pick_audio_params(knowledge)
            pairing_kind = "window" if random.random() < 0.4 else "frame"
            pair_count = 4 if pairing_kind == "window" else 2
            clip_duration = duration if pairing_kind == "frame" else max(duration, 4.0)

            from src.audio.pairing import sample_sound_pairing, sound_label
            pairing = sample_sound_pairing(
                knowledge,
                prompt="",
                pair_count=pair_count,
                seed=cycle * 7919 + 13,
            )
            labels = [sound_label(e) for e in pairing if sound_label(e)]
            if pairing_kind == "window":
                source_prompt = (
                    f"dynamic sound pairing of {labels[0]} with {labels[1]}"
                    if len(labels) >= 2
                    else "sound_loop window pairing"
                )
            else:
                source_prompt = (
                    f"static sound pairing of {labels[0]} with {labels[1]}"
                    if len(labels) >= 2
                    else "sound_loop frame pairing"
                )
            target_primitive = labels[0] if labels else _pick_target_primitive(api_base)

            # Sound v2 survey: aim this clip at unseen sound.L1 cells. The registry still only records what the
            # extractor measures from the decoded WAV; the synth just aims (closed loop, deterministic by seed).
            v2_cells: list[int] = []
            feedback_target = None
            if random.random() < _v2_survey_rate():
                try:
                    from src.knowledge.mission_targets import fetch_mission, pick_target_sound_v2_cells

                    mission = fetch_mission(api_base) if api_base else None
                    per_clip = max(1, min(DEFAULT_V2_CELLS_PER_CLIP, int(duration * SOUND_LOOP_FPS) // 2))
                    v2_cells = pick_target_sound_v2_cells(per_clip, config=config, mission=mission)
                    from src.knowledge import feedback
                    v2_cells, feedback_target = feedback.sound_targets(v2_cells, per_clip, config)
                except Exception as e:
                    logger.warning("v2 cell pick failed: %s", e)
                    v2_cells = []
            if v2_cells:
                pairing, labels, pairing_kind, clip_duration = [], [], "frame", duration
                source_prompt = f"sound v2 cell survey ({len(v2_cells)} cells)"

            generate_audio_only(
                clip_duration,
                wav_path,
                mood=mood,
                tempo=tempo,
                presence=presence,
                target_primitive=target_primitive,
                pure_sounds=pairing or None,
                pairing_kind=pairing_kind,
                seed=_fresh_audio_seed(cycle),
                target_v2_cells=v2_cells or None,
            )
            if v2_cells:
                from src.knowledge.sound_v2 import note_attempts

                note_attempts(v2_cells, config)
            segments = read_audio_segments_only(
                wav_path,
                fps=SOUND_LOOP_FPS,
                duration_seconds=clip_duration,
            )
            if feedback_target is not None:
                feedback.sound_result(feedback_target, segments)
            added, novel_list = grow_static_sound_from_audio_segments(
                segments,
                prompt=source_prompt,
                config=config,
                collect_novel_for_sync=bool(api_base),
                v2_targets=v2_cells or None,
            )
            count = added.get("static_sound", 0) + added.get("sound_v2", 0)
            # When decoded audio yields no novel keys, still grow from spec (same as video path).
            # Try a few amplitude jitters so we do not stall on a saturated local mesh.
            if count == 0 and not v2_cells:
                from types import SimpleNamespace
                from src.knowledge.growth_per_instance import (
                    derive_static_sound_from_spec,
                    ensure_static_sound_in_registry,
                )
                prefer: list[str] = [target_primitive] if target_primitive else []
                spec = SimpleNamespace(
                    audio_mood=mood,
                    audio_tempo=tempo,
                    audio_presence=presence,
                )
                out_novel: list = []
                for _ in range(5):
                    spec_sound = derive_static_sound_from_spec(spec, prefer_primitives=prefer or None)
                    if spec_sound and ensure_static_sound_in_registry(
                        spec_sound,
                        source_prompt=source_prompt,
                        config=config,
                        out_novel=out_novel if api_base else None,
                    ):
                        count += 1
                        if len(out_novel) >= 3:
                            break
                if count:
                    added["static_sound"] = count
                    if out_novel:
                        novel_list = list(novel_list or []) + out_novel
            if api_base and novel_list:
                try:
                    post_static_discoveries(
                        api_base,
                        [],  # no static_colors in sound-only
                        novel_list,
                        job_id=None,
                    )
                except APIError as e:
                    logger.warning("POST discoveries failed (status=%s): %s", e.status_code, e)

            from src.knowledge.loop_authenticity import evaluate_iteration
            authenticity = evaluate_iteration(
                source="sound_pairing",
                prompt=source_prompt,
                recent=[],
                knowledge=knowledge,
                growth_ran=True,
                growth_added=added,
                worker="sound",
            )
            if authenticity["authentic"]:
                logger.info("Authentic sound iteration: novel_rows=%s kind=%s", authenticity["novel_rows"], pairing_kind)
            else:
                logger.warning(
                    "Inauthentic sound iteration: knowledge=%s growth_ran=%s",
                    authenticity["knowledge_used"],
                    authenticity["growth_ran"],
                )
            if count:
                print(
                    f"[{cycle}] sound discovery: +{count} (v2 cells +{added.get('sound_v2', 0)}) "
                    f"(kind={pairing_kind}, pair={'+'.join(labels[:4])}, "
                    f"segments={len(segments)})"
                )
            else:
                print(
                    f"[{cycle}] no new sounds this cycle "
                    f"(segments={len(segments)}, kind={pairing_kind}, pair={'+'.join(labels[:4])})"
                )

        except Exception as e:
            logger.exception("Sound loop cycle error: %s", e)
            print(f"[{cycle}] error: {e}")
        finally:
            from src.media_cleanup import discard_rendered_media, prune_render_scratch
            discard_rendered_media(wav_path)
            prune_render_scratch(out_dir, keep=0)

        time.sleep(delay)


if __name__ == "__main__":
    run()
