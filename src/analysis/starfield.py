"""Detect a persistent spread of point lights against a dark background."""
import numpy as np


def star_centers(frame, *, boxes=(), sample_step=1):
    """Return a bounded mask of compact peaks or None for insufficient spatial evidence."""
    h, w = frame.shape[:2]
    step = max(1, (max(w, h) + 639) // 640)
    # Max pooling keeps subpixel lights visible in higher resolution deliveries.
    rows, cols = h // step, w // step
    luma = frame[:rows*step, :cols*step].mean(axis=2, dtype=np.float32)
    luma = luma.reshape(rows, step, cols, step).max(axis=(1, 3))
    # Actor bounds come from the coarser tracking grid. Exclude every
    # pooled cell intersecting a measured foreground silhouette.
    sky = np.ones_like(luma, dtype=bool)
    for left, top, width, height in boxes:
        x0, y0 = left*sample_step//step, top*sample_step//step
        x1 = ((left+width)*sample_step+step-1)//step
        y1 = ((top+height)*sample_step+step-1)//step
        sky[max(0, y0):y1, max(0, x0):x1] = False
    area = sky.sum()
    if area < .5*luma.size or np.count_nonzero(sky & (luma < 65)) < .8*area:
        return None
    y, x = np.nonzero(sky & (luma > 85))
    if len(x) < 16 or len(x) > .08 * area:
        return None
    core = (x >= 4) & (x < cols-4) & (y >= 4) & (y < rows-4)
    y, x = y[core], x[core]
    peak = luma[y, x]
    neighbors = [luma[y+j, x+i] for j in (-1, 0, 1) for i in (-1, 0, 1) if i or j]
    # Break ties in raster order. Require a halo and a dark gap around the light.
    isolated = (peak > np.maximum.reduce(neighbors[:4])) & (peak >= np.maximum.reduce(neighbors[4:]))
    isolated &= np.sum(neighbors, axis=0) / 8 > 24
    for i, j in ((4, 0), (0, 4), (-4, 0), (0, -4), (3, 3), (3, -3), (-3, 3), (-3, -3)):
        isolated &= luma[y+j, x+i] < np.minimum(60, peak - 45)
    y, x = y[isolated], x[isolated]
    if len(x) < 16 or np.ptp(luma[y, x]) < 35:
        return None
    tiles = (4*y // rows) * 4 + 4*x // cols
    if len(np.unique(tiles)) < 10:
        return None
    marks = np.zeros_like(luma, dtype=bool)
    marks[y, x] = True
    return marks


def persistent_stars(reference, current):
    if reference is None or current is None:
        return False
    y, x = np.nonzero(reference)
    retained = np.logical_or.reduce([current[y+i, x+j] for i in (-1, 0, 1) for j in (-1, 0, 1)])
    return bool(retained.sum() >= .65 * max(len(x), current.sum()))
