"""Opacity survey: cell maths, recovery from decoded composites, queue, end-to-end clip, and the survey hand-off."""
from __future__ import annotations

import numpy as np
import pytest

from src.knowledge import color_survey as cs
from src.knowledge import opacity_survey as osv
from src.knowledge.opacity_plane import ALPHA_LEVELS, RGB_BINS, SPACE_SIZE, OpacityPlane, cell_id

pytestmark = pytest.mark.skipif(
    pytest.importorskip("imageio_ffmpeg", reason="needs imageio-ffmpeg") is None, reason="ffmpeg"
)


def test_cell_roundtrip_matches_opacity_plane_ids():
    ids = np.array([0, 1, RGB_BINS - 1, RGB_BINS, SPACE_SIZE - 1, 123_456], dtype=np.int64)
    bins, level = osv.decode_cells(ids)
    assert np.array_equal(osv.encode_cells(bins, level), ids)
    colour, alpha = osv.cell_centres(ids)
    for i, cid in enumerate(ids):
        # the bin centre at the level centre is inside the same opacity_plane cell
        assert cell_id(*colour[i].astype(int), int(round(alpha[i] * 255))) == cid


def test_recovery_uses_only_decoded_pixels_and_fails_at_very_low_alpha():
    rng = np.random.default_rng(1)
    ids = rng.integers(0, SPACE_SIZE, 20_000).astype(np.int64)
    colour, alpha = osv.cell_centres(ids)
    rec = osv.recover_cells(osv.composite(colour, alpha, 0.0), osv.composite(colour, alpha, 255.0))
    _, level = osv.decode_cells(ids)
    ok = rec == ids
    assert ok[level >= 2].all()               # every cell from alpha level 2 up is recoverable
    assert ok[level == 0].mean() < 0.1        # ~3% alpha: 8-bit video cannot tell colours apart
    assert 0.85 < ok.mean() < 0.95


def test_queue_is_disjoint_and_skips_covered_and_attempted(tmp_path):
    p = OpacityPlane(tmp_path)
    a = osv.OpacityQueue(p, 0, 2).next_cells(500)
    b = osv.OpacityQueue(p, 1, 2).next_cells(500)
    assert len(a) == len(b) == 500 and not set(a.tolist()) & set(b.tolist())
    p2 = OpacityPlane(tmp_path / "x")
    q = osv.OpacityQueue(p2, 0, 1)
    first = q.order[:10]
    p2.mark("verified", first[:5])
    q.mark_attempted(first[5:])
    q.cursor = 0
    assert not set(q.next_cells(20).tolist()) & set(first.tolist())


def test_clip_verifies_into_plane_and_parks_unrecoverable(tmp_path):
    p = OpacityPlane(tmp_path)
    q = osv.OpacityQueue(p, 0, 1)
    res = osv.run_opacity_clip(p, q)
    assert res.profile == "lossless" and res.targets == osv.SLOTS
    assert res.verified + res.unrecoverable == res.targets
    assert 0.8 < res.verified / res.targets < 0.98
    reloaded = OpacityPlane(tmp_path).counts()
    assert reloaded["verified"] == res.verified == reloaded["covered"]
    assert sum(reloaded["per_alpha_level"]) == res.verified and len(reloaded["per_alpha_level"]) == ALPHA_LEVELS
    # nothing from the first clip is offered again (verified or parked)
    q2 = osv.OpacityQueue(p, 0, 1)
    q2.cursor = 0
    again = q2.next_cells(osv.SLOTS)
    assert not OpacityPlane(tmp_path).covered_mask(again).any()
    assert not (set(again.tolist()) & set(q.order[: q.cursor].tolist()))


def test_exhausted_exact_survey_hands_off_to_opacity_and_still_syncs(tmp_path, monkeypatch):
    monkeypatch.setenv("COLOR_CELLS_DIR", str(tmp_path))
    monkeypatch.setenv("CONTAINER_INDEX", "0")
    monkeypatch.setenv("CONTAINER_COUNT", "1")
    monkeypatch.setenv("LOOP_OPACITY_SURVEY_CLIPS", "1")
    monkeypatch.setattr(cs, "run_survey_clip", lambda *a, **k: None)  # exact stride exhausted
    calls = []
    import src.knowledge.color_sync as sync

    monkeypatch.setattr(sync, "maybe_sync", lambda store, api, clips_done=0: calls.append(clips_done) or {"status": "not_due"})
    out = cs.run_survey_iteration("https://api.example", clips=1)
    assert out["exhausted"] and calls == [0], "sync must still run when no clip was surveyed"
    assert out["opacity"]["clips"] == 1 and out["opacity"]["verified"] > 0

    monkeypatch.setenv("LOOP_OPACITY_SURVEY", "0")
    assert "opacity" not in cs.run_survey_iteration("", clips=1, sync=False)
