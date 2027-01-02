"""Measure falling streaks and flakes from consecutive decoded images."""
import numpy as np


def particles(frame, weather, *, boxes=(), step=1, excluded=None):
    """Find small isolated marks on the native grid, keeping the analysis crop bounded."""
    h, w = frame.shape[:2]
    y0, x0 = max(0, h//2 - 160), max(0, w//2 - 240)
    patch = frame[y0:y0+320, x0:x0+480]
    luma = patch.mean(axis=2, dtype=np.float32)
    rain = weather == "rain"
    pad = 3 if rain else 6
    mid = luma[:, pad:-pad]
    left, right = luma[:, :-2*pad], luma[:, 2*pad:]
    # Require contrast on both sides. Uniform regions and simple edges drop out.
    mask = (mid - np.maximum(left, right) > 14) | (np.minimum(left, right) - mid > 14)
    starts = mask & ~np.roll(mask, 1, axis=0)
    starts[:, 1:] &= ~mask[:, :-1]
    y, x = np.nonzero(starts)
    for box in boxes:
        # The foreground can move at the same speed as precipitation.
        # Map crop-relative starts back onto the sampled subject bounds,
        # including the horizontal contrast taps and a small codec fringe.
        left, top, width, height = box
        dx = x + x0 + pad - left*step
        dy = y + y0 - top*step
        outside = ((dx < -pad-2) | (dx >= width*step+pad+2)
                   | (dy < -16) | (dy >= height*step+2))
        x, y = x[outside], y[outside]
    if len(x) > 4000 or not len(x):
        return np.empty((0, 2), dtype=int)
    # Reject longer continuous edges, wide patches and single-pixel noise.
    padded = np.pad(mask, ((0, 16), (0, 7)))
    height = np.argmin(padded[y[:, None] + np.arange(16), x[:, None]], axis=1)
    width = np.argmin(padded[y[:, None], x[:, None] + np.arange(8)], axis=1)
    if rain:
        keep = (height >= 6) & (width >= 1) & (width <= 3)
    else:
        keep = (height >= 2) & (height <= 5) & (width >= 2) & (width <= 6)
    indices = np.flatnonzero(keep)[:384]
    if excluded is not None:
        # Remove only high-contrast particle pixels from the camera test.
        # Map native coordinates to the same sampling lattice as the drift.
        for i in indices:
            col, row = x[i]+x0+pad, y[i]+y0
            a, b = (-row) % step, (-col) % step
            visible = mask[y[i]+a:y[i]+height[i]:step, x[i]+b:x[i]+width[i]:step]
            top, left = (row+a)//step, (col+b)//step
            excluded[top:top+visible.shape[0], left:left+visible.shape[1]] |= visible
    return np.column_stack((x[indices], y[indices]))


def falling(before, after, shape, fps, weather):
    """Compare downwards matches with upward and stationary controls."""
    if len(before) < 4 or len(after) < 4:
        return False
    h, w = shape[:2]
    dx, dy = (after[None, :, :] - before[:, None, :]).transpose(2, 0, 1)
    rain = weather == "rain"
    horizontal = np.abs(dx) <= (1 if rain else np.ceil(.18 * w / fps))
    low = max(1, int((.48 if rain else .09) * h / fps))
    high = np.ceil((1.4 if rain else .45) * h / fps)
    moving = ~np.any((dx == 0) & (dy == 0), axis=1)
    down = moving & np.any(horizontal & (dy >= low) & (dy <= high), axis=1)
    up = moving & np.any(horizontal & (-dy >= low) & (-dy <= high), axis=1)
    return bool(down.sum() >= max(4, len(before) * .18) and down.sum() > 1.6 * up.sum())
