"""Measure rooflines and mountain silhouettes independently of the renderer."""
import numpy as np


def mountain_range(frame):
    """Look for several distinct peaks with extended slopes on both sides."""
    step = max(1, (max(frame.shape[:2]) + 639) // 640)
    luma = frame[::step, ::step].mean(axis=2, dtype=np.float32)
    h, w = luma.shape
    gap = max(2, h//55)
    edges = (luma[:-gap] > 135) & (luma[:-gap] - luma[gap:] > 45)
    edges[:h//10] = False
    edges[3*h//4:] = False
    valid = edges.any(axis=0)
    if valid.mean() < .7 or np.mean(luma[4*h//5:] < 120) < .75:
        return False
    ridge = edges.argmax(axis=0) + gap
    # Sample five steps down each flank. A single vertical wall or an
    # isolated bright line cannot stand in for either slope.
    stride = max(1, round(w/80))
    center = np.arange(5*stride, w-5*stride)
    peaks = valid[center].copy()
    for sign in (-1, 1):
        indices = center[:, None] + sign*stride*np.arange(6)
        profile = ridge[indices]
        peaks &= valid[indices].all(axis=1)
        peaks &= profile[:, -1] - profile[:, 0] >= .09*h
        peaks &= (np.diff(profile, axis=1) >= .01*h).sum(axis=1) >= 3
        peaks &= profile.min(axis=1) >= profile[:, 0] - .015*h
    last, count = -w, 0
    for x in center[peaks]:
        if x - last >= .1*w:
            count += 1
            last = x
    return count >= 3


def lit_skyline(frame):
    step = max(1, (max(frame.shape[:2]) + 639) // 640)
    luma = frame[::step, ::step].mean(axis=2, dtype=np.float32)
    h, w = luma.shape
    # Find the first sustained drop from bright sky to a darker wall.
    gap = max(2, h//60)
    edges = (luma[:-gap] > 72) & (luma[gap:] < 90) & (luma[:-gap] - luma[gap:] > 34)
    edges[:h//8] = False
    edges[4*h//5:] = False
    roof = edges.argmax(axis=0) + gap
    valid = edges.any(axis=0)
    if valid.mean() < .55:
        return False
    # Require several extended, nearly horizontal edges at distinct heights.
    flat = valid[1:] & valid[:-1] & (np.abs(np.diff(roof)) <= 1)
    spans = np.flatnonzero(np.diff(np.r_[False, flat, False])).reshape(-1, 2)
    spans = spans[np.diff(spans, axis=1).ravel() >= max(3, w//70)]
    if len(spans) < 4 or (spans[:, 1]-spans[:, 0]).sum() < .24*w:
        return False
    heights = roof[spans.mean(axis=1).astype(int)]
    if np.ptp(heights) < .12*h or len(np.unique(heights*20//h)) < 3:
        return False
    # Small bright panes have a dark surround in both dimensions.
    dy, dx = max(2, h//50), max(2, w//90)
    below = valid & (np.arange(h)[:, None] > roof + dy)
    if np.mean(luma[below] < 100) < .6:
        return False
    lamps = below & (luma > 135)
    for axis, offset in ((0, dy), (1, dx)):
        lamps &= (np.roll(luma, offset, axis) < 110) & (np.roll(luma, -offset, axis) < 110)
    lamps[:dy] = lamps[-dy:] = False
    lamps[:, :dx] = lamps[:, -dx:] = False
    y, x = np.nonzero(lamps)
    return len(np.unique(x*6//w)) >= 4 and len(np.unique(y*10//h)) >= 3 and len(x) >= 16
