"""Shared per-desktop backlog tests. No D1 credentials or production writes."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest
import yaml

from src.knowledge import color_survey, feedback, keyspace, sound_v2


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("DISCOVERY_FEEDBACK_DIR", str(tmp_path / "priorities"))
    monkeypatch.setenv("COLOR_CELLS_DIR", str(tmp_path / "colors"))
    monkeypatch.delenv("API_BASE", raising=False)
    monkeypatch.setattr("src.api_client.api_request", lambda *a, **kw: pytest.fail("network request"))


def record(prompt, reason, bindings=(), status="fail"):
    feedback.capture(prompt, SimpleNamespace(bindings=bindings, warnings=[]),
                     {"status": status, "checks": {reason: {"status": status}}})


def test_limited_retries_and_concurrent_reservations(monkeypatch):
    now = 10000000
    monkeypatch.setattr(feedback.time, "time", lambda: now)
    record("A solid blue frame.", "solid_rgb")
    for _ in range(3):
        record("A solid red frame.", "solid_rgb")
    assert feedback.claim("explorer") == str(0xff0000)
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(feedback.claim, ["explorer"] * 4))
    assert claims.count("255") == 1 and claims.count(None) == 3
    feedback.finish("explorer", "255", True)
    for _ in range(2):
        now += 601
        assert feedback.claim("explorer") == str(0xff0000)
    now += 601
    assert feedback.claim("explorer") is None
    now += feedback.TTL
    assert feedback.priorities() == []


def test_color_retry_uses_existing_slot_and_measures_pixels(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "explorer")
    monkeypatch.setattr(color_survey.SurveySettings, "from_env", lambda: color_survey.SurveySettings(
        tile=16, rows=4, cols=4, fps=4, seconds=1.0))
    record("A solid green frame.", "solid_rgb")
    summary = color_survey.run_survey_iteration(clips=1, sync=False)
    assert summary["targets"] == 64 and summary["verified"] == 64, summary
    assert feedback.priorities()[0]["outcome"] == "hit"


def test_unverified_sound_retry_and_failed_target_precedence(monkeypatch):
    weak = [{"ordinal": 3, "evidence_tier": "observed", "count": 1},
            {"ordinal": 1, "evidence_tier": "verified", "count": 2}]
    monkeypatch.setattr(sound_v2, "_load", lambda config: {"entries": weak})
    assert feedback.sound_targets([7, 8, 9], 3) == ([3, 7, 8], None)
    key = keyspace.sound_v2_ordinal_to_key(2015)
    record("Sound named tin bell.", "sound_cell", [
        {"domain": "sound", "text": "tin bell", "recipe": keyspace.sound_v2_cell_summary(key)}])
    cells, token = feedback.sound_targets([7, 8, 9], 3)
    assert cells == [2015, 7, 8]
    feedback.sound_result(token, [{"v2_key": keyspace.sound_v2_ordinal_to_key(7)}])
    assert feedback.priorities()[0]["outcome"] == "miss"
    assert weak[0]["evidence_tier"] == "observed"


def test_language_privacy_and_semantic_probe():
    prompt = "A personal request in a wooded glade"
    record(prompt, "unmeasured_prompt", [{"domain": "interpretation", "target": "setting",
                                         "value": "forest"}], "unsupported")
    assert "personal" not in json.dumps(feedback.priorities())
    items = ["new brief", prompt]
    assert feedback.prioritize_language(items, str) == [prompt, "new brief"]
    feedback.language_processed(prompt)
    assert feedback.prioritize_language(items, str) == items
    batch, probe = feedback.semantic_probe(["a", "b", "c"], set())
    assert "forest" in batch[0] and len(batch) == 3
    feedback.semantic_result(probe, batch[0], SimpleNamespace(setting="city"))
    assert next(x for x in feedback.priorities() if x["role"] == "semantic")["outcome"] == "miss"


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs FFmpeg")
def test_balanced_probe_runs_offline_without_requeue(monkeypatch):
    monkeypatch.setenv("D1_BUDGET_NAME", "balanced")
    record("A blue ball bounces twice to the right.", "direction")
    feedback.balanced_probe(1)
    assert feedback.priorities()[0]["attempts"] == 0
    feedback.balanced_probe(8)
    rows = feedback.priorities()
    assert len(rows) == 1 and rows[0]["outcome"] == "hit"


def test_off_switch_and_bound(monkeypatch):
    monkeypatch.setattr(feedback, "LIMIT", 2)
    for name in ("green", "blue", "red"):
        record(f"A solid {name} frame.", "solid_rgb")
    assert len(feedback.priorities()) == 2
    monkeypatch.delenv("DISCOVERY_FEEDBACK_DIR")
    assert not feedback.priorities()
    assert feedback.sound_targets([7], 1) == ([7], None)


def test_compose_shares_one_local_backlog():
    compose = yaml.safe_load((Path(__file__).parents[1] / "docker-compose.local.yml").read_text(encoding="utf-8"))
    for role in ("webjobs", "procedural-render", "explorer", "balanced", "interpret", "sound"):
        service = compose["services"][role]
        assert "/app/knowledge/feedback" in service["environment"]["DISCOVERY_FEEDBACK_DIR"]
        assert "./knowledge:/app/knowledge" in service["volumes"]
