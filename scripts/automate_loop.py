#!/usr/bin/env python3
"""
Self-feeding learning loop: each output triggers the next run.
Always explores a new prompt (abstract color/sound mesh by default).
State is persisted to the API (KV) so it survives restarts.

Usage:
  python scripts/automate_loop.py
  python scripts/automate_loop.py --api-base https://motion.productions
  python scripts/automate_loop.py --delay 30   # wait 30s between runs (view results in library)
  LOOP_DELAY_SECONDS=60 python scripts/automate_loop.py
  DEBUG=1 python scripts/automate_loop.py      # print full tracebacks on errors
"""
import logging
import os
import time
from pathlib import Path

from src.api_client import (
    APIError,
    WriteBudgetSkipped,
    api_request,
    api_request_with_retry,
    finish_loop_job,
    pop_write_stats,
    slim_learning_analysis,
)
from src.knowledge.remote_sync import is_local_job_id
from src.random_utils import fresh_seed, secure_choice, secure_random

logger = logging.getLogger(__name__)

DEFAULT_DELAY_SECONDS = 30


class DuplicateClipSkipped(Exception):
    """The clip is still a near-duplicate of a stored one after every re-roll: do not publish it."""

    def __init__(self, attempts: int, reason: str = "", nearest_id: str | None = None):
        super().__init__(f"duplicate after {attempts} attempt(s): {reason or 'near-duplicate'}")
        self.attempts = attempts
        self.reason = reason
        self.nearest_id = nearest_id


def should_log_loop_job(run_count: int) -> bool:
    """LOOP_JOB_LOG_EVERY=N (default 1 = every clip): post the per-clip job/complete/learning log rows only for every
    Nth clip. They are logs (no registry data), ~11 D1 rows per clip; 0 disables them entirely."""
    try:
        n = int(os.environ.get("LOOP_JOB_LOG_EVERY", "1") or "1")
    except ValueError:
        n = 1
    if n <= 0:
        return False
    return n == 1 or run_count % n == 0


def iteration_outcome(*, run_succeeded: bool, rejected: bool, gate) -> str:
    """accepted | rejected | unchecked | error, for the per-container metrics log."""
    if rejected:
        return "rejected"
    if not run_succeeded:
        return "error"
    return "accepted" if (gate is not None and gate.fingerprint is not None) else "unchecked"


def _loop_extraction_focus() -> str:
    """frame | window | all. Unset means all (local one-process default). Compose sets this per worker."""
    v = (os.environ.get("LOOP_EXTRACTION_FOCUS") or "").strip().lower()
    return v if v in ("frame", "window", "all") else "all"


def _loop_state_worker() -> str:
    """Per-worker KV key so explorer/balanced counters are not last-writer-wins on shared loop_state."""
    w = (os.environ.get("LOOP_WORKFLOW_TYPE") or "").strip().lower()
    return w if w in ("explorer", "exploiter", "main", "balanced") else "main"


def baseline_state() -> dict:
    """Fresh state on each restart."""
    return {
        "run_count": 0,
        "recent_prompts": [],
        "duration_base": 6.0,
        "explore_count": 0,
        "interpretation_streak": 0,
        "interpretation_recent_buckets": [],
    }


def _interpretation_bucket(item: dict) -> str:
    """Bucket key for diversity (genre | palette | motion)."""
    inst = item.get("instruction") if isinstance(item.get("instruction"), dict) else {}
    g = str(inst.get("genre") or "").strip().lower()[:32]
    p = str(inst.get("palette_name") or "").strip().lower()[:32]
    m = str(inst.get("motion_type") or "").strip().lower()[:32]
    return f"{g}|{p}|{m}" if (g or p or m) else "default"


def _pick_interpretation_diverse(candidates: list[dict], state: dict) -> dict:
    """Prefer interpretation prompts whose bucket is under-represented in recent runs."""
    recent = list(state.get("interpretation_recent_buckets", [])[-10:])

    def sort_key(c: dict) -> tuple[int, float]:
        b = _interpretation_bucket(c)
        return (recent.count(b), secure_random())

    ranked = sorted(candidates, key=sort_key)
    pool_size = max(1, min(len(ranked), max(3, len(ranked) // 3)))
    pool = ranked[:pool_size]
    return secure_choice(pool)


def pick_prompt(
    state: dict,
    knowledge: dict | None = None,
    coverage: dict | None = None,
) -> tuple[str, dict]:
    """
    Short internal instruction that is only the mission.

    Each clip names an underfilled color family or sound and chooses a still
    field or a one-second window. The creation seed makes the values unique.
    Invented mini-scenes stay out until the registries can resolve a real prompt.
    """
    from src.automation.prompt_gen import generate_mission_prompt, generate_pixel_pairing_prompt

    recent = set(state.get("recent_prompts", [])[-150:])
    api_base_for_mission = (os.environ.get("API_BASE") or "").rstrip("/")
    mission_cache = state.get("_mission_cache")
    mission_age = float(state.get("_mission_cache_at") or 0)
    if time.time() - mission_age > 90:
        try:
            from src.knowledge.mission_targets import fetch_mission
            mission_cache = fetch_mission(api_base_for_mission)
            state["_mission_cache"] = mission_cache
            state["_mission_cache_at"] = time.time()
        except Exception:
            mission_cache = state.get("_mission_cache")

    _ = coverage
    static_focus = (os.environ.get("LOOP_STATIC_FOCUS") or "both").strip().lower()
    extraction_focus = _loop_extraction_focus()
    if extraction_focus == "window":
        pairing_kind = "window"
    elif extraction_focus == "frame":
        pairing_kind = "frame"
    else:
        pairing_kind = "window" if secure_random() < 0.5 else "frame"

    if static_focus in ("sound",):
        axis = "sound"
    elif static_focus in ("color", "both", "all"):
        axis = "color"
    else:
        axis = "sound" if secure_random() < 0.5 else "color"

    mission = mission_cache if isinstance(mission_cache, dict) else None
    gap = None
    try:
        from src.knowledge import gap_steer
        from src.knowledge.mission_targets import color_queue_enabled

        if gap_steer.enabled():
            gap = gap_steer.steer(secure_random, use_queue=color_queue_enabled())
    except Exception as e:
        logger.debug("gap steering skipped: %s", e)
        gap = None
    prompt = generate_mission_prompt(
        kind=pairing_kind,
        focus=axis,
        api_base=api_base_for_mission,
        mission=mission,
        avoid=recent,
        family=(gap or {}).get("family") if axis == "color" else None,
        extra_phrases=(gap or {}).get("phrases"),
    )
    if prompt:
        logger.info("Mission prompt: %s", prompt[:70] + ("..." if len(prompt) > 70 else ""))
        meta = {
            "source": f"mission_{pairing_kind}_{axis}",
            "authentic": True,
            "use_photoreal": False,
        }
        if gap:
            meta["gap_steer"] = {"family": gap.get("family"), "pair": gap.get("pair")}
        return (prompt, meta)

    pairing = generate_pixel_pairing_prompt(kind=pairing_kind, knowledge=knowledge, avoid=recent)
    if pairing:
        logger.info(
            "%s pairing prompt: %s",
            pairing_kind,
            pairing[:70] + ("..." if len(pairing) > 70 else ""),
        )
        return (pairing, {
            "source": f"pixel_pairing_{pairing_kind}",
            "authentic": True,
            "use_photoreal": False,
        })
    return ("", {"source": "none", "authentic": False})


def relax_recent_prompts(state: dict) -> None:
    """No fresh prompt could be built: forget only the oldest half of ``recent_prompts``.

    A full reset restarted the whole avoid-cycle and let the loop repeat what it had just made.
    """
    recent_all = list(state.get("recent_prompts") or [])
    state["recent_prompts"] = recent_all[(len(recent_all) + 1) // 2:]


def _load_coverage(api_base: str) -> dict | None:
    """Load registry coverage from API for completion targeting (§2.1). Returns None on failure."""
    try:
        return api_request_with_retry(api_base, "GET", "/api/registries/coverage", timeout=15)
    except Exception as e:
        logger.debug("GET /api/registries/coverage failed: %s — continuing without coverage", e)
        return None


def _load_state(api_base: str) -> dict:
    """Load state from API (KV); falls back to baseline if unavailable. Retries on 5xx/connection."""
    try:
        data = api_request_with_retry(
            api_base, "GET", f"/api/loop/state?worker={_loop_state_worker()}", timeout=15
        )
        s = data.get("state", {})
        return {
            "run_count": int(s.get("run_count", 0)),
            "recent_prompts": list(s.get("recent_prompts", []))[-200:],
            "duration_base": float(s.get("duration_base", 6.0)),
            "explore_count": int(s.get("explore_count", 0)),
            "interpretation_streak": int(s.get("interpretation_streak", 0)),
            "interpretation_recent_buckets": list(s.get("interpretation_recent_buckets", []))[-12:],
        }
    except APIError as e:
        logger.warning("GET /api/loop/state failed (status=%s, path=%s): %s — using baseline state", e.status_code, e.path, e)
        return baseline_state()


# KV allows 1 write/sec per key. Save only every N runs to stay under the limit.
STATE_SAVE_EVERY_N_RUNS = 5


def _save_state(api_base: str, state: dict, run_count: int) -> None:
    """Persist state to API (KV). Saves only every N runs. Retries on 429 with backoff."""
    if run_count % STATE_SAVE_EVERY_N_RUNS != 0:
        return
    try:
        # KV 1 write/sec — use extra retries for 429
        api_request(
            api_base, "POST", "/api/loop/state",
            data={"state": state, "worker": _loop_state_worker()},
            timeout=15,
            max_retries=5,
            backoff_seconds=2.0,
        )
    except APIError as e:
        detail = f" {e.body}" if getattr(e, "body", None) else ""
        logger.warning("POST /api/loop/state failed (status=%s, path=%s): %s%s — state not persisted", e.status_code, e.path, e, detail)


def _post_learning_with_retry(
    api_base: str,
    *,
    job_id: str,
    prompt: str,
    spec,
    analysis_dict: dict,
) -> None:
    """POST /api/learning with retries and one extra retry with longer backoff on failure (reduces 15% runs_with_learning gap)."""
    payload = {
        "job_id": job_id,
        "prompt": prompt,
        "spec": {
            "palette_name": getattr(spec, "palette_name", ""),
            "motion_type": getattr(spec, "motion_type", ""),
            "motion_level": getattr(spec, "motion_level", None),
            "motion_std": getattr(spec, "motion_std", None),
            "intensity": getattr(spec, "intensity", 1.0),
            "gradient_type": getattr(spec, "gradient_type", None),
            "camera_motion": getattr(spec, "camera_motion", None),
            "audio_tempo": getattr(spec, "audio_tempo", None),
            "audio_mood": getattr(spec, "audio_mood", None),
            "audio_presence": getattr(spec, "audio_presence", None),
            "genre": getattr(spec, "genre", None),
            "mood": getattr(spec, "mood", None),
            "style": getattr(spec, "style", None),
        },
        # Worker stores only these scalars anyway; do not ship per-frame arrays over the wire.
        "analysis": slim_learning_analysis(analysis_dict),
    }
    try:
        api_request_with_retry(
            api_base,
            "POST",
            "/api/learning",
            data=payload,
            timeout=45,
            max_retries=5,
            backoff_seconds=2.0,
        )
    except (APIError, Exception) as e:
        # One extra retry with longer backoff (e.g. Worker cold start / timeout)
        logger.info("Retrying POST /api/learning after %s", e)
        time.sleep(4.0)
        api_request_with_retry(
            api_base,
            "POST",
            "/api/learning",
            data=payload,
            timeout=60,
            max_retries=2,
            backoff_seconds=4.0,
        )


def _load_loop_config(api_base: str) -> dict:
    """Load user-controlled loop config from API (controls this worker). Retries on 5xx/connection; logs on failure."""
    try:
        data = api_request_with_retry(api_base, "GET", "/api/loop/config", timeout=15)
        return {
            "enabled": data.get("enabled", True),
            "delay_seconds": int(data.get("delay_seconds", DEFAULT_DELAY_SECONDS)),
            "duration_seconds": data.get("duration_seconds"),
        }
    except APIError as e:
        logger.warning("GET /api/loop/config failed (status=%s, path=%s): %s — using defaults", e.status_code, e.path, e)
        return {"enabled": True, "delay_seconds": DEFAULT_DELAY_SECONDS, "duration_seconds": None}


def resolve_loop_duration(
    *,
    workflow_type: str,
    api_duration: float | None,
    learning_duration: float | None,
    run_count: int,
    cli_duration: float,
    env_duration: str | None = None,
) -> float:
    """
    Clip length for this iteration.

    Precedence: Web UI / API → LOOP_DURATION_SECONDS
    (so balanced's 5s is honored) → learning.duration_seconds → scaled CLI default.
    """
    raw_env = env_duration if env_duration is not None else os.environ.get("LOOP_DURATION_SECONDS")
    if api_duration is not None and float(api_duration) > 0:
        return float(api_duration)
    if raw_env:
        try:
            return max(1.0, min(30.0, float(str(raw_env).strip())))
        except (ValueError, TypeError):
            pass
    if learning_duration is not None and float(learning_duration) > 0:
        return float(learning_duration)
    return duration_for_run(run_count, cli_duration)


def long_window_duration(
    prompt: str,
    duration: float,
    *,
    api_duration: float | None = None,
    share: float | None = None,
    rng_value: float | None = None,
    span_value: float | None = None,
) -> float:
    """
    Optionally stretch a window-pairing run to 3-6 s so temporal blends have room to move.

    LOOP_WINDOW_LONG_SHARE (0-1, default 0 = unchanged) is the probability that a window run is
    stretched; LOOP_WINDOW_LONG_MIN / LOOP_WINDOW_LONG_MAX (defaults 3 / 6) bound the length.
    A duration set from the Web UI / API always wins, and frame runs are never stretched.
    """
    if api_duration is not None and float(api_duration) > 0:
        return duration
    if share is None:
        try:
            share = float(os.environ.get("LOOP_WINDOW_LONG_SHARE", "0") or 0)
        except (ValueError, TypeError):
            share = 0.0
    share = max(0.0, min(1.0, share))
    if share <= 0.0:
        return duration
    from src.audio.pairing import pairing_kind_from_prompt

    if pairing_kind_from_prompt(prompt or "") != "window":
        return duration
    roll = secure_random() if rng_value is None else rng_value
    if roll >= share:
        return duration
    try:
        lo = float(os.environ.get("LOOP_WINDOW_LONG_MIN", "3") or 3)
        hi = float(os.environ.get("LOOP_WINDOW_LONG_MAX", "6") or 6)
    except (ValueError, TypeError):
        lo, hi = 3.0, 6.0
    lo = max(1.0, min(lo, 30.0))
    hi = max(lo, min(hi, 30.0))
    span = secure_random() if span_value is None else span_value
    return round(lo + (hi - lo) * max(0.0, min(1.0, span)), 1)


def duration_for_run(run_count: int, base: float) -> float:
    """Scale duration as session progresses."""
    if run_count < 20:
        return base
    if run_count < 50:
        return min(base + 2, 10)
    if run_count < 100:
        return min(base + 4, 15)
    if run_count < 200:
        return min(base + 6, 20)
    return min(base + 8, 30)


def run_mission_extras(path, spec, job_id) -> dict:
    """Opt-in local coverage extras for a creative clip (no D1 writes of their own). Never raises."""
    out: dict = {}
    try:
        from src.knowledge import creative_colors, cross_axis, opacity_plane

        if creative_colors.enabled():
            out["creative_colors"] = creative_colors.record_clip(path, job_id=str(job_id or ""))
        if cross_axis.enabled() and spec is not None:
            out["cross_axis_new"] = cross_axis.CrossAxisTracker().record(spec)
        layers = getattr(spec, "scene_layers", None) if spec is not None else None
        if creative_colors.enabled() and layers:
            ids = opacity_plane.ids_from_layers(layers)
            if ids:
                op = opacity_plane.OpacityPlane()
                out["opacity_declared_new"] = op.mark("declared", ids)
                op.save()
    except Exception as e:
        logger.debug("mission extras skipped: %s", e)
    try:
        from src.knowledge import axes_sync

        if axes_sync.enabled():
            out["axes_sync"] = axes_sync.maybe_sync(os.environ.get("API_BASE", ""))
    except Exception as e:
        logger.debug("axes sync skipped: %s", e)
    return out


def run_color_survey_step(api_base: str) -> dict | None:
    """One exact-colour survey burst (LOOP_COLOR_SURVEY=1). Lossless local clips that skip the novelty gate, create no
    /api/jobs row, are never published and write nothing to D1 here (a bounded colour_coverage sync is separate).
    Returns the summary, or None when disabled. Never raises: the creative loop must not depend on it."""
    try:
        from src.knowledge.color_survey import run_survey_iteration, survey_enabled

        if not survey_enabled():
            return None
        summary = run_survey_iteration(api_base)
        logger.info(
            "Colour survey: clips=%s (this run; %s ever) targets=%s verified=%s covered=%s (%s%% cumulative) stride=%s sync=%s",
            summary.get("clips"), summary.get("total_clips"), summary.get("targets"), summary.get("verified"), summary.get("covered"),
            summary.get("pct_covered"), summary.get("stride"), (summary.get("sync") or {}).get("status"),
        )
        op = summary.get("opacity") or {}
        if op:
            logger.info(
                "Opacity survey: clips=%s targets=%s verified=%s unrecoverable=%s covered=%s (%s%% of 524,288)%s",
                op.get("clips"), op.get("targets"), op.get("verified"), op.get("unrecoverable"), op.get("covered"),
                op.get("pct_covered"), " exhausted" if op.get("exhausted") else "",
            )
        return summary
    except Exception as e:
        logger.warning("Colour survey step skipped: %s", e)
        return None

def run() -> None:
    import argparse
    import os

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="Self-feeding learning loop.")
    parser.add_argument(
        "--api-base",
        default=os.environ.get("API_BASE", "https://motion.productions"),
    )
    parser.add_argument("--duration", type=float, default=5, help="Base duration (s). Use 1 for learning-optimized (more videos, one window each). Default 5 for mini-scenes.")
    parser.add_argument("--delay", type=float, default=None, help="Seconds to wait between runs (e.g. 30 to view results); env LOOP_DELAY_SECONDS")
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--health-port", type=int, default=None, help="Port for health HTTP server (0=disabled); env HEALTH_PORT")
    args = parser.parse_args()

    from src.workflow_utils import setup_graceful_shutdown, start_health_server, request_shutdown, log_structured
    setup_graceful_shutdown()
    health_port = args.health_port if args.health_port is not None else int(os.environ.get("HEALTH_PORT", "0"))
    if health_port > 0:
        start_health_server(health_port)
        log_structured("info", msg="Health server started", port=health_port)
    delay_seconds = args.delay if args.delay is not None else (float(os.environ.get("LOOP_DELAY_SECONDS", "0")) or 0)

    from src.config import load_config
    from src.pipeline import generate_full_video
    from src.procedural import ProceduralVideoGenerator
    from src.interpretation import interpret_user_prompt
    from src.creation import build_spec_from_instruction
    from src.knowledge.lookup import get_knowledge_for_creation

    config = load_config(args.config)
    config["generation_mode"] = "discovery"
    config = {**config, "api_base": args.api_base}
    out_cfg = config.get("output", {})
    generator = ProceduralVideoGenerator(
        width=out_cfg.get("width", 512),
        height=out_cfg.get("height", 512),
        fps=out_cfg.get("fps", 24),
    )
    out_dir = Path(config.get("output", {}).get("dir", "output"))
    out_dir.mkdir(parents=True, exist_ok=True)

    state = _load_state(args.api_base)

    novelty_store = None
    try:
        from src.knowledge.content_novelty import NoveltyStore, default_store_dir, novelty_enabled
        if novelty_enabled():
            novelty_store = NoveltyStore(default_store_dir())
    except Exception as e:
        logger.warning("Content novelty gate disabled: %s", e)

    metrics_log = None
    try:
        from src.knowledge.loop_metrics import LoopMetricsLog, metrics_enabled, metrics_name
        if metrics_enabled():
            metrics_log = LoopMetricsLog(
                name=metrics_name(os.environ.get("LOOP_WORKFLOW_TYPE", "").strip().lower(), _loop_extraction_focus()),
            )
    except Exception as e:
        logger.warning("Loop metrics disabled: %s", e)

    # Per-worker offset: stagger startup so multiple workers don't hit D1 simultaneously
    worker_offset = 0
    try:
        raw = os.environ.get("LOOP_WORKER_OFFSET_SECONDS", "")
        if raw:
            worker_offset = max(0, min(60, int(float(raw))))
    except (ValueError, TypeError):
        pass
    if worker_offset > 0:
        log_structured("info", msg="Worker stagger", offset_seconds=worker_offset)
        time.sleep(worker_offset)

    print("Starting self-feeding loop (config from API; respects webapp controls)")
    print(f"State: run_count={state['run_count']}, recent={len(state.get('recent_prompts', []))}")
    print("Each output triggers the next run. Toggle loop in webapp to pause.\n")

    while True:
        if request_shutdown():
            log_structured("info", msg="Shutdown requested, exiting")
            break

        loop_config = _load_loop_config(args.api_base)
        if not loop_config.get("enabled", True):
            print("Loop paused (disabled in webapp). Rechecking in 30s...")
            time.sleep(30)
            continue

        raw_delay = loop_config.get("delay_seconds") or (args.delay if args.delay is not None else float(os.environ.get("LOOP_DELAY_SECONDS", "0")) or 0)
        delay_seconds = max(8, float(raw_delay))  # min 8s to reduce D1 overload with concurrent workers
        if args.api_base:
            # Pacing: spread this container's daily D1 write allowance over the 24 h UTC day. While ahead of the pace
            # line the loop sleeps (short interruptible chunks) BEFORE flushing/posting; WRITE_PACING=0 disables it.
            try:
                from src.knowledge.write_budget import wait_for_pace
                if wait_for_pace(request_shutdown) > 0 and request_shutdown():
                    log_structured("info", msg="Shutdown requested, exiting")
                    break
            except Exception as e:
                logger.debug("write pacing skipped: %s", e)
            # Send whatever the local buffers hold (discoveries / linguistic / interpretations) if it is due and
            # the shared daily D1 write budget allows; otherwise it stays buffered and we keep working locally.
            try:
                from src.knowledge.write_buffers import flush_all, idle_when_exhausted
                flush_all(args.api_base)
                _idle = idle_when_exhausted()
                if _idle > 0:
                    print(f"  (D1 write budget used up / backing off; sleeping {_idle:.0f}s, data stays buffered locally)")
                    time.sleep(_idle)
            except Exception as e:
                logger.debug("write buffer flush skipped: %s", e)
        run_color_survey_step(args.api_base)  # exact-colour cells; opt-in, local, never published
        from src.knowledge.feedback import balanced_probe
        balanced_probe(state["run_count"])
        coverage = _load_coverage(args.api_base) if args.api_base else None
        workflow_type = (os.environ.get("LOOP_WORKFLOW_TYPE") or "main").strip().lower() or "main"
        # extraction_focus: frame (per-frame / pure static only) | window (per-window blends only) | unset = all
        # Use LOOP_EXTRACTION_FOCUS (not LCXP_EXTRACTION_FOCUS). See docs/DEPLOYMENT.md (Docker workers section §8) and REGISTRY_AND_WORKFLOW_IMPROVEMENTS.md Part 0.
        extraction_focus = _loop_extraction_focus()
        if extraction_focus == "all" and state.get("run_count", 0) == 0:
            logger.info(
                "LOOP_EXTRACTION_FOCUS is unset → Growth [all]. For split workers set LOOP_EXTRACTION_FOCUS=frame or =window (see docs/DEPLOYMENT.md Docker workers §8)."
            )
        # static_focus: when frame extraction, grow only color | only sound | both (pure colors vs pure sounds workers)
        static_focus = (os.environ.get("LOOP_STATIC_FOCUS") or "").strip().lower() or "both"
        if static_focus not in ("color", "sound", "both"):
            static_focus = "both"

        knowledge = {}
        try:
            knowledge = get_knowledge_for_creation(config, api_base=args.api_base or None)
        except APIError as e:
            logger.warning("Knowledge fetch failed (path=%s, status=%s): %s — using empty knowledge", e.path, e.status_code, e)
        except Exception as e:
            logger.warning("Knowledge fetch failed (non-API): %s — using empty knowledge", e)

        if coverage is None and args.api_base:
            coverage = _load_coverage(args.api_base)
        prompt, prompt_meta = pick_prompt(state, knowledge=knowledge, coverage=coverage)
        if prompt_meta.get("source") == "interpretation":
            state["interpretation_streak"] = int(state.get("interpretation_streak", 0)) + 1
            b = prompt_meta.get("interpretation_bucket")
            if isinstance(b, str) and b:
                rb = list(state.get("interpretation_recent_buckets", []))
                rb.append(b)
                state["interpretation_recent_buckets"] = rb[-12:]
        else:
            state["interpretation_streak"] = 0
        if not prompt:
            # Every candidate was a near-duplicate of a recent prompt: forget only the oldest half,
            # so the loop keeps avoiding what it just made instead of restarting the whole cycle.
            relax_recent_prompts(state)
            continue

        duration = resolve_loop_duration(
            workflow_type=workflow_type,
            api_duration=loop_config.get("duration_seconds"),
            learning_duration=(config.get("learning") or {}).get("duration_seconds"),
            run_count=state["run_count"],
            cli_duration=args.duration,
        )
        duration = long_window_duration(
            prompt, duration, api_duration=loop_config.get("duration_seconds")
        )

        try:
            if not should_log_loop_job(state["run_count"]):
                # LOOP_JOB_LOG_EVERY=N: only every Nth clip gets a job/complete/learning log (11 D1 rows); the rest run
                # under a local id. Discoveries, registry growth and coverage are posted for every clip as before.
                import uuid
                job = {"id": f"local-{uuid.uuid4().hex[:12]}"}
            else:
                job = api_request_with_retry(
                    args.api_base, "POST", "/api/jobs",
                    data={"prompt": prompt, "duration_seconds": duration, "workflow_type": workflow_type},
                    timeout=30,
                )
        except WriteBudgetSkipped as e:
            # Out of write budget: the job row (5 D1 rows) is only a log. Keep rendering/growing locally under a
            # local id; discoveries stay buffered and no job-bound rows (complete/learning) are posted for it.
            import uuid
            job = {"id": f"local-{uuid.uuid4().hex[:12]}"}
            logger.info("POST /api/jobs skipped by write budget (%s); running locally as %s", e, job["id"])
        except APIError as e:
            logger.warning("POST /api/jobs failed (status=%s, path=%s): %s", e.status_code, e.path, e)
            print(f"API error: {e}")
            continue

        job_id = job.get("id")
        if not job_id:
            logger.warning("POST /api/jobs returned no id: %s — skipping run", job)
            print("API error: job created but no id returned")
            continue

        out_path = out_dir / f"loop_{job_id}.mp4"
        log_structured("info", phase="run", run=state["run_count"] + 1, job_id=job_id, prompt_preview=prompt[:50], duration=duration)
        print(f"[{state['run_count'] + 1}] {prompt[:50]}... ({duration}s) ", end="", flush=True)

        run_succeeded = False
        growth_ran = False
        duplicate_skipped = False
        rendered_path: Path | None = None
        gate = None
        added: dict = {}
        iter_started = time.monotonic()
        pop_write_stats()
        try:
            from src.knowledge.remote_sync import pop_post_stats
            pop_post_stats()
        except Exception:
            pass
        try:
            run_seed = fresh_seed(job_id, state["run_count"] + 1)
            run_config = dict(config)
            if prompt_meta.get("use_photoreal"):
                render_cfg = dict(run_config.get("render") or {})
                render_cfg["engine"] = "photoreal"
                render_cfg["film_look"] = True
                run_config["render"] = render_cfg
            def _render(seed_value: int, _prompt=prompt, _duration=duration, _cfg=run_config):
                return generate_full_video(
                    _prompt,
                    _duration,
                    generator=generator,
                    output_path=out_path,
                    seed=seed_value,
                    config=_cfg,
                )

            gate = None
            if novelty_store is not None:
                # Content-level gate: fingerprint the clip (frame hash, palette, audio
                # spectrum) and re-roll the seed when it is too close to a recent clip.
                from src.knowledge.content_novelty import render_until_novel
                gate = render_until_novel(_render, novelty_store, seed=run_seed)
                path, run_seed = gate.path, gate.seed
                if gate.attempts > 1:
                    print(f"[novelty x{gate.attempts}] ", end="", flush=True)
            else:
                path = _render(run_seed)
            rendered_path = Path(path)

            if gate is not None and gate.rejected:
                raise DuplicateClipSkipped(gate.attempts, gate.verdict.reason, gate.verdict.nearest_id)
            if gate is not None and novelty_store is not None:
                # Record the accepted clip NOW (before publish/extraction/posts): the sooner the shared
                # store sees it, the smaller the window for another container to accept a twin.
                from src.knowledge.content_novelty import record_result
                try:
                    record_result(novelty_store, gate, entry_id=str(job_id), prompt=prompt)
                except Exception as e:
                    logger.warning("Novelty store update failed: %s", e)

            # R2 free tier: store the clip only when LOOP_UPLOAD_VIDEOS=1; otherwise just mark the job completed.
            if not is_local_job_id(job_id):
                try:
                    finish_loop_job(args.api_base, job_id, path, timeout=120, max_retries=5)
                except WriteBudgetSkipped as e:
                    logger.info("job complete skipped by write budget: %s", e)
            run_succeeded = True

            # Prefer the instruction + spec that actually drove the render (avoid re-roll of random registry picks)
            instruction = getattr(generator, "_last_instruction", None)
            spec = getattr(generator, "_last_spec", None)
            if instruction is None:
                linguistic_registry = None
                if args.api_base:
                    try:
                        from src.interpretation.linguistic_client import fetch_linguistic_registry
                        linguistic_registry = fetch_linguistic_registry(args.api_base.rstrip("/"))
                    except Exception as e:
                        logger.debug("linguistic registry fetch skipped: %s", e)
                instruction = interpret_user_prompt(
                    prompt,
                    default_duration=duration,
                    linguistic_registry=linguistic_registry,
                    knowledge=knowledge,
                )
            if spec is None:
                spec = build_spec_from_instruction(
                    instruction, knowledge=knowledge,
                    creation_seed=run_seed,
                )
            # Record interpretation first (so it's never skipped by later errors); visible in worker logs
            if args.api_base:
                try:
                    payload = instruction.to_api_dict() if hasattr(instruction, "to_api_dict") else instruction.to_dict()
                    from src.knowledge.remote_sync import buffers_enabled
                    if buffers_enabled():
                        # Only a prompt AND instruction shape that are new locally become a D1 row (4 rows); the
                        # rest go to a local JSONL. Flushed in batches on INTERPRET_FLUSH_INTERVAL_S.
                        from src.knowledge.write_buffers import get_interpretation_outbox
                        outbox = get_interpretation_outbox()
                        verdict = outbox.record(prompt, payload, source="loop")
                        if verdict == "queued":
                            outbox.flush(args.api_base)
                        print(f"  [interpretation] {verdict}", flush=True)
                    else:
                        print("  [interpretation] posting...", flush=True)
                        api_request_with_retry(
                            args.api_base, "POST", "/api/interpretations",
                            data={"prompt": prompt, "instruction": payload, "source": "loop"},
                            timeout=30,
                            max_retries=5,
                            backoff_seconds=2.0,
                        )
                        print("  [interpretation] recorded", flush=True)
                except APIError as e:
                    print(f"  [interpretation] failed status={e.status_code}", flush=True)
                    logger.warning("POST /api/interpretations failed (status=%s): %s", e.status_code, e)
                except Exception as e:
                    print(f"  [interpretation] failed: {e}", flush=True)
                    logger.warning("Interpretation registry record failed: %s", e)
            # Learn from this prompt: extract (span, canonical, domain) so linguistic registry improves (slang, multi-sense)
            if args.api_base:
                try:
                    from src.interpretation.linguistic import extract_linguistic_mappings
                    from src.interpretation.linguistic_client import post_linguistic_growth
                    mappings = extract_linguistic_mappings(prompt, instruction)
                    if mappings:
                        post_linguistic_growth(args.api_base, mappings)
                except Exception as e:
                    logger.warning("Linguistic growth from loop run failed: %s", e)
            from src.knowledge import extract_from_video
            ext = extract_from_video(path)
            analysis_dict = ext.to_dict()
            run_mission_extras(path, spec, job_id)

            # Extraction → growth → sync (required order for precision):
            # 1. grow_all_from_video extracts per-frame (static) and per-window (dynamic) from the same video.
            # 2. post_static_discoveries / post_dynamic_discoveries / post_narrative_discoveries send novel values to API.
            # 3. grow_and_sync_to_api posts whole-video aggregates (learned_colors, learned_blends).
            # 4. post_discoveries(api_base, {"job_id": job_id}) records the discovery run for diagnostics.
            # Creation uses get_knowledge_for_creation → build_spec with a merged pool (origin + learned) so gradient/camera/motion selection is randomized across primitives and discoveries.
            # Growth + sync: gated by extraction_focus (frame | window | all)
            added: dict = {}
            try:
                from src.knowledge.growth_per_instance import grow_all_from_video
                from src.knowledge.narrative_registry import grow_narrative_from_spec
                from src.knowledge.remote_sync import (
                    grow_and_sync_to_api,
                    post_all_discoveries,
                    post_static_discoveries,
                    post_dynamic_discoveries,
                    post_narrative_discoveries,
                    growth_metrics,
                )
                # §2.3: configurable max_frames; adaptive sample_every (1 for short clips → more discovery)
                learning_cfg = config.get("learning") or {}
                max_frames = learning_cfg.get("max_frames")
                sample_every = learning_cfg.get("sample_every", 2)
                if duration is not None and duration < 15 and sample_every > 1:
                    sample_every = 1  # maximize frames per run for short videos
                added, novel_for_sync = grow_all_from_video(
                    path,
                    prompt=prompt,
                    config=config,
                    max_frames=max_frames,
                    sample_every=sample_every,
                    window_seconds=1.0,
                    collect_novel_for_sync=bool(args.api_base),
                    spec=spec,
                    extraction_focus=extraction_focus,
                    static_focus=static_focus,
                    knowledge=knowledge,
                )
                growth_ran = True
                if any(added.values()):
                    metrics = growth_metrics(added)
                    logger.info("Growth [%s]: total=%s static=%s dynamic=%s aspects=%s", extraction_focus, metrics["total_added"], metrics["static_added"], metrics["dynamic_added"], metrics["by_aspect"])
                narrative_novel = {}
                if extraction_focus in ("window", "all"):
                    narrative_added, narrative_novel = grow_narrative_from_spec(
                        spec, prompt=prompt, config=config, instruction=instruction, collect_novel_for_sync=True
                    )
                # Blended sub-aspect: stylized entities (window/all only — frame workers stay pure/static)
                entity_novel: list = []
                if extraction_focus in ("window", "all"):
                    try:
                        from src.knowledge.entity_registry import grow_entities_from_spec
                        entity_added, entity_novel = grow_entities_from_spec(
                            instruction, spec, prompt=prompt, collect_novel_for_sync=bool(args.api_base)
                        )
                        if entity_added:
                            added["dynamic_entities"] = added.get("dynamic_entities", 0) + entity_added
                            logger.info("Growth [entities]: %s profiles", entity_added)
                    except Exception as e:
                        logger.warning("Entity growth failed: %s", e)
                from src.knowledge.pixel_emergence import merge_emergence_payloads
                narrative_novel, entity_novel = merge_emergence_payloads(
                    novel_for_sync, narrative_novel, entity_novel
                )
                if entity_novel:
                    novel_for_sync["entities"] = entity_novel
                if args.api_base:
                    if extraction_focus == "frame":
                        post_static_discoveries(
                            args.api_base,
                            novel_for_sync.get("static_colors", []),
                            novel_for_sync.get("static_sound") or [],
                            job_id=job_id,
                        )
                        if narrative_novel and any(narrative_novel.values()):
                            post_narrative_discoveries(args.api_base, narrative_novel, job_id=job_id)
                        if entity_novel:
                            post_dynamic_discoveries(
                                args.api_base, {"entities": entity_novel}, job_id=job_id
                            )
                    elif extraction_focus == "window":
                        post_dynamic_discoveries(args.api_base, novel_for_sync, job_id=job_id)
                        if narrative_novel and any(narrative_novel.values()):
                            post_narrative_discoveries(args.api_base, narrative_novel, job_id=job_id)
                        # Temporal blend (window→pure) may have added static colors; sync them
                        if novel_for_sync.get("static_colors"):
                            post_static_discoveries(
                                args.api_base,
                                novel_for_sync.get("static_colors", []),
                                novel_for_sync.get("static_sound") or [],
                                job_id=job_id,
                            )
                    else:
                        post_all_discoveries(
                            args.api_base,
                            novel_for_sync.get("static_colors", []),
                            novel_for_sync.get("static_sound") or [],
                            novel_for_sync,
                            narrative_novel,
                            job_id=job_id,
                        )
            except APIError as e:
                logger.warning("Missing discovery (job_id=%s): per-instance/narrative sync failed status=%s — %s", job_id, e.status_code, e)
            except Exception as e:
                logger.warning("Missing discovery (job_id=%s): growth/sync — %s", job_id, e)

            # Whole-video blends (learned_colors, learned_motion, learned_blends): only for window or all
            if extraction_focus in ("window", "all"):
                try:
                    from src.knowledge.remote_sync import grow_and_sync_to_api
                    grow_and_sync_to_api(analysis_dict, prompt=prompt, api_base=args.api_base, spec=spec, job_id=job_id)
                except APIError as e:
                    logger.warning("Missing discovery (job_id=%s): grow_and_sync failed status=%s — %s", job_id, e.status_code, e)
                    print(f"  (discoveries sync: {e})")
                except Exception as e:
                    logger.warning("Missing discovery (job_id=%s): %s", job_id, e)
                    print(f"  (discoveries sync: {e})")

            # Discovery_runs is recorded on the last non-empty discoveries chunk.
            # Empty job_id-only posts no longer inflate discovery_rate.

            try:
                # Explicit retries to reduce "missing learning" from transient 5xx/429/connection (audit §1.2)
                if not is_local_job_id(job_id):  # a learning row references a job row; local (budget-skipped) jobs have none
                    _post_learning_with_retry(
                        args.api_base,
                        job_id=job_id,
                        prompt=prompt,
                        spec=spec,
                        analysis_dict=analysis_dict,
                    )
            except WriteBudgetSkipped as e:
                logger.info("learning log skipped by write budget: %s", e)
            except APIError as e:
                logger.warning("Missing learning (job_id=%s): POST /api/learning failed status=%s — %s", job_id, e.status_code, e)
                print(f"  (learning log: {e})")
            except Exception as e:
                logger.warning("Missing learning (job_id=%s): %s", job_id, e)
                print(f"  (learning log: {e})")

            from src.knowledge.loop_authenticity import evaluate_iteration
            authenticity = evaluate_iteration(
                source=str(prompt_meta.get("source") or ""),
                prompt=prompt,
                recent=state.get("recent_prompts") or [],
                knowledge=knowledge,
                growth_ran=growth_ran,
                growth_added=added,
                render_engine=getattr(spec, "render_engine", None),
                worker=workflow_type,
                content_novel=(gate.content_novel if gate is not None else None),
                require_content_novelty=novelty_store is not None,
                content_check=(gate.verdict.to_dict() if gate is not None else None),
            )
            state["last_authenticity"] = authenticity
            if authenticity["authentic"]:
                logger.info(
                    "Authentic iteration [%s]: source=%s novel_rows=%s engine=%s",
                    workflow_type,
                    authenticity["source"],
                    authenticity["novel_rows"],
                    authenticity.get("render_engine"),
                )
            else:
                logger.warning(
                    "Inauthentic iteration [%s]: source=%s novel_prompt=%s content_novel=%s knowledge=%s growth_ran=%s photoreal_bound=%s",
                    workflow_type,
                    authenticity["source"],
                    authenticity["novel_prompt"],
                    authenticity["content_novel"],
                    authenticity["knowledge_used"],
                    authenticity["growth_ran"],
                    authenticity["photoreal_bound"],
                )
            print("✓")

            if delay_seconds > 0:
                print(f"  (waiting {delay_seconds:.0f}s before next run — check the library at motion.productions)")
                time.sleep(delay_seconds)

        except DuplicateClipSkipped as e:
            duplicate_skipped = True
            logger.warning(
                "Duplicate clip skipped (job_id=%s, attempts=%s, nearest=%s, %s): not published, no discoveries posted",
                job_id, e.attempts, e.nearest_id, e.reason,
            )
            print(f"duplicate after {e.attempts} attempt(s), skipped (not published)")
            # Do not hammer D1 with a fresh job row on every immediate retry.
            time.sleep(delay_seconds)
        except APIError as e:
            logger.warning("API call failed (status=%s, path=%s): %s", e.status_code, e.path, e)
            print(f"✗ {e}")
        except Exception as e:
            print(f"✗ {e}")
            if os.environ.get("DEBUG") == "1":
                import traceback
                traceback.print_exc()

        if metrics_log is not None:
            try:
                from src.knowledge.remote_sync import growth_metrics, pop_post_stats
                post = pop_post_stats()
                writes = pop_write_stats()
                metrics_log.log(
                    workflow=workflow_type,
                    focus=extraction_focus,
                    job_id=str(job_id),
                    outcome=iteration_outcome(run_succeeded=run_succeeded, rejected=duplicate_skipped, gate=gate),
                    rerolls=max(0, (gate.attempts - 1) if gate is not None else 0),
                    new_cells=int(growth_metrics(added)["total_added"]) if added else 0,
                    post_items=post["items"],
                    post_requests=post["requests"],
                    write_requests=writes["requests"],
                    write_failed=writes["failed"],
                    elapsed_s=round(time.monotonic() - iter_started, 1),
                )
            except Exception as e:
                logger.debug("loop metrics skipped: %s", e)

        if duplicate_skipped:
            from src.media_cleanup import discard_rendered_media, prune_render_scratch
            discard_rendered_media(rendered_path)
            prune_render_scratch(out_dir, keep=0)
            state["recent_prompts"] = (state.get("recent_prompts", []) + [prompt])[-200:]
        elif growth_ran:
            from src.media_cleanup import discard_rendered_media, prune_render_scratch
            discard_rendered_media(rendered_path)
            prune_render_scratch(out_dir, keep=0)
        else:
            from src.media_cleanup import prune_render_scratch
            prune_render_scratch(out_dir, keep=1)

        if run_succeeded:
            state["run_count"] += 1
            state["recent_prompts"] = (state.get("recent_prompts", []) + [prompt])[-200:]
            state["explore_count"] = state.get("explore_count", 0) + 1
            state["last_run_at"] = __import__("datetime").datetime.utcnow().isoformat() + "Z"
            state["last_prompt"] = (prompt or "")[:80] + ("…" if len(prompt or "") > 80 else "")
            state["last_job_id"] = job_id
            _save_state(args.api_base, state, state["run_count"])

    print("Loop stopped.")


if __name__ == "__main__":
    run()
