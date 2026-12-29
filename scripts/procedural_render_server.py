#!/usr/bin/env python3
"""
HTTP render service for Video AI engine=procedural|enhanced|photoreal.

POST /plan accepts the same inputs and returns a preview plus a short-lived plan ID.
POST /render  JSON {
  prompt, duration_seconds?, width?, height?, fps?, seed?, plan_id?,
  engine?: "procedural"|"enhanced"|"photoreal",
  quality?: "draft"|"standard"|"high",
  film_look?: bool
}
  → video/mp4 bytes

GET /health → {"ok":true,"service":"procedural-render","engines":[...]}

Auth: when MOTION_API_SECRET / API_SECRET is set, require
  Authorization: Bearer <secret> or X-Motion-Api-Key: <secret>.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from collections import OrderedDict
from copy import deepcopy
from threading import Lock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from src.config import load_config
from src.pipeline import generate_full_video
from src.procedural import ProceduralVideoGenerator

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")


def _secret() -> str:
    return (os.environ.get("MOTION_API_SECRET") or os.environ.get("API_SECRET") or "").strip()


def _authorized(handler: BaseHTTPRequestHandler) -> bool:
    secret = _secret()
    if not secret:
        return True
    auth = handler.headers.get("Authorization") or ""
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    key = (handler.headers.get("X-Motion-Api-Key") or "").strip()
    return bearer == secret or key == secret


# Only an opaque ID returns from the browser. Never deserialize client-authored layers.
PLAN_TTL_SECONDS = 900
_MAX_PLANS = 64
_plans = OrderedDict()
_plan_lock = Lock()


def _cache_plan(plan, config):
    with _plan_lock:
        _plans[plan.plan_id] = (time.monotonic() + PLAN_TTL_SECONDS, plan, config)
        while len(_plans) > _MAX_PLANS:
            _plans.popitem(last=False)


def _load_plan(plan_id):
    with _plan_lock:
        entry = _plans.get(plan_id)
        if not entry or entry[0] <= time.monotonic():
            _plans.pop(plan_id, None)
            return None
        return deepcopy(entry[1:])


class ProceduralRenderHandler(BaseHTTPRequestHandler):
    server_version = "MotionProceduralRender/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        logger.info("%s - %s", self.address_string(), fmt % args)

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/health"):
            self._send_json(
                200,
                {
                    "ok": True,
                    "service": "procedural-render",
                    "engines": ["procedural", "enhanced", "photoreal"],
                },
            )
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path not in ("/render", "/plan"):
            self._send_json(404, {"error": "Not found"})
            return
        if not _authorized(self):
            self._send_json(401, {"error": "Unauthorized"})
            # On Windows closing a socket with unread POST bytes can reset it
            # before the 401 reaches the caller. Never parse or process this body.
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if 0 < length <= 16384:
                    self.connection.settimeout(.25)
                    self.rfile.read(length)
            except (OSError, ValueError):
                pass
            return
        length = int(self.headers.get("Content-Length") or "0")
        if length > 1024 * 1024:
            self._send_json(413, {"error": "Request too large"})
            return
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._send_json(400, {"error": "Invalid JSON"})
            return
        if not isinstance(body, dict):
            self._send_json(400, {"error": "Expected JSON object"})
            return

        prompt = str(body.get("prompt") or "").strip()
        recipe = body.get("recipe") if isinstance(body.get("recipe"), dict) else None
        meta = recipe.get("meta") if recipe and isinstance(recipe.get("meta"), dict) else {}
        if not prompt:
            prompt = str(meta.get("prompt") or body.get("title") or "").strip()
        if not prompt:
            self._send_json(400, {"error": "Missing prompt"})
            return

        if len(prompt) > 2000:
            self._send_json(400, {"error": "Prompt exceeds 2000 characters"})
            return
        try:
            duration = float(body.get("duration_seconds") or body.get("durationSec") or 6)
        except (TypeError, ValueError):
            self._send_json(400, {"error": "Invalid duration"})
            return
        duration = max(0.5, min(duration, 60.0))
        seed = body.get("seed")
        try:
            seed_i = int(seed) if seed is not None else None
        except (TypeError, ValueError):
            seed_i = None

        engine = str(
            body.get("engine")
            or body.get("render_engine")
            or meta.get("engine")
            or "procedural"
        ).strip().lower()
        if engine == "realistic":
            engine = "photoreal"
        if engine not in ("procedural", "enhanced", "photoreal"):
            engine = "procedural"

        config = load_config(None)
        config["generation_mode"] = "production"
        if os.environ.get("API_BASE"):
            config["api_base"] = os.environ["API_BASE"].strip().rstrip("/")
        config.setdefault("output", {})
        config.setdefault("render", {})
        config["render"]["engine"] = engine
        if body.get("film_look") is True or engine in ("enhanced", "photoreal"):
            config["render"]["film_look"] = True

        quality = body.get("quality") or meta.get("quality")
        if quality:
            config["output"]["quality"] = str(quality)
        elif engine in ("enhanced", "photoreal") and not body.get("width") and not meta.get("width"):
            config["output"]["quality"] = "standard"

        try:
            for key, limit in (("width", 4096), ("height", 4096), ("fps", 120)):
                value = body.get(key) or meta.get(key)
                if value is not None:
                    if not 1 <= int(value) <= limit:
                        raise ValueError(key)
                    config["output"][key] = int(value)
        except (ValueError, TypeError, OverflowError):
            self._send_json(400, {"error": "Invalid output dimensions or frame rate"})
            return

        try:
            if path == "/plan":
                generator = ProceduralVideoGenerator(config=config)
                plan = generator.prepare(prompt, duration, seed_i)
                preview = plan.preview()
                _cache_plan(plan, config)
                self._send_json(200, {"plan": preview, "expiresIn": PLAN_TTL_SECONDS})
                return
            if "plan_id" in body:
                plan_id = body["plan_id"]
                cached = _load_plan(plan_id) if isinstance(plan_id, str) else None
                if cached is None:
                    self._send_json(409, {"error": "Scene plan expired. Plan again before rendering."})
                    return
                plan, config = cached
                if (prompt, duration, engine, seed_i) != (plan.prompt, plan.duration, plan.spec.render_engine, plan.seed):
                    self._send_json(409, {"error": "Scene inputs changed. Plan again before rendering."})
                    return
                generator = ProceduralVideoGenerator(config=config, plan=plan)
            else:
                # Backwards-compatible direct requests still use the shared planner.
                generator = ProceduralVideoGenerator(config=config)
                generator.prepare(prompt, duration, seed_i)
            with tempfile.TemporaryDirectory(prefix="motion-proc-") as tmp:
                out_path = Path(tmp) / "out.mp4"
                path_out = generate_full_video(
                    prompt,
                    duration,
                    generator=generator,
                    output_path=out_path,
                    config=config,
                    seed=seed_i,
                )
                _persist_discoveries(
                    path_out,
                    prompt,
                    getattr(generator, "_last_spec", None),
                    config,
                )
                data = Path(path_out).read_bytes()
        except Exception as e:
            logger.exception("render failed")
            self._send_json(500, {"error": str(e)[:500]})
            return

        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Motion-Engine", engine)
        if generator.last_plan:
            self.send_header("X-Motion-Plan", generator.last_plan.plan_id)
        if generator.last_verification:
            from src.analysis.verification import header_value
            self.send_header("X-Motion-Verification", header_value(generator.last_verification))
        self.end_headers()
        self.wfile.write(data)


def _persist_discoveries(path: Path, prompt: str, spec: Any, config: dict) -> None:
    """Write this video's unique color and sound values into discovery registries."""
    api_base = (os.environ.get("API_BASE") or "").strip().rstrip("/")
    try:
        from src.knowledge.growth_per_instance import grow_all_from_video
        from src.knowledge.narrative_registry import grow_narrative_from_spec
        from src.knowledge.remote_sync import post_all_discoveries

        _added, novel = grow_all_from_video(
            path,
            prompt=prompt,
            config=config,
            sample_every=1,
            window_seconds=1.0,
            collect_novel_for_sync=bool(api_base),
            spec=spec,
            extraction_focus="all",
        )
        _narrative_added, narrative_novel = grow_narrative_from_spec(
            spec,
            prompt=prompt,
            config=config,
            collect_novel_for_sync=bool(api_base),
        )
        if not api_base:
            logger.info("discovery stored locally (API_BASE unset)")
            return
        post_all_discoveries(
            api_base,
            novel.get("static_colors") or [],
            novel.get("static_sound") or [],
            novel,
            narrative_novel if isinstance(narrative_novel, dict) else None,
        )
    except Exception:
        logger.exception("discovery persist failed")


def main() -> None:
    port = int(os.environ.get("PORT") or os.environ.get("HEALTH_PORT") or "8080")
    server = ThreadingHTTPServer(("0.0.0.0", port), ProceduralRenderHandler)
    logger.info("procedural render listening on 0.0.0.0:%s", port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
