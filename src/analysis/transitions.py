"""Conservative RGB transition measurements for discovery windows."""
import numpy as np


def _wipe(progress, changed):
    """A straight edge should divide two largely intact endpoint images."""
    after = progress > .5
    if np.mean(np.minimum(abs(progress[changed]), abs(1-progress[changed]))) > .1:
        return False
    # Find the best partition in either direction using row and column counts.
    for axis in (0, 1):
        new = np.cumsum((after & changed).sum(axis=axis))
        old = np.cumsum((~after & changed).sum(axis=axis))
        if min((old + new[-1] - new).min(), (new + old[-1] - old).min()) <= .08 * changed.sum():
            return True
    return False


def measure_transition(frames, boundary, fps):
    """Require a sustained change across a substantial part of the image.

    Return an empty mapping for an absent, ambiguous or incomplete event.
    """
    if fps <= 0 or not 0 < boundary < len(frames):
        return {}
    span = max(3, round(fps * .5))
    lo, hi = max(1, boundary-span), min(len(frames)-1, boundary+span)
    shape = frames[boundary].shape
    if len(shape) != 3 or shape[2] < 3:
        return {}
    # Sample all three channels so equal-brightness color changes survive.
    sy, sx = max(1, shape[0]//96), max(1, shape[1]//160)

    def small(i):
        return frames[i][::sy, ::sx, :3].astype(np.float32)

    if frames[lo-1].shape != shape:
        return {}
    prev = small(lo-1)
    changes = {}
    for i in range(lo, hi+1):
        if frames[i].shape != shape:
            return {}
        cur = small(i)
        changes[i] = float(np.abs(cur-prev).mean())
        prev = cur
    outside = [v for i, v in changes.items() if abs(i-boundary) > span*.65]
    if not outside:
        return {}
    base = float(np.median(outside))
    center = max(range(max(lo, boundary-1), min(hi, boundary+1)+1), key=changes.get)
    peak = changes[center]
    if peak <= 1.5*base + .75:
        return {}
    threshold = base + .23*(peak-base)
    start = end = center
    while start > lo and changes[start-1] >= threshold:
        start -= 1
    while end < hi and changes[end+1] >= threshold:
        end += 1
    if start == lo or end == hi:
        return {}
    first, last = small(start-1), small(end)
    delta = last-first
    changed = np.max(abs(delta), axis=2) >= 16
    # Local motion covers too little area. Flashes reverse before settling.
    distance = float(abs(delta).mean())
    path = sum(changes[i] for i in range(start, end+1))
    if changed.mean() < .4 or distance < .75*path:
        return {}
    steps = end-start+1
    kind = "cut"
    if steps > 1:
        # Project the middle image onto each pixel's endpoint color vector.
        middle = small((start+end-1)//2)
        progress = ((middle-first)*delta).sum(axis=2) / np.maximum(1, (delta*delta).sum(axis=2))
        values = progress[changed]
        if not .15 <= values.mean() <= .85:
            return {}
        if _wipe(progress, changed):
            reconstructed = np.where((progress > .5)[..., None], last, first)
            if abs(middle-reconstructed).mean() > .12*distance:
                return {}
            kind = "wipe"
        elif values.std() <= .12 and abs(middle-(first+values.mean()*delta)).mean() <= .12*distance:
            neutral = any(min(frame.mean(), 255-frame.mean()) <= 8 for frame in (first, last))
            kind = "fade" if neutral else "dissolve"
        else:
            return {}
    return {"type": kind, "duration_seconds": 0.0 if steps == 1 else round(steps/fps, 3), "measured": True}
