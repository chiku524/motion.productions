"""Local visual checks for supported settings and simple screen-space actions."""

from __future__ import annotations

from functools import lru_cache
import math
import re

import numpy as np

# Target, alternatives and a positive correction for an unconfirmed setting.
SETTINGS = {
    "diner": (
        "a restaurant with lit windows",
        (
            "a parking lot without any buildings",
            "a road beside a plain wall or warehouse",
            "a gas station",
        ),
        "a roadside diner fills the background, lit windows reveal tables and booths, visible entrance",
    ),
    "forest": (
        "a path through a forest of trees",
        ("an open grassy field", "a paved city street"),
        "a wooded path surrounded by tree trunks and natural foliage",
    ),
    "harbor": (
        "a harbor with boats moored on the water",
        ("a road beside buildings", "an open sea without a shore"),
        "boats tied to a pier and waterfront buildings reflected in the harbor",
    ),
    "street": (
        "a city street with pavement and buildings",
        ("an indoor room", "an empty field in the countryside"),
        "a paved urban street framed by buildings and sidewalks",
    ),
    "park": (
        "a public park with a grassy lawn and trees",
        ("an indoor room", "a busy urban intersection"),
        "a green park lawn bordered by trees",
    ),
}


def intent(text, subject):
    def has(pattern):
        return re.search(r"\b(?:" + pattern + r")\b", text) is not None

    setting = ""
    for name, pattern in (
        ("diner", "diner"),
        ("harbor", "harbou?r|marina"),
        ("forest", "forest|woods|woodland"),
        ("street", "city street|urban road|streets?"),
        ("park", "park"),
    ):
        if has(pattern):
            setting = name
            break
    action = ""
    if subject:
        if has("cross|crosses|crossing"):
            action = "cross"
        elif subject == "car" and has("parked"):
            action = "parked"
        elif subject == "person" and has("walking away|walks? away"):
            action = "walk_away"
        elif subject == "person" and has("walks?|walking|hiking"):
            action = "walk"
        elif subject == "person" and has("waiting|standing"):
            action = "stand"
    return setting, action


@lru_cache(maxsize=2)
def load_scene_checker(required=False):
    """Auto mode stays offline. No frames or prompts are sent to a service."""
    try:
        import torch
        from transformers import SiglipModel, SiglipProcessor

        name = "google/siglip-base-patch16-224"
        processor = SiglipProcessor.from_pretrained(name, local_files_only=not required)
        net = (
            SiglipModel.from_pretrained(name, local_files_only=not required, use_safetensors=True)
            .cpu()
            .eval()
        )
    except (ImportError, OSError, ValueError, RuntimeError):
        if required:
            raise
        return None

    def check(frames, setting):
        target, alternatives, _ = SETTINGS[setting]
        # Include other plausible locations as well as the nearest failure modes.
        others = [
            item[0]
            for key, item in SETTINGS.items()
            if key != setting and {key, setting} != {"street", "diner"}
        ]
        texts = ["a photo of " + t for t in (target, *alternatives, *others)]
        inputs = processor(
            images=list(frames),
            text=texts,
            padding="max_length",
            truncation=True,
            return_tensors="pt",
        )
        with torch.inference_mode():
            logits = net(**inputs).logits_per_image.numpy()
        margins = logits[:, 0] - logits[:, 1:].max(axis=1)
        return dict(
            model=name,
            setting=setting,
            margins=[round(float(m), 3) for m in margins],
            verified=bool(np.mean(margins > 0.5) >= 0.6),
        )

    return check


def vehicle_boxes(frames, boxes, color):
    """Use paint evidence inside each box to avoid crediting unrelated traffic."""
    result = []
    height, width = frames.shape[1:3]
    for frame, items in zip(frames, boxes, strict=True):
        selected = []
        for box in items:
            x, y, r, b = box
            patch = frame[
                max(0, int(y * height)) : int(b * height), max(0, int(x * width)) : int(r * width)
            ]
            if not patch.size:
                continue
            red, green, blue = patch.astype(np.int16).transpose(2, 0, 1)
            if color == "yellow":
                mask = (
                    (np.minimum(red, green) > blue + 32)
                    & (green > 0.48 * red)
                    & (red >= green - 10)
                )
            else:
                target, first, second = {
                    "red": (red, green, blue),
                    "green": (green, red, blue),
                    "blue": (blue, red, green),
                }[color]
                mask = target > np.maximum(first, second) + 32
            if mask.mean() >= 0.06:
                selected.append(box)
        result.append(selected)
    return result


def associate(frames):
    """Greedy one-to-one matches with velocity prediction and one missed sample."""
    tracks = []
    for step, boxes in enumerate(frames):
        points = [
            ((x + r) / 2, (t + b) / 2, r - x, b - t) for x, t, r, b in boxes if r > x and b > t
        ]
        edges = []
        for i, track in enumerate(tracks):
            prev, x, y, w, h = track[-1]
            gap = step - prev
            if gap > 2:
                continue
            if len(track) > 1:
                t0, x0, y0, *_ = track[-2]
                x += gap * (x - x0) / (prev - t0)
                y += gap * (y - y0) / (prev - t0)
            for j, (cx, cy, cw, ch) in enumerate(points):
                size = abs(math.log(ch / h)) + abs(math.log(cw / w))
                distance = math.hypot(cx - x, cy - y)
                if size < 1.35 and distance < min(
                    0.36, 0.12 + 0.45 * max(w, cw) + 0.05 * (gap - 1)
                ):
                    edges.append((distance + 0.07 * size + 0.03 * (gap - 1), i, j))
        used, assigned = set(), set()
        for _, i, j in sorted(edges):
            if i not in used and j not in assigned:
                tracks[i].append((step, *points[j]))
                used.add(i)
                assigned.add(j)
        for j, point in enumerate(points):
            if j not in assigned:
                tracks.append([(step, *point)])
    return tracks


def movement(track, action):
    a = np.asarray(track)
    dx, dy = np.ptp(a[:, 1:3], axis=0)
    scale = a[-1, 4] / a[0, 4]
    drift = math.hypot(dx, dy)
    if action == "cross":
        return abs(a[-1, 1] - a[0, 1]) >= 0.20 and dx > dy
    if action in ("stand", "parked"):
        return drift < (0.085 if action == "parked" else 0.12) and 0.7 < scale < 1.4
    if action == "walk_away":
        return scale < 0.85
    if action == "walk":
        return drift > 0.045 or abs(scale - 1) > 0.12
    return True


def track_evidence(boxes, plan):
    tracks = associate(boxes)
    minimum = max(3, math.ceil(len(boxes) * (0.6 if plan.exact_count else 0.4)))
    stable = [t for t in tracks if len(t) >= minimum]
    action = plan.action
    camera_uncertain = plan.camera in (
        "explicit",
        "pan",
        "zoom",
        "zoom_out",
        "tracking",
        "dolly",
        "aerial",
    )
    usable = bool(action and not camera_uncertain and stable)
    return dict(
        tracks=stable,
        minimum_samples=minimum,
        persistent=len(stable),
        verified=len(stable) >= plan.count,
        action=action,
        action_verified=bool(sum(movement(t, action) for t in stable) >= plan.count)
        if usable
        else None,
    )
