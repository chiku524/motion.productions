"""Independent evidence for a daylight horizon and moving water."""
import numpy as np


def water_view(frame, box=None):
    """Locate the horizon and isolate texture outside the decoded subject."""
    h, w = frame.shape[:2]
    light = frame.mean(axis=2, dtype=np.float32)
    visible = np.ones((h, w), dtype=bool)
    if box:
        x, y, width, height = box
        # Exclude a narrow fringe of antialiasing and codec bleed.
        visible[max(0, y-3):y+height+3, max(0, x-3):x+width+3] = False
        if visible.sum(axis=1).min() < .6*w:
            return None
    shared = visible[1:] & visible[:-1]
    # A wave crest can be brighter than the horizon. Locate the first
    # broad downward edge below smooth sky.
    drop = (light[:-1] - light[1:] > 12) & shared
    edges = np.flatnonzero(drop.sum(axis=1) >= .65*shared.sum(axis=1))
    if not edges.size:
        return None
    line = int(edges[0]) + 1
    if not .22*h <= line <= .56*h:
        return None
    sky = light[:line-2]
    clear = visible[:line-2]
    start = line + (h-line)//5
    water = light[start:]
    wet = visible[start:]
    brightness = sky[clear].mean()
    if (np.abs(np.diff(sky, axis=0))[shared[:line-3]].mean() > 5 or brightness < 135
            or brightness - water[wet].mean() < 40):
        return None
    if np.mean((frame[start:, :, 2] - frame[start:, :, 0])[wet] > 25) < .65:
        return None
    # Horizontal ripples vary faster across rows than along them. Check
    # both halves so a single patch of glint cannot carry the picture.
    texture = _center(water, wet)
    for cols in (slice(0, w//2), slice(w//2, w)):
        half, mask = texture[:, cols], wet[:, cols]
        dy = np.abs(np.diff(half, axis=0))[mask[1:] & mask[:-1]].mean()
        dx = np.abs(np.diff(half, axis=1))[mask[:, 1:] & mask[:, :-1]].mean()
        if dy < 3 or dy < 1.35*dx or half[mask].std() < 6:
            return None
    return line, sky, clear, water, wet


def _center(light, mask):
    mean = np.sum(light, axis=1, where=mask, keepdims=True) / mask.sum(axis=1, keepdims=True)
    return light - mean


def wave_motion(previous, current):
    """Compare only the same water pixels, with identical support for row means."""
    if previous is None or current is None or previous[0] != current[0]:
        return False
    visible = previous[4] & current[4]
    a, b = _center(previous[3], visible), _center(current[3], visible)
    change = np.abs(b-a)
    for part, mask in zip(np.array_split(change, 3, axis=1), np.array_split(visible, 3, axis=1)):
        if mask.mean() < .25 or part[mask].mean() <= .65:
            return False
    a, b = a[visible], b[visible]
    return np.mean(a*b) > .25 * np.sqrt(np.mean(a*a)*np.mean(b*b))


def sky_drift(first, current):
    if first is None or current is None:
        return None
    if first[0] != current[0]:
        return 255.
    shared = first[2] & current[2]
    sky = first[1]
    if shared.mean() < .5 or _center(sky, shared)[shared].std() < 3:
        return None
    return float(np.abs(sky-current[1])[shared].mean())
