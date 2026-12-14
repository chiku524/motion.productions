"""
Opacity survey: render-verified coverage of the ``color.L1.a4o`` opacity plane (5-bit RGB x 16 alpha levels).

A decoded RGB video has no alpha channel, so a colour at an opacity cannot be read from one pixel. The survey
uses the design in docs/EXHAUSTIVE_REGISTRY_PLAN.md section 4.6 ("T2, render-verified"), made stricter:

* Every target cell (colour bin, alpha level) is drawn as TWO flat tiles: the bin-centre colour composited at the
  level-centre alpha over a black backdrop and over a white backdrop, with the renderer's own "over" compositing
  (``bg * (1 - a) + fg * a``, clipped and truncated to uint8 as in ``procedural/renderer.py``).
* The clip is encoded with the lossless survey profile and decoded again.
* From the two decoded tile medians ALONE the cell is recovered: ``a = 1 - mean(white - black) / 255`` and
  ``colour = black / a``. The target is ``verified`` only when the recovered colour bin and alpha level equal the
  target. Nothing about the target is read back from the renderer, so a verified cell is one that 8-bit video can
  actually carry and tell apart from its neighbours.

Low alpha levels are physically hard to tell apart in 8-bit video (at alpha ~3% a colour channel only has about 9
distinct composite values), so about 10% of the plane cannot be verified this way; those cells are tried once
(the lossless round trip is deterministic) and parked in a local ``opacity_attempted.bits`` plane.

Survey clips are never published and write nothing to D1 themselves. Counts reach D1 through ``axes_sync``.
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .color_cells import _FileLock, atomic_write_bytes, worker_identity
from .color_tiles import grid_tile_colors
from .opacity_plane import ALPHA_LEVELS, PLANE_BYTES, RGB_BINS, RGB_BITS, SPACE_SIZE, OpacityPlane

logger = logging.getLogger(__name__)

PERM_SEED = 0x0A40  # fixed: every container walks the same permutation, split by stride
TILE = 32
GRID = 16                 # 16 x 16 tiles per frame -> 128 (black, white) pairs
FPS = 24
FRAMES = 24
PAIRS_PER_FRAME = GRID * GRID // 2
SLOTS = PAIRS_PER_FRAME * FRAMES   # 3,072 cells per 1 s clip -> 171 clips for the whole plane
_SHIFT = 8 - RGB_BITS


def survey_enabled() -> bool:
    """On by default wherever the exact-colour survey runs; LOOP_OPACITY_SURVEY=0 turns it off."""
    return (os.environ.get("LOOP_OPACITY_SURVEY") or "1").strip().lower() not in ("0", "false", "off", "no")


# ---------------------------------------------------------------------------------------------------------------
# cell <-> (rgb bin, alpha level)
# ---------------------------------------------------------------------------------------------------------------
def decode_cells(ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """ids -> (bins (N, 3) in 0..31, alpha levels (N,) in 0..15)."""
    ids = np.asarray(ids, dtype=np.int64)
    level = ids // RGB_BINS
    rgb = ids % RGB_BINS
    mask = (1 << RGB_BITS) - 1
    bins = np.stack([(rgb >> (2 * RGB_BITS)) & mask, (rgb >> RGB_BITS) & mask, rgb & mask], axis=-1)
    return bins, level


def encode_cells(bins: np.ndarray, level: np.ndarray) -> np.ndarray:
    bins = np.asarray(bins, dtype=np.int64)
    rgb = (bins[..., 0] << (2 * RGB_BITS)) | (bins[..., 1] << RGB_BITS) | bins[..., 2]
    return np.asarray(level, dtype=np.int64) * RGB_BINS + rgb


def cell_centres(ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Bin-centre colour (N, 3) as float and level-centre alpha (N,) in [0, 1]."""
    bins, level = decode_cells(ids)
    colour = (bins << _SHIFT) + (1 << (_SHIFT - 1))           # 4, 12, ..., 252
    alpha = ((level << 4) + 8) / 255.0                        # 8/255, 24/255, ..., 248/255
    return colour.astype(np.float64), alpha.astype(np.float64)


def composite(colour: np.ndarray, alpha: np.ndarray, backdrop: float) -> np.ndarray:
    """The renderer's Porter-Duff over onto a flat backdrop, truncated to uint8 like ``renderer.py``."""
    a = np.asarray(alpha, dtype=np.float64)[..., None]
    out = backdrop * (1.0 - a) + np.asarray(colour, dtype=np.float64) * a
    return np.clip(out, 0, 255).astype(np.uint8)


def recover_cells(black: np.ndarray, white: np.ndarray) -> np.ndarray:
    """Cell ids from decoded (N, 3) composites over black and white. Uses only the decoded pixels."""
    k = black.astype(np.float64) + 0.5   # undo the truncation bias
    w = white.astype(np.float64) + 0.5
    a = 1.0 - (w - k).mean(axis=-1) / 255.0
    a = np.clip(a, 0.0, 1.0)
    colour = np.where(a[:, None] > 1e-6, k / np.maximum(a[:, None], 1e-6), 0.0)
    bins = np.clip(np.floor(colour), 0, 255).astype(np.int64) >> _SHIFT
    level = np.clip(np.floor(a * 255.0), 0, 255).astype(np.int64) >> 4
    return encode_cells(bins, level)


# ---------------------------------------------------------------------------------------------------------------
# work queue (deterministic permutation, disjoint stride per container, one pass)
# ---------------------------------------------------------------------------------------------------------------
class OpacityQueue:
    def __init__(self, plane: OpacityPlane, index: int | None = None, count: int | None = None):
        self.plane = plane
        self.index, self.count = worker_identity(index, count)
        self.order = np.random.default_rng(PERM_SEED).permutation(SPACE_SIZE).astype(np.int64)
        self._path = plane.dir / f"opacity_cursor_{self.index}of{self.count}.json"
        self._attempted_path = plane.dir / "opacity_attempted.bits"
        self.cursor = self._load()

    def _load(self) -> int:
        import json

        try:
            return max(0, int(json.loads(self._path.read_text(encoding="utf-8")).get("next", 0)))
        except (OSError, ValueError, AttributeError):
            return 0

    def save_cursor(self) -> None:
        import json

        atomic_write_bytes(self._path, json.dumps({"next": self.cursor, "stride": [self.index, self.count]}).encode())

    def attempted(self) -> np.ndarray:
        try:
            raw = self._attempted_path.read_bytes()
            if len(raw) == PLANE_BYTES:
                return np.frombuffer(raw, dtype=np.uint8).copy()
        except OSError:
            pass
        return np.zeros(PLANE_BYTES, dtype=np.uint8)

    def mark_attempted(self, ids: np.ndarray) -> None:
        ids = np.asarray(ids, dtype=np.int64)
        if ids.size == 0:
            return
        with _FileLock(self.plane.dir / "store.lock"):
            p = self.attempted()
            np.bitwise_or.at(p, ids >> 3, (1 << (ids & 7)).astype(np.uint8))
            atomic_write_bytes(self._attempted_path, p.tobytes())

    def positions_left(self) -> int:
        return max(0, (SPACE_SIZE - self.index + self.count - 1) // self.count - self.cursor)

    def next_cells(self, n: int) -> np.ndarray:
        """Next ``n`` cells of this stride that are neither covered nor already tried (consumes the cursor)."""
        cov = self.plane.covered_plane()
        tried = self.attempted()
        skip = cov | tried
        out: list[np.ndarray] = []
        got = 0
        j = self.cursor
        step = 8192
        while got < n:
            pos = self.index + self.count * np.arange(j, j + step, dtype=np.int64)
            pos = pos[pos < SPACE_SIZE]
            if pos.size == 0:
                break
            cells = self.order[pos]
            free = ((skip[cells >> 3] >> (cells & 7).astype(np.uint8)) & 1) == 0
            idx = np.flatnonzero(free)
            need = n - got
            if idx.size > need:
                idx = idx[:need]
                j += int(idx[-1]) + 1
                out.append(cells[idx])
                got += need
                break
            out.append(cells[idx])
            got += idx.size
            j += step
        self.cursor = j
        self.save_cursor()
        return np.concatenate(out) if out else np.zeros(0, dtype=np.int64)


# ---------------------------------------------------------------------------------------------------------------
# clip
# ---------------------------------------------------------------------------------------------------------------
def build_frames(targets: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(F, H, W, 3) frames: even tile columns over black, odd over white. Returns frames and (F, pairs) target ids
    (-1 marks a pad pair, drawn mid-grey)."""
    ids = np.full(SLOTS, -1, dtype=np.int64)
    ids[: min(len(targets), SLOTS)] = targets[:SLOTS]
    colour, alpha = cell_centres(np.where(ids >= 0, ids, 0))
    black = composite(colour, alpha, 0.0)
    white = composite(colour, alpha, 255.0)
    black[ids < 0] = 128
    white[ids < 0] = 128
    tiles = np.empty((SLOTS, 2, 3), dtype=np.uint8)
    tiles[:, 0], tiles[:, 1] = black, white
    grid = tiles.reshape(FRAMES, GRID, GRID // 2, 2, 3).reshape(FRAMES, GRID, GRID, 3)
    frames = np.repeat(np.repeat(grid, TILE, axis=1), TILE, axis=2)
    return np.ascontiguousarray(frames), ids.reshape(FRAMES, PAIRS_PER_FRAME)


@dataclass
class OpacityResult:
    targets: int = 0
    verified: int = 0
    unrecoverable: int = 0
    profile: str = ""
    covered: int = 0
    pct_covered: float = 0.0
    elapsed_s: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def run_opacity_clip(plane: OpacityPlane, queue: OpacityQueue, tmp_dir: Path | str | None = None) -> OpacityResult | None:
    """Render, encode, decode and verify one opacity survey clip. None when this stride has nothing left."""
    from .color_survey import PROFILES, _BROKEN_PROFILES, decode_frames, encode_frames

    t0 = time.monotonic()
    targets = queue.next_cells(SLOTS)
    if targets.size == 0:
        return None
    frames, ids = build_frames(targets)
    lossless = "lossless" not in _BROKEN_PROFILES
    profile = PROFILES["lossless" if lossless else "production"]
    work = Path(tempfile.mkdtemp(prefix="opacity_survey_", dir=str(tmp_dir) if tmp_dir else None))
    try:
        path = work / "opacity.mp4"
        try:
            encode_frames(frames, path, profile, FPS)
        except Exception as e:
            if not lossless:
                raise
            logger.warning("opacity survey: lossless profile failed (%s); using production profile", e)
            _BROKEN_PROFILES.add("lossless")
            lossless, profile = False, PROFILES["production"]
            encode_frames(frames, path, profile, FPS)
        decoded = decode_frames(path)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    verified: list[np.ndarray] = []
    failed: list[np.ndarray] = []
    for f in range(min(FRAMES, decoded.shape[0])):
        g = grid_tile_colors(decoded[f], TILE, tol=profile.tol)
        if g.median.shape[:2] != (GRID, GRID):
            raise RuntimeError("decoded opacity frame does not match the survey layout")
        med = g.median.reshape(GRID, GRID // 2, 2, 3).reshape(PAIRS_PER_FRAME, 2, 3)
        ok_tiles = g.qualifies.reshape(GRID, GRID // 2, 2).reshape(PAIRS_PER_FRAME, 2).all(axis=1)
        tgt = ids[f]
        real = tgt >= 0
        rec = recover_cells(med[:, 0], med[:, 1])
        hit = real & ok_tiles & (rec == tgt)
        verified.append(tgt[hit])
        failed.append(tgt[real & ~hit])
    v = np.concatenate(verified) if verified else np.zeros(0, np.int64)
    bad = np.concatenate(failed) if failed else np.zeros(0, np.int64)
    if v.size:
        plane.mark("verified", v)
        plane.save()
    if lossless:
        # deterministic round trip: a miss now is a miss forever, so try each cell once
        queue.mark_attempted(bad)
    c = plane.counts()
    return OpacityResult(
        targets=int((ids >= 0).sum()), verified=int(v.size), unrecoverable=int(bad.size), profile=profile.name,
        covered=c["covered"], pct_covered=round(100.0 * c["covered"] / SPACE_SIZE, 3),
        elapsed_s=round(time.monotonic() - t0, 2),
    )


def run_opacity_iteration(clips: int | None = None, directory: Path | str | None = None) -> dict[str, Any]:
    """Run up to ``clips`` opacity survey clips for this container's stride. Never raises."""
    summary: dict[str, Any] = {"clips": 0, "targets": 0, "verified": 0, "unrecoverable": 0}
    try:
        n = clips if clips is not None else max(1, int((os.environ.get("LOOP_OPACITY_SURVEY_CLIPS") or "4").strip() or 4))
        plane = OpacityPlane(directory)
        queue = OpacityQueue(plane)
        last: OpacityResult | None = None
        for _ in range(n):
            res = run_opacity_clip(plane, queue)
            if res is None:
                summary["exhausted"] = True
                break
            last = res
            summary["clips"] += 1
            for k in ("targets", "verified", "unrecoverable"):
                summary[k] += getattr(res, k)
        if last is not None:
            summary.update(covered=last.covered, pct_covered=last.pct_covered, profile=last.profile,
                           stride=[queue.index, queue.count])
        elif summary.get("exhausted"):
            c = plane.counts()
            summary.update(covered=c["covered"], pct_covered=round(100.0 * c["covered"] / SPACE_SIZE, 3))
    except Exception as e:
        logger.warning("opacity survey iteration failed: %s", e)
        summary["error"] = str(e)[:200]
    return summary
