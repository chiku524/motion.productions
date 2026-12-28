"""Compare learned and procedural opaque shading on new views, with identical geometry."""

import argparse
import json
import math
from pathlib import Path
import time

import imageio.v2 as io
import numpy as np
import torch

from appearance import OPAQUE, load_response
from camera import Camera, Object, render
from learn import load_field


def scene(i, shape, finish):
    angle = 2 * math.pi * i / 32
    cam = Camera(
        (3.25 * math.sin(angle), 1.54 + 0.4 * math.cos(angle), 3.25 * math.cos(angle)),
        (0, 0.7, 0),
        37,
    )
    light = (math.cos(2 * angle + 0.3), 0.55, 0.4 + math.sin(2 * angle + 0.3))
    color = {
        "sphere": (0.95, 0.08, 0.17),
        "cube": (0.0, 0.58, 0.87),
        "cone": (0.74, 0.74, 0.83),
        "cylinder": (1.0, 0.65, 0.015),
    }[shape]
    obj = Object(1, shape, (0, 0.65, 0), 0.65, color, finish, 0.27 * i)
    return cam, [obj], light


@torch.inference_mode()
def benchmark(weights, out, device):
    model = load_field(weights, device)
    neural = load_response(out / "response.pt", device)
    report = {}
    previews = []
    with io.get_writer(out / "response.mp4", fps=16, codec="libx264", quality=9) as writer:
        for material in OPAQUE:
            errors, changes, peaks = [], [], []
            for shape in ("sphere", "cube", "cylinder", "cone"):
                previous = None
                for i in range(32):
                    cam, objs, key = scene(i, shape, material)
                    a, ids, _ = render(model, cam, objs, light=key)
                    b, pred, _ = render(model, cam, objs, light=key, response=neural)
                    if not torch.equal(ids, pred):
                        raise AssertionError("Material changed geometry")
                    mask = ids == 1
                    err = b - a
                    errors.append(err[mask].abs().mean().item())
                    peaks.append((a[mask].amax() - b[mask].amax()).abs().item())
                    if previous is not None:
                        last, was = previous
                        changes.append((err - last)[mask & was].abs().mean().item())
                    previous = err, mask
                    # Left reference, middle learned response, right 32x absolute error.
                    row = torch.cat([a, b, (32 * err.abs()).clamp_max(1)], dim=1)
                    writer.append_data(row.mul(255).round().byte().cpu().numpy())
            report[material] = dict(
                foreground_mae=float(np.mean(errors)),
                worst_frame_mae=max(errors),
                temporal_delta_mae=float(np.mean(changes)),
                mean_peak_difference=float(np.mean(peaks)),
            )
            print(material, report[material], flush=True)
    with io.get_reader(out / "response.mp4") as reader:
        for i, frame in enumerate(reader):
            if i % 32 == 9:
                previews.append(frame[::2, ::2])
        assert i + 1 == 384
    io.imwrite(out / "review.png", np.vstack(previews))
    # Time shading separately, with matching tensor shapes and no video I/O.
    from materials import shader

    g = torch.Generator(device=device).manual_seed(3627)
    from appearance import sample

    n, e, key, base = sample(65536, g)

    def timing(fn):
        for _ in range(10):
            fn("plastic", None, None, n, e, key, base)
        if torch.device(device).type == "cuda":
            torch.cuda.synchronize()
        start = time.perf_counter()
        for _ in range(100):
            fn("plastic", None, None, n, e, key, base)
        if torch.device(device).type == "cuda":
            torch.cuda.synchronize()
        return (time.perf_counter() - start) * 10

    report["ms_per_65536"] = {"analytic": timing(shader), "learned": timing(neural.shade)}
    print(report["ms_per_65536"])
    (out / "views.json").write_text(json.dumps(report, indent=2))
    for m in OPAQUE:
        assert report[m]["foreground_mae"] < 0.01 and report[m]["temporal_delta_mae"] < 0.01


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    torch.set_num_threads(4)
    benchmark(**vars(p.parse_args()))
