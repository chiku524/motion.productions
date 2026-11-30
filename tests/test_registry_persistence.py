"""Local registry persistence: seeding is idempotent, writes are atomic, per-clip caching merges with other writers."""
import json

from src.knowledge import growth_per_instance as g
from src.knowledge.static_registry import (
    STATIC_COLOR_PRIMITIVES,
    load_static_registry,
    save_static_registry,
    static_registry_path,
)


def _cfg(tmp_path):
    return {"output": {"dir": str(tmp_path / "output")}}


def test_seeding_twice_adds_nothing_and_does_not_inflate_counts_or_sources(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(g, "_SEEDED_DIRS", set())
    g.ensure_static_primitives_seeded(cfg)
    first = json.loads(static_registry_path(cfg, "sound").read_text())
    monkeypatch.setattr(g, "_SEEDED_DIRS", set())  # force the full path again (new process)
    g.ensure_static_primitives_seeded(cfg)
    second = json.loads(static_registry_path(cfg, "sound").read_text())
    assert first["entries"] == second["entries"]
    colors = load_static_registry("color", cfg)["entries"]
    assert max(e["count"] for e in colors) == 1 and colors
    assert len(colors) <= len(STATIC_COLOR_PRIMITIVES)


def test_seeding_for_d1_reseed_still_emits_every_payload(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(g, "_SEEDED_DIRS", set())
    g.ensure_static_primitives_seeded(cfg)
    out_c, out_s = [], []
    g.ensure_static_primitives_seeded(cfg, out_colors=out_c, out_sounds=out_s, force_novel=True)
    assert len(out_c) == len(STATIC_COLOR_PRIMITIVES) and out_s


def test_sound_sources_are_capped(tmp_path):
    cfg = _cfg(tmp_path)
    snd = {"amplitude": 0.42, "tone": "mid", "timbre": "hum"}
    for i in range(20):
        g.ensure_static_sound_in_registry(snd, source_prompt=f"p{i}", config=cfg)
    (e,) = [x for x in load_static_registry("sound", cfg)["entries"] if x["key"] == g._static_sound_key(snd)]
    assert e["count"] == 20 and len(e["sources"]) == g.MAX_SOURCES


def test_cached_clip_merges_with_entries_another_container_wrote(tmp_path):
    cfg = _cfg(tmp_path)
    red = {"r": 250, "g": 5, "b": 5, "opacity": 1.0}
    g.ensure_static_color_in_registry(red, source_prompt="seed", config=cfg)
    cache: dict = {}
    out: list = []
    g.ensure_static_color_in_registry(red, source_prompt="clip", config=cfg, registry_cache=cache)
    g.ensure_static_color_in_registry({"r": 10, "g": 200, "b": 10}, source_prompt="clip", config=cfg,
                                      registry_cache=cache, out_novel=out)
    # Meanwhile another container adds a colour and bumps red on disk.
    g.ensure_static_color_in_registry({"r": 10, "g": 10, "b": 240}, source_prompt="other", config=cfg)
    g.ensure_static_color_in_registry(red, source_prompt="other", config=cfg)
    g.flush_static_cache(cache, cfg)
    by_key = {e["key"]: e for e in load_static_registry("color", cfg)["entries"]}
    assert len(by_key) == 3  # nobody's new colour was lost
    assert by_key[g._static_color_key(red)]["count"] == 3  # 1 seed + 1 other + 1 ours
    assert len(out) == 1


def test_save_is_atomic_and_leaves_no_temp_files(tmp_path):
    cfg = _cfg(tmp_path)
    save_static_registry("color", {"entries": [{"key": "k"}], "count": 1}, cfg)
    p = static_registry_path(cfg, "color")
    assert [x.name for x in p.parent.iterdir()] == [p.name]
    assert load_static_registry("color", cfg)["entries"] == [{"key": "k"}]
