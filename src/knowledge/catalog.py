"""Exact, provenance-preserving registry lookup shared by the planner and inspection tools."""
from __future__ import annotations

import colorsys
import logging
import re
import time
from functools import lru_cache
from pathlib import Path
from threading import Lock
from urllib.parse import urlencode

from . import keyspace as K
from .blend_depth import compute_color_depth
from .static_registry import load_registry_json, static_registry_path

DOMAINS = ("color", "sound", "semantic", "interpretation")
_TARGETS = {"settings": "setting", "themes": "theme", "plots": "tension_curve"}
_WORD = re.compile(r"[^\W_]+")
logger = logging.getLogger(__name__)


def normalize(text):
    return " ".join(_WORD.findall(str(text or "").casefold()))


def acoustic_name(key):
    """One label per acoustic cell, including level and zero-crossing rate."""
    amp, band, flat, attack, zcr = K.parse_sound_v2_key(key)
    pitch = ("Sub Bass", "Bass", "Low Mid", "Mid", "Upper Mid", "Presence", "High", "Air")[band]
    texture = K.SOUND_V2_FLAT_LABELS[flat].replace("_", " ").title()
    onset = K.SOUND_V2_ATTACK_LABELS[attack].title()
    rate = K.SOUND_V2_ZCR_LABELS[zcr].title()
    return f"{onset} {texture} {pitch} Level {amp + 1} {rate} Crossings"


def color_name(rgb):
    h, s, v = colorsys.rgb_to_hsv(*(x / 255 for x in rgb))
    hue = ("Red", "Orange", "Yellow", "Lime", "Green", "Sea Green", "Cyan", "Azure",
           "Blue", "Violet", "Magenta", "Rose")[round(h * 12) % 12]
    if s < 0.09:
        hue = "Gray"
    shade = "Dark" if v < .4 else "Pale" if s < .35 and v > .75 else "Muted" if s < .6 else "Vivid"
    return f"{shade} {hue} RGB {rgb[0]} {rgb[1]} {rgb[2]}"


def describe(domain, row, source):
    """Derive names on read for old and new entries without rewriting D1 history."""
    key = str(row.get("key") or row.get("entry_key") or "").strip()
    if not key:
        raise ValueError("Missing registry key")
    aspect = str(row.get("target") or "")
    target = _TARGETS.get(aspect, aspect)
    aliases = [key, row.get("name")]
    if isinstance(row.get("aliases"), list):
        aliases.extend(row["aliases"])
    if domain == "color":
        rgb = [max(0, min(255, round(float(row[c])))) for c in "rgb"]
        name = color_name(rgb)
        recipe = {"rgb": rgb, "hex": "#%02X%02X%02X" % tuple(rgb)}
        aliases.extend((recipe["hex"], "RGB " + " ".join(map(str, rgb))))
    elif domain == "sound":
        if key.startswith("s2."):
            name = acoustic_name(key)
            recipe = K.sound_v2_cell_summary(key)
            aliases.append(recipe["cell_id"])
        else:
            from ..audio.pairing import entry_primitive
            primitive = entry_primitive(row)
            amp = row.get("amplitude")
            amp = float(amp if amp is not None else row.get("weight") or .5)
            if not 0 <= amp <= 1:
                raise ValueError("Invalid amplitude")
            name = f"{primitive.title()} at {round(amp * 100)} Percent"
            recipe = {"primitive": primitive, "amplitude": amp, "tone": row.get("tone"),
                      "timbre": row.get("timbre")}
    else:
        value = str(row.get("value") or key).strip()
        if not target or not normalize(value):
            raise ValueError("Missing language mapping")
        label = normalize(value).title()
        if domain == "semantic":
            name = f"{normalize(target).title()} {label}"
            aliases.append(value)
        else:
            name = f"{normalize(key).title()} means {label} ({normalize(target)})"
        recipe = {"target": target, "value": value}
    aliases = list(dict.fromkeys(str(a) for a in aliases if a and a != name))
    return {"domain": domain, "id": ":".join(filter(None, (domain, aspect, key))), "key": key, "target": target,
            "name": name, "aliases": aliases, "source": source, "recipe": recipe}


class Catalog:
    def __init__(self):
        self.index = {}
        self.width = 1

    def add(self, domain, row, source):
        try:
            entry = describe(domain, row, source)
        except (ValueError, TypeError, OverflowError, KeyError):
            return
        for alias in [entry["name"], *entry["aliases"], entry["id"]]:
            term = normalize(alias)
            if not term:
                continue
            self.width = max(self.width, len(term.split()))
            self.index.setdefault(term, {})[entry["id"]] = entry

    def matches(self, prompt):
        words = list(_WORD.finditer(prompt))
        for i, start in enumerate(words):
            term = ""
            for end in words[i:i + self.width]:
                term = (term + " " + end[0].casefold()).strip()
                for entry in self.index.get(term, {}).values():
                    yield entry, start.start(), end.end()


def sound_entry(hit):
    """Use the identical sound recipe in WAV examples and production video."""
    entry = {**hit["recipe"], "key": hit["key"], "name": hit["name"]}
    if entry.get("primitive"):
        entry["timbre"] = entry["primitive"]
    return entry


def resolve(prompt, catalogs):
    """Longest phrase per domain and target. Preserve competing IDs as ambiguities."""
    groups = {}
    for catalog in catalogs:
        for entry, start, end in catalog.matches(prompt):
            group = (entry["domain"], entry["target"], start, end)
            groups.setdefault(group, {})[entry["id"]] = entry
    results, used = [], {}
    for domain, target, start, end in sorted(groups, key=lambda k: (k[2] - k[3], k[2])):
        occupied = used.setdefault((domain, target), set())
        if not occupied.isdisjoint(range(start, end)):
            continue
        occupied.update(range(start, end))
        entries = groups[domain, target, start, end]
        if domain == "color" and start and prompt[start - 1] == "#" and end - start == 6:
            start -= 1
        match = {"domain": domain, "target": target, "span": [start, end], "text": prompt[start:end]}
        # Semantic aliases also index their value. Adding "Deep Orbit" for
        # space should not make literal "space" ambiguous when recipes agree.
        equivalent_setting = (domain == "semantic" and target == "setting"
                              and len({e["recipe"]["value"] for e in entries.values()}) == 1)
        reserved = [e for e in entries.values() if e["source"] == "origin"
                    and (domain in ("color", "sound") or equivalent_setting)
                    and e["key"] == normalize(match["text"])]
        if reserved:
            entries = {e["id"]: e for e in reserved}
        if len(entries) != 1:
            results.append({**match, "confidence": 0, "candidates": sorted(entries)[:10]})
            continue
        entry = next(iter(entries.values()))
        recipe = entry["recipe"]
        if domain == "color":
            parents = compute_color_depth(*recipe["rgb"])
        elif domain == "sound":
            parents = recipe.get("bins") or [recipe["primitive"]]
        else:
            parents = [recipe["value"]]
        results.append({**entry, **match, "parents": parents, "confidence": 1})
    # A qualifier such as "Deep Ocean Blue" must not also request an ocean setting.
    labels = [m["span"] for m in results if m["domain"] in ("color", "sound")]
    return sorted((m for m in results if m["domain"] in ("color", "sound") or not any(
        start <= m["span"][0] and m["span"][1] <= end and [start, end] != m["span"]
        for start, end in labels)), key=lambda m: m["span"])


@lru_cache(maxsize=16)
def _local(path: Path, domain, aspect, mtime, size):
    catalog = Catalog()
    for row in load_registry_json(path, dict).get("entries", []):
        if not isinstance(row, dict):
            continue
        if path.name == "static_sound_v2.json" and not row.get("count"):
            continue
        catalog.add(domain, {**row, "target": aspect}, "local")
    return catalog


def local_catalogs(config):
    from .narrative_registry import NARRATIVE_ASPECTS, narrative_registry_path

    files = [(static_registry_path(config, kind), kind.split("_")[0], "")
             for kind in ("color", "sound", "sound_v2")]
    files.extend((narrative_registry_path(config, a["id"]), "semantic", a["id"])
                 for a in NARRATIVE_ASPECTS)
    for path, domain, aspect in files:
        try:
            stat = path.stat()
            yield _local(path, domain, aspect, stat.st_mtime_ns, stat.st_size)
        except (OSError, ValueError, RuntimeError):
            continue


class RemoteCatalog:
    """Append via rowid seeks. Periodically rebuild to pick up deletions and edits."""
    def __init__(self):
        self.lock = Lock()
        self.catalog = Catalog()
        self.pending = Catalog()
        self.cursors = dict.fromkeys(DOMAINS, 0)
        self.next_check = self.rebuild_at = 0
        self.warning = None

    def lookup(self, base, prompt, catalogs):
        from ..api_client import APIError, api_request

        with self.lock:
            now = time.monotonic()
            if now >= self.next_check:
                if self.pending is None and now >= self.rebuild_at:
                    self.pending = Catalog()
                    self.cursors = dict.fromkeys(DOMAINS, 0)
                self.next_check = now + 60
                try:
                    for _ in range(32):
                        page = api_request(base, "GET", "/api/knowledge/catalog?" + urlencode(self.cursors),
                                           timeout=5)
                        for domain in DOMAINS:
                            for row in page["rows"][domain]:
                                (self.pending or self.catalog).add(domain, row, "api")
                                self.cursors[domain] = row["cursor"]
                        if not page["more"]:
                            if self.pending is not None:
                                self.catalog, self.pending = self.pending, None
                                self.rebuild_at = now + 3600
                            self.warning = None
                            break
                        if time.monotonic() - now > 4:
                            self.next_check = 0
                            self.warning = "Registry refresh in progress. Some names may be missing."
                            break
                    else:
                        self.next_check = 0
                        self.warning = "Registry refresh in progress. Some names may be missing."
                except (APIError, RuntimeError, OSError, KeyError, TypeError, ValueError) as exc:
                    logger.warning("Registry refresh failed (%s)", type(exc).__name__)
                    self.warning = "Registry refresh failed. Using cached or local entries."
            # A cold start may span several requests. Never replace a warm
            # snapshot with an incomplete rebuild.
            active = self.catalog if self.catalog.index else self.pending or self.catalog
            return resolve(prompt, [*catalogs, active]), self.warning


@lru_cache(maxsize=2)
def remote_catalog(base):
    return RemoteCatalog()


@lru_cache(maxsize=1)
def origins():
    from ..audio.pairing import primitive_sound_entry
    from ..interpretation.language_standard import BUILTIN_LINGUISTIC
    from .blend_depth import COLOR_ORIGIN_PRIMITIVES, SOUND_ORIGIN_PRIMITIVES
    from .origins import NARRATIVE_ORIGINS

    catalog = Catalog()
    for key, (r, g, b) in COLOR_ORIGIN_PRIMITIVES:
        catalog.add("color", dict(key=key, r=r, g=g, b=b), "origin")
    for key in SOUND_ORIGIN_PRIMITIVES:
        catalog.add("sound", dict(primitive_sound_entry(key), key=key), "origin")
    for aspect, values in NARRATIVE_ORIGINS.items():
        target = {"tone": "mood", "tension_curve": "plots"}.get(aspect, aspect)
        for value in values:
            if isinstance(value, str):
                catalog.add("semantic", dict(key=value.lower(), value=value, target=target), "origin")
    for target, mappings in BUILTIN_LINGUISTIC.items():
        for key, value in mappings.items():
            catalog.add("interpretation", dict(key=key, value=value, target=target), "origin")
    return catalog


def lookup_prompt(prompt, config, knowledge, linguistic):
    """Merge snapshots and local files with the full feed. Never send a prompt to D1."""
    snapshot = Catalog()
    for key, row in (knowledge.get("static_colors") or {}).items():
        snapshot.add("color", {**row, "key": key}, knowledge.get("_color_source", "snapshot"))
    for name, row in (knowledge.get("color_by_name") or {}).items():
        if row.get("key") and row["key"] not in (knowledge.get("static_colors") or {}):
            snapshot.add("color", {**row, "name": name}, knowledge.get("_color_source", "snapshot"))
    for row in knowledge.get("static_sound") or []:
        snapshot.add("sound", row, knowledge.get("_sound_source", "snapshot"))
    for aspect, rows in (knowledge.get("narrative") or {}).items():
        for row in rows:
            if isinstance(row, dict):
                snapshot.add("semantic", {**row, "target": aspect}, knowledge.get("_narrative_source", "snapshot"))
    for target, mappings in (linguistic or {}).items():
        for span, value in mappings.items():
            snapshot.add("interpretation", {"target": target, "key": span, "value": value}, "api")
    for row in config.get("registry_mappings", []):
        if row.get("domain") in DOMAINS:
            snapshot.add(row["domain"], row, "config")
    catalogs = [origins(), snapshot, *local_catalogs(config)]
    base = str(config.get("api_base") or config.get("API_BASE") or "").rstrip("/")
    if base:
        return remote_catalog(base).lookup(base, prompt, catalogs)
    return resolve(prompt, catalogs), None
