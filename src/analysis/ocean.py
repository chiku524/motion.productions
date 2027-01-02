"""Independent evidence for a daylight horizon and moving water."""
import numpy as np


def water_view(frame):
    """Locate the horizon and isolate texture below it on the tracking grid."""
    h = frame.shape[0]
    light = frame.mean(axis=2, dtype=np.float32)
    profile = np.median(light, axis=1)
    # A wave crest can be brighter than the horizon. Locate the first
    # broad downward edge below smooth sky.
    edges = np.flatnonzero(np.mean(light[:-1] - light[1:] > 12, axis=1) >= .65)
    if not edges.size:
        return None
    line = int(edges[0]) + 1
    if not .22*h <= line <= .56*h:
        return None
    sky = light[:line-2]
    start = line + (h-line)//5
    water = frame[start:]
    if np.abs(np.diff(sky, axis=0)).mean() > 5 or sky.mean() < 135 or sky.mean() - light[start:].mean() < 40:
        return None
    if np.mean(water[..., 2] - water[..., 0] > 25) < .65:
        return None
    # Horizontal ripples vary faster across rows than along them. Check
    # both halves so a single patch of glint cannot carry the picture.
    texture = light[start:] - profile[start:, None]
    for half in np.array_split(texture, 2, axis=1):
        dy = np.abs(np.diff(half, axis=0)).mean()
        dx = np.abs(np.diff(half, axis=1)).mean()
        if dy < 3 or dy < 1.35*dx or half.std() < 6:
            return None
    return line, sky, texture


def wave_motion(previous, current):
    """Require coherent changes after removing whole-row exposure shifts."""
    if previous is None or current is None or previous[0] != current[0]:
        return False
    a, b = previous[2], current[2]
    change = np.abs(b-a)
    return (all(part.mean() > .65 for part in np.array_split(change, 3, axis=1))
            and np.mean(a*b) > .25 * np.sqrt(np.mean(a*a)*np.mean(b*b)))


def sky_drift(first, current):
    if first is None or current is None:
        return None
    if first[0] != current[0]:
        return 255.
    sky = first[1]
    if sky.mean(axis=0).std() < 3:
        return None
    return float(np.abs(sky-current[1]).mean())
