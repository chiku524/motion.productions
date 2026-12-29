#!/usr/bin/env python3
"""
Interpretation-only worker: no create/render. Polls queue, interprets user prompts,
stores results in D1 via API. Generates diverse prompts (slang, dialect), interprets,
extracts linguistic mappings, and grows the linguistic registry for "anything and everything".

Usage:
  python scripts/interpret_loop.py
  python scripts/interpret_loop.py --api-base https://motion.productions
  python scripts/interpret_loop.py --delay 15
  INTERPRET_DELAY_SECONDS=20 python scripts/interpret_loop.py
"""
import argparse
import logging
import os
import time

logger = logging.getLogger(__name__)

DEFAULT_DELAY_SECONDS = 90  # queue polling has its own idle back-off (>= 120 s); this paces the other phases
DEFAULT_QUEUE_LIMIT = 20
# Knowledge + linguistic registry change slowly (the Worker caches them for hours): refetch at most every 10 min.
CACHE_TTL_SECONDS = 600


def _cached_fetch(cache_key: str, cache: dict, ttl: float, fetch_fn, *args, **kwargs):
    """Return cached value if fresh; else fetch and cache."""
    entry = cache.get(cache_key)
    now = time.time()
    if entry and (now - entry["ts"]) < ttl:
        return entry["data"]
    data = fetch_fn(*args, **kwargs)
    cache[cache_key] = {"data": data, "ts": now}
    return data


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="Interpretation-only loop (no create/render).")
    parser.add_argument(
        "--api-base",
        default=os.environ.get("API_BASE", "https://motion.productions"),
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=None,
        help="Seconds between poll cycles (env INTERPRET_DELAY_SECONDS)",
    )
    parser.add_argument(
        "--queue-limit",
        type=int,
        default=DEFAULT_QUEUE_LIMIT,
        help="Max items to process per cycle",
    )
    parser.add_argument(
        "--no-backfill",
        action="store_true",
        help="Disable backfill of prompts from jobs table",
    )
    parser.add_argument(
        "--no-generate",
        action="store_true",
        help="Disable prompt generation and linguistic growth",
    )
    parser.add_argument("--health-port", type=int, default=None, help="Port for health HTTP server (0=disabled); env HEALTH_PORT")
    args = parser.parse_args()
    delay = args.delay if args.delay is not None else float(os.environ.get("INTERPRET_DELAY_SECONDS", DEFAULT_DELAY_SECONDS))

    from src.api_client import APIError, api_request_with_retry, free_tier_cooldown_remaining
    from src.interpret_queue_poller import InterpretQueuePoller
    from src.interpretation import interpret_user_prompt, filter_gibberish_prompts
    from src.interpretation.prompt_gen import generate_interpretation_prompt_batch
    from src.interpretation.linguistic import extract_linguistic_mappings
    from src.interpretation.linguistic_client import fetch_linguistic_registry, post_linguistic_growth
    from src.knowledge.lookup import get_knowledge_for_creation
    from src.knowledge.feedback import language_processed, prioritize_language, semantic_probe, semantic_result
    from src.workflow_utils import setup_graceful_shutdown, start_health_server, request_shutdown

    from src.knowledge.remote_sync import buffers_enabled
    from src.knowledge.write_buffers import flush_all, get_interpretation_outbox, idle_when_exhausted

    use_buffers = buffers_enabled()
    outbox = get_interpretation_outbox()
    setup_graceful_shutdown()
    health_port = args.health_port if args.health_port is not None else int(os.environ.get("HEALTH_PORT", "0"))
    if health_port > 0:
        start_health_server(health_port)

    api_base = args.api_base.rstrip("/")
    cache: dict = {}  # TTL cache for knowledge and linguistic registry
    # Queue polling is gated + backed off (>= 120 s idle, jitter, Retry-After / poll_after_sec, rowid cursor); the other
    # phases below still run every cycle.
    queue_poller = InterpretQueuePoller(
        lambda path: api_request_with_retry(api_base, "GET", path, timeout=15),
        limit=args.queue_limit,
        cooldown_remaining=free_tier_cooldown_remaining,
        error_types=(APIError,),
    )
    print("Interpretation worker started (no create/render)")
    print(f"API: {api_base}")
    print(f"Delay: {delay}s between cycles. Backfill: {'off' if args.no_backfill else 'on'}. Generate: {'off' if args.no_generate else 'on'}\n")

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
        if api_base and use_buffers:
            # Send what the local buffers hold if it is due and the shared D1 write budget allows (else it stays
            # buffered; interpretation itself is local, so the loop keeps working either way).
            flush_all(api_base)
            idle = idle_when_exhausted()
            if idle > 0:
                logger.info("D1 write budget used up / backing off: sleeping %.0fs", idle)
                time.sleep(idle)
        try:
            # 1) Process queue: GET pending → interpret → PATCH result
            items = prioritize_language(queue_poller.poll(), lambda item: item.get("prompt"))
            linguistic_registry = (
                _cached_fetch("linguistic", cache, CACHE_TTL_SECONDS, fetch_linguistic_registry, api_base)
                if api_base else {}
            )
            knowledge = (
                _cached_fetch(
                    "knowledge", cache, CACHE_TTL_SECONDS,
                    get_knowledge_for_creation, None, api_base=api_base,
                )
                if api_base else {}
            )
            for item in items:
                uid = item.get("id")
                prompt = item.get("prompt", "").strip()
                if not uid or not prompt:
                    continue
                try:
                    instruction = interpret_user_prompt(
                        prompt,
                        default_duration=6.0,
                        linguistic_registry=linguistic_registry or None,
                        knowledge=knowledge or None,
                    )
                    payload = instruction.to_api_dict() if hasattr(instruction, "to_api_dict") else instruction.to_dict()
                    api_request_with_retry(
                        api_base, "PATCH", f"/api/interpret/{uid}",
                        data={"instruction": payload},
                        timeout=15,
                    )
                    language_processed(prompt)
                    print(f"[{cycle}] interpreted: {prompt[:50]}…")
                except APIError as e:
                    logger.warning("PATCH /api/interpret/%s failed: %s", uid, e)
                except Exception as e:
                    logger.warning("Interpret failed for %s: %s", prompt[:40], e)

            # 2) Backfill: batch fetch → interpret all → batch POST (reduces round-trips)
            if not args.no_backfill and api_base:
                try:
                    backfill = api_request_with_retry(
                        api_base, "GET", "/api/interpret/backfill-prompts?limit=50",
                        timeout=45,
                    )
                    raw = [p.strip() for p in backfill.get("prompts", []) if p and isinstance(p, str)]
                    prompts = filter_gibberish_prompts(raw, strict=True)
                    prompts = prioritize_language(prompts, str)
                    if use_buffers:
                        prompts = [p for p in prompts if not outbox.seen(p)]  # already decided locally: no re-work, no row
                    if prompts:
                        linguistic_registry = _cached_fetch(
                            "linguistic", cache, CACHE_TTL_SECONDS,
                            fetch_linguistic_registry, api_base,
                        )
                        batch: list[dict] = []
                        backfill_extracted: list[dict] = []
                        local_only = 0
                        for prompt in prompts:
                            try:
                                instruction = interpret_user_prompt(
                                    prompt,
                                    default_duration=6.0,
                                    linguistic_registry=linguistic_registry or None,
                                    knowledge=knowledge or None,
                                )
                                payload = instruction.to_api_dict() if hasattr(instruction, "to_api_dict") else instruction.to_dict()
                                if use_buffers:
                                    # novel by a local check -> outbox (batched POST); otherwise a local JSONL only
                                    verdict = outbox.record(prompt, payload, source="backfill")
                                    if verdict == "dropped":
                                        continue
                                    if verdict == "local":
                                        local_only += 1
                                else:
                                    batch.append({"prompt": prompt, "instruction": payload, "source": "backfill"})
                                extracted = extract_linguistic_mappings(prompt, instruction)
                                for e in extracted:
                                    e["variant_type"] = e.get("variant_type", "synonym")
                                backfill_extracted.extend(extracted)
                                language_processed(prompt)
                            except Exception as e:
                                logger.warning("Backfill interpret failed for %s: %s", prompt[:40], e)
                        if use_buffers:
                            res = outbox.flush(api_base)
                            if res["inserted"] or local_only:
                                print(f"[{cycle}] backfill: {res['inserted']} recorded, {local_only} kept local, {res['queued']} queued")
                            if backfill_extracted:
                                result = post_linguistic_growth(api_base, backfill_extracted)
                                print(f"[{cycle}] backfill linguistic: queued {result.get('queued', 0)} (+{result.get('inserted', 0)} / ~{result.get('updated', 0)})")
                        if batch:
                            try:
                                n = 0
                                for i in range(0, len(batch), 50):  # API caps at 50/request (Workers Paid)
                                    chunk = batch[i : i + 50]
                                    resp = api_request_with_retry(
                                        api_base, "POST", "/api/interpretations/batch",
                                        data={"items": chunk},
                                        timeout=30,
                                    )
                                    n += resp.get("inserted", 0)
                                if n:
                                    print(f"[{cycle}] backfill: {n} interpreted")
                                if backfill_extracted:
                                    try:
                                        result = post_linguistic_growth(api_base, backfill_extracted)
                                        print(
                                            f"[{cycle}] backfill linguistic: "
                                            f"+{result.get('inserted', 0)} / ~{result.get('updated', 0)}"
                                        )
                                    except Exception as e:
                                        logger.warning("Backfill linguistic growth failed: %s", e)
                            except APIError as e:
                                logger.warning("POST /api/interpretations/batch failed: %s", e)
                except APIError as e:
                    logger.warning("GET /api/interpret/backfill-prompts failed: %s", e)

            # 3) Generate & learn: generate prompts (primitives + learned values), interpret, extract, grow
            if not args.no_generate and api_base:
                try:
                    knowledge = _cached_fetch(
                        "knowledge", cache, CACHE_TTL_SECONDS,
                        get_knowledge_for_creation, None, api_base=api_base,
                    )
                    interpretation_prompts = knowledge.get("interpretation_prompts", [])
                    avoid = {
                        p.get("prompt", "").strip()
                        for p in interpretation_prompts
                        if isinstance(p, dict) and p.get("prompt")
                    }
                    linguistic_registry = _cached_fetch(
                        "linguistic", cache, CACHE_TTL_SECONDS,
                        fetch_linguistic_registry, api_base,
                    )
                    raw_generated = generate_interpretation_prompt_batch(
                        5, avoid=avoid, knowledge=knowledge
                    )
                    raw_generated, probe = semantic_probe(raw_generated, avoid)
                    generated = filter_gibberish_prompts(raw_generated, strict=True)
                    all_extracted: list[dict] = []
                    for prompt in generated:
                        try:
                            instruction = interpret_user_prompt(
                                prompt,
                                default_duration=6.0,
                                linguistic_registry=linguistic_registry,
                                knowledge=knowledge or None,
                            )
                            semantic_result(probe, prompt, instruction)
                            payload = instruction.to_api_dict() if hasattr(instruction, "to_api_dict") else instruction.to_dict()
                            if use_buffers:
                                if outbox.record(prompt, payload, source="generate") == "dropped":
                                    continue
                            else:
                                api_request_with_retry(
                                    api_base, "POST", "/api/interpretations",
                                    data={"prompt": prompt, "instruction": payload, "source": "generate"},
                                    timeout=15,
                                )
                            extracted = extract_linguistic_mappings(prompt, instruction)
                            for e in extracted:
                                e["variant_type"] = e.get("variant_type", "synonym")
                            all_extracted.extend(extracted)
                            print(f"[{cycle}] generated: {prompt[:50]}…")
                        except Exception as e:
                            logger.warning("Generate/interpret failed for %s: %s", prompt[:40], e)
                    if use_buffers:
                        outbox.flush(api_base)
                    if all_extracted:
                        result = post_linguistic_growth(api_base, all_extracted)
                        if result.get("inserted", 0) or result.get("updated", 0):
                            print(f"[{cycle}] linguistic growth: +{result.get('inserted', 0)} new, {result.get('updated', 0)} updated")
                    from src.knowledge.loop_authenticity import evaluate_iteration
                    for prompt in generated:
                        auth = evaluate_iteration(
                            source="interpretation",
                            prompt=prompt,
                            recent=list(avoid),
                            knowledge=knowledge,
                            growth_ran=True,
                            growth_added={"linguistic": 1 if all_extracted else 0},
                            worker="interpret",
                        )
                        if not auth["authentic"]:
                            logger.warning(
                                "Inauthentic interpret iteration: novel=%s knowledge=%s",
                                auth["novel_prompt"],
                                auth["knowledge_used"],
                            )
                            break
                    else:
                        if generated:
                            logger.info("Authentic interpret cycle: %s prompts", len(generated))
                except APIError as e:
                    logger.warning("Generate/learn phase failed: %s", e)

        except Exception as e:
            logger.exception("Interpret loop error: %s", e)

        time.sleep(delay)


if __name__ == "__main__":
    run()
