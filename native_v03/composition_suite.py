"""Decode composed shots and check timing, visibility and spatial order from pixels."""

import argparse
import json
import math
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch
from appearance import load_response
from direct import export
from learn import load_field


def cases():
    for size in ["small", "medium", "large"]:
        yield size, f"A {size} rubber red sphere stands still."
    for pace in ["slowly", "quickly", "normal"]:
        yield (
            pace,
            "A medium red sphere "
            + (pace + " " if pace != "normal" else "")
            + "moves from left to centre.",
        )
    for start, end in [("left", "right"), ("right", "left")]:
        for mode, second in [("double", "behind"), ("mixed", "in front of")]:
            yield (
                f"{mode}_{start}",
                (
                    f"A small red ball slowly passes behind a large cyan cube and {second} "
                    f"a large yellow cylinder from {start} to {end}."
                ),
            )
    yield "reverse", "A red ball passes behind a cyan cube from right to left."
    yield (
        "following",
        "A small red ball slowly passes behind a large cyan cube and a large yellow cylinder with a tracking camera.",
    )


def decode(path, n):
    video = np.asarray(io.mimread(path))
    assert video.shape == (n, 256, 256, 3)
    with io.get_reader(path) as reader:
        assert math.isclose(reader.get_meta_data()["fps"], 16)
    r, g, b = video.astype(float).transpose(3, 0, 1, 2)

    def centroid(mask):
        area = mask.sum((1, 2))
        return area, mask.sum(1) @ (np.arange(256) + 0.5) / area.clip(1)

    red = (r - g > 45) & (r - b > 45)
    assert not (red[:, [0, -1]].any() or red[:, :, [0, -1]].any())
    areas, x = centroid(red)
    cyan, cx = centroid((g - r > 45) & (b - r > 45))
    yellow, yx = centroid((r - b > 45) & (g - b > 45))
    return video, areas, x, cyan, cx, yellow, yx


def verify(out):
    stats = {}
    preview = []
    for label, _ in cases():
        n = (
            64
            if label in ("slowly", "following") or "_" in label
            else 24
            if label == "quickly"
            else 32
        )
        video, areas, x, cyan, cx, yellow, yx = decode(out / (label + ".mp4"), n)
        preview.append(np.hstack(video[np.linspace(0, n - 1, 7).round().astype(int)])[::2, ::2])
        entry = stats[label] = dict(frames=n)
        if label in ("small", "medium", "large"):
            entry["area"] = float(areas.mean())
            assert abs(x.mean() - 128) < 2 and areas.min() > 150
        elif label in ("slowly", "quickly", "normal"):
            entry["speed_px_s"] = float((x[-1] - x[0]) * 16 / (n - 1))
            assert 35 < x[0] < 52 and abs(x[-1] - 128) < 2 and (np.diff(x) > 0).all()
        else:
            hidden = np.flatnonzero(areas < 4)
            groups = (
                np.split(hidden, np.flatnonzero(np.diff(hidden) > 1) + 1) if len(hidden) else []
            )
            entry["hidden"] = [[int(r[0]), int(r[-1])] for r in groups]
            entry["end_ratio"] = float(areas[-1] / max(1, areas[0]))
            assert 0.83 < entry["end_ratio"] < 1.17 and areas[0] > 45
            assert len(groups) == (
                2 if label.startswith("double") or label == "following" else 1
            ), entry
            assert all(len(r) >= 2 for r in groups)
            assert cyan.min() > 100
            if label != "reverse":
                assert yellow.min() > 100
                assert (cx < yx).all() if not label.endswith("right") else (cx > yx).all()
                assert groups[0][-1] < n // 2 and areas[n // 2] > 50
                if label.startswith("mixed"):
                    assert areas[n // 2 :].min() > 0.75 * areas[0]
                    assert np.min(abs(x[n // 2 :] - yx[n // 2 :])) < 6
            if label == "following":
                assert abs(x[areas > areas[0] * 0.95] - 128).max() < 3
            else:
                direction = -1 if label.endswith("right") or label == "reverse" else 1
                assert direction * (x[-1] - x[0]) > 150
        print(label, entry, flush=True)
    assert stats["small"]["area"] < stats["medium"]["area"] < stats["large"]["area"]
    assert (
        stats["slowly"]["speed_px_s"]
        < stats["normal"]["speed_px_s"]
        < stats["quickly"]["speed_px_s"]
    )
    (out / "metrics.json").write_text(json.dumps(stats, indent=2))
    io.imwrite(out / "proof.png", np.vstack(preview))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--response", type=Path)
    p.add_argument("--verify-only", action="store_true")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    if not args.verify_only:
        model = load_field(args.weights, args.device)
        neural = load_response(args.response, args.device) if args.response else None
        for label, prompt in cases():
            export(model, prompt, args.out / (label + ".mp4"), quality="studio", response=neural)
    verify(args.out)
