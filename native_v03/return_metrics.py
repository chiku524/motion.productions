"""Measure shape recognition on each side of a fully hidden interval."""

import numpy as np
from shape_net import CLASSES


def events(counts, minimum):
    """Find internal gaps bounded by scorable periods, never jumping a second gap."""
    empty = np.flatnonzero(counts == 0)
    if not len(empty):
        return
    groups = np.split(empty, np.flatnonzero(np.diff(empty) > 1) + 1)
    for i, gap in enumerate(groups):
        start = groups[i - 1][-1] + 1 if i else 0
        stop = groups[i + 1][0] if i + 1 < len(groups) else len(counts)
        before = np.flatnonzero(counts[start : gap[0]] >= minimum) + start
        after = np.flatnonzero(counts[gap[-1] + 1 : stop] >= minimum) + gap[-1] + 1
        if len(before) and len(after):
            yield gap, before[-3:], after[:3]


def evaluate(ids, objects, outputs):
    if any(v.shape != ids.shape for v in outputs.values()):
        raise ValueError("Prediction and instance dimensions differ")
    minimum = max(1, round(24 * (ids.shape[1] / 256) ** 2))
    records = []
    for obj in objects:
        label = CLASSES.index(obj["shape"])
        mask = ids == obj["identity"]
        count = mask.sum((1, 2))
        for gap, before, after in events(count, minimum):
            row = dict(
                identity=obj["identity"],
                shape=obj["shape"],
                material=obj["material"],
                hidden=[int(gap[0]) + 1, int(gap[-1]) + 1],
                before=(before + 1).tolist(),
                after=(after + 1).tolist(),
                pixels=count[after].tolist(),
            )
            unique = sum(o["shape"] == obj["shape"] for o in objects) == 1
            for key, z in outputs.items():
                coverage = ((z == label) & mask).sum((1, 2)) / count.clip(1)
                first = np.flatnonzero(coverage[after] >= 0.5)
                row[key] = dict(
                    prior=coverage[before].tolist(),
                    recall=coverage[after].tolist(),
                    first=int(after[first[0]] + 1) if len(first) else None,
                    false_frames=int(((z[gap] == label).sum((1, 2)) >= minimum).sum())
                    if unique
                    else None,
                )
            records.append(row)
    return records
