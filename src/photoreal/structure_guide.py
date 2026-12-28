"""
Structural guide for route A: a depth video built from the scene (not from the stylised pixel field).

The bake-off showed that the procedural pixel field carries palette but no scene geometry, so a video
model either ignores it or copies its blobs. This module draws what the model actually needs as a
VACE depth control: where the horizon and ground are, what stands where, and how the camera moves.
Bright = near, dark = far (the Depth-Anything convention VACE's depth mode is trained on).

Pure NumPy, deterministic from (prompt, spec, seed).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import numpy as np

from .model_render import _box_blur

# Layout per environment: horizon height (0 = top, 1 = bottom; None = no horizon), ground kind.
_ENVIRONMENTS: list[tuple[tuple[str, ...], dict[str, Any]]] = [
    (("underwater", "reef", "coral"), {"horizon": None, "ground": "seabed"}),
    (("room", "kitchen", "windowsill", "indoor", "candle", "cup", "table"), {"horizon": None, "ground": "table"}),
    (("street", "city", "market", "urban", "road", "alley"), {"horizon": 0.45, "ground": "street"}),
    (("forest", "woods", "pine", "jungle"), {"horizon": 0.55, "ground": "forest"}),
    (("aerial", "from above", "drone"), {"horizon": 0.12, "ground": "aerial"}),
    (("ocean", "sea", "beach", "harbour", "harbor", "waves", "lake", "river"), {"horizon": 0.48, "ground": "water"}),
    (("desert", "dune", "field", "wheat", "snow", "hills", "meadow", "garden", "park", "cliff"), {"horizon": 0.5, "ground": "land"}),
    (("sky", "fireworks", "clouds", "sunset", "sunrise"), {"horizon": 0.62, "ground": "land"}),
]

# Subjects: silhouette kind, relative height of frame, footprint position on the ground (y).
_SUBJECTS: list[tuple[tuple[str, ...], dict[str, Any]]] = [
    (("woman", "man", "person", "child", "girl", "boy", "chef", "old man", "dancer", "people"),
     {"kind": "figure", "height": 0.55, "y": 0.86}),
    (("fox", "dog", "cat", "wolf", "deer", "horse", "animal"), {"kind": "quadruped", "height": 0.28, "y": 0.84}),
    (("lighthouse", "tower", "building", "skyscraper"), {"kind": "tower", "height": 0.55, "y": 0.62}),
    (("cup", "mug", "candle", "bottle", "glass"), {"kind": "object", "height": 0.45, "y": 0.85}),
    (("fish",), {"kind": "school", "height": 0.12, "y": 0.5}),
    (("tree",), {"kind": "tree", "height": 0.7, "y": 0.8}),
]

_MOVING = ("walk", "walks", "trot", "run", "runs", "flying", "swim", "drive", "rolling", "crossing", "across")


@dataclass
class SceneLayout:
    horizon: float | None
    ground: str
    subject: dict[str, Any] | None
    moving: bool
    camera: str


def _match(text: str, table):
    for words, val in table:
        for w in words:
            if re.search(rf"\b{re.escape(w)}", text):
                return dict(val)
    return None


def layout_from_prompt(prompt: str, spec: Any | None = None) -> SceneLayout:
    text = (prompt or "").lower()
    setting = str(getattr(spec, "setting", "") or "").lower()
    env = _match(text, _ENVIRONMENTS) or _match(setting, _ENVIRONMENTS) or {"horizon": 0.55, "ground": "land"}
    subj = _match(text, _SUBJECTS)
    cam = str(getattr(spec, "camera_motion", "") or "static")
    if re.search(r"\bpan\b", text):
        cam = "pan"
    elif "aerial" in text:
        cam = "zoom"
    shot = str(getattr(spec, "shot_type", "") or "medium")
    if subj is not None:
        if shot == "wide" or "wide" in text:
            subj["height"] *= 0.55
        elif shot == "close" or "close-up" in text:
            subj["height"] = min(0.9, subj["height"] * 1.6)
    return SceneLayout(env["horizon"], env["ground"], subj,
                       any(re.search(rf"\b{m}\b", text) for m in _MOVING), cam)


def _ground_depth(h: int, w: int, horizon: float | None, ground: str) -> np.ndarray:
    ys = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    d = np.zeros((h, w), np.float32)
    if horizon is None:
        if ground == "table":  # back wall far, table surface rising toward camera
            d[:] = 0.25
            t = np.clip((ys - 0.6) / 0.4, 0, 1)
            d = np.maximum(d, 0.35 + 0.6 * t) * np.ones((1, w), np.float32)
        else:  # seabed / open volume: soft vertical falloff
            d = (0.15 + 0.55 * ys ** 1.5) * np.ones((1, w), np.float32)
        return d
    sky = 0.04
    t = np.clip((ys - horizon) / max(1e-3, 1 - horizon), 0, 1)
    ground_d = 0.15 + 0.85 * t ** 0.8
    d = np.where(ys < horizon, sky, ground_d) * np.ones((1, w), np.float32)
    if ground == "street":  # one-point perspective: building walls converge on the vanishing point
        xs = np.linspace(-1, 1, w, dtype=np.float32)[None, :]
        side = np.abs(xs)
        opening = 0.08 + 1.1 * np.abs(ys - horizon)
        # Rooflines step down toward the vanishing point so sky stays visible above the street.
        band = np.floor(side * 6) / 6
        roof = horizon - (0.12 + 0.2 * ((band * 7.3) % 1.0)) * side
        wall = (side > opening) & (ys > roof)
        d = np.where(wall, 0.12 + 0.8 * np.clip((side - 0.08) / 0.92, 0, 1), d)
    elif ground == "forest":  # a row of trunks at mid distance
        xs = np.arange(w)[None, :]
        trunks = ((xs // max(1, w // 9)) % 2 == 0) & ((xs % max(1, w // 9)) < w // 45 + 2)
        d = np.where(trunks & (ys < horizon + 0.1), np.maximum(d, 0.35), d)
    return d


def _silhouette(h: int, w: int, subj: dict[str, Any], cx: float, phase: float) -> np.ndarray:
    """Mask (0..1) of the subject with its feet at subj['y'] and centre x at cx (0..1)."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    yy /= h
    xx /= w
    aspect = w / h
    H = float(subj["height"])
    base = float(subj["y"])
    kind = subj["kind"]
    m = np.zeros((h, w), bool)

    def ell(x0, y0, rx, ry):
        return (((xx - x0) * aspect / rx) ** 2 + ((yy - y0) / ry) ** 2) <= 1.0

    if kind == "figure":
        head = H * 0.12
        m |= ell(cx, base - H + head, head * 0.75, head)
        m |= ell(cx, base - H * 0.55, H * 0.14, H * 0.3)
        sw = 0.04 * np.sin(phase)  # leg swing
        m |= ell(cx - 0.02 + sw, base - H * 0.18, H * 0.05, H * 0.2)
        m |= ell(cx + 0.02 - sw, base - H * 0.18, H * 0.05, H * 0.2)
    elif kind == "quadruped":
        m |= ell(cx, base - H * 0.55, H * 0.55, H * 0.25)
        m |= ell(cx + H * 0.5 / aspect * 1.2, base - H * 0.8, H * 0.18, H * 0.16)
        for k, off in enumerate((-0.35, -0.2, 0.2, 0.35)):
            sw = 0.015 * np.sin(phase + k * np.pi / 2)
            m |= ell(cx + off * H / aspect * 1.4 + sw, base - H * 0.2, H * 0.05, H * 0.22)
    elif kind == "tower":
        m |= (np.abs(xx - cx) * aspect < H * 0.09) & (yy > base - H) & (yy < base + 0.05)
    elif kind == "object":
        m |= (np.abs(xx - cx) * aspect < H * 0.22) & (yy > base - H) & (yy < base)
    elif kind == "school":
        rng = np.random.default_rng(7)
        for _ in range(9):
            m |= ell(cx + rng.uniform(-0.25, 0.25), base + rng.uniform(-0.15, 0.15), H * 0.3, H * 0.12)
    elif kind == "tree":
        m |= ell(cx, base - H * 0.7, H * 0.25, H * 0.3)
        m |= (np.abs(xx - cx) * aspect < H * 0.03) & (yy > base - H * 0.45) & (yy < base)
    return m.astype(np.float32)


def render_structure_guide(
    prompt: str, spec: Any | None, *, width: int, height: int, num_frames: int, fps: float = 16.0,
    soft: bool = True,
    draw_subject: bool = True,
) -> np.ndarray:
    """(num_frames, height, width, 3) uint8 depth video: bright near, dark far.

    draw_subject=False controls only the environment and camera and leaves people/animals to the
    prompt: stage 2 showed blob-shaped subject depth gets rendered as a literal blob object."""
    lay = layout_from_prompt(prompt, spec)
    pad = 0.15  # draw a larger canvas so camera moves have room
    H, W = int(height * (1 + 2 * pad)), int(width * (1 + 2 * pad))
    ground = _ground_depth(H, W, lay.horizon, lay.ground)
    soft_r = max(2, int(min(H, W) * 0.025))
    frames = np.empty((num_frames, height, width, 3), np.uint8)
    for i in range(num_frames):
        t = i / max(1, num_frames - 1)
        d = ground.copy()
        if lay.subject is not None and draw_subject:
            cx = 0.5 + (0.28 * (t - 0.5) if lay.moving else 0.0)
            mask = _silhouette(H, W, lay.subject, cx, phase=2 * np.pi * 1.6 * i / fps)
            near = 0.55 + 0.4 * float(lay.subject["y"])
            if soft:
                # A hard mannequin outline gets copied as a featureless silhouette (stage 2, figures).
                # Feather it and keep it only a little nearer than the ground so the model shapes it.
                mask = _box_blur(_box_blur(mask[..., None], soft_r), soft_r)[..., 0]
                near = 0.35 + 0.45 * float(lay.subject["y"])
            d = np.maximum(d, mask * near)
        # Camera: crop a moving / scaling window out of the padded canvas.
        scale = 1.0
        ox = oy = 0.0
        if lay.camera == "pan":
            ox = (t - 0.5) * 2 * pad * 0.9
        elif lay.camera == "zoom":
            scale = 1.0 - 0.18 * t
        elif lay.camera == "zoom_out":
            scale = 0.82 + 0.18 * t
        elif lay.camera in ("tracking", "dolly") and lay.moving:
            ox = 0.28 * (t - 0.5) / (1 + 2 * pad)
        cw, ch = int(width * scale), int(height * scale)
        x0 = int((W - cw) / 2 + ox * W)
        y0 = int((H - ch) / 2 + oy * H)
        x0 = min(max(0, x0), W - cw)
        y0 = min(max(0, y0), H - ch)
        crop = d[y0:y0 + ch, x0:x0 + cw]
        yi = (np.arange(height) * ch / height).astype(int)
        xi = (np.arange(width) * cw / width).astype(int)
        g = (np.clip(crop[yi][:, xi], 0, 1) * 255).astype(np.uint8)
        frames[i] = g[..., None]
    return frames
