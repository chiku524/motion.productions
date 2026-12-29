"""Additional deterministic stress set on novel camera distances, positions and lenses."""

from pathlib import Path
import argparse
import math
import random
import json
import numpy as np
import imageio.v2 as io
import torch
from camera import Camera, Object, render
from learn import load_field


def check(weights, out, device, seed=61528, studio_response=None):
    out.mkdir(exist_ok=True, parents=True)
    rng = random.Random(seed)
    model = load_field(weights, device)
    neural = None
    if studio_response:
        from appearance import load_response

        neural = load_response(studio_response, device)
    rows = []
    contact = []
    for i in range(12):
        # No tuning on this set. Parallel cameras and spheres admit exact projected centres.
        z = rng.uniform(5.9, 7.4)
        lens = rng.uniform(40, 53)
        near = rng.uniform(0.55, 1.1)
        far = rng.uniform(-1.5, -0.4)
        start = rng.uniform(0.37, 0.58) * (-1 if i % 2 else 1)
        bodies = [
            Object(1, "sphere", (-0.75, 0.36, near), 0.36, (1, 0.02, 0.03), "rubber"),
            Object(2, "sphere", (0.85, 0.43, far), 0.43, (0.02, 1, 1), "plastic"),
        ]
        focal = 128 / math.tan(math.radians(lens / 2))
        frames = []
        expected = []
        for j in range(32):
            x = start * math.cos(math.pi * j / 31)
            cam = Camera((x, 1.0, z), (x, 1.0, 0.0), lens)
            rgb, _, _ = render(
                model,
                cam,
                bodies,
                512 if neural else 256,
                light=(math.sin(i + 1), 0.8, 0.75),
                fast=bool(neural),
                shadows=bool(neural),
                response=neural,
            )
            if neural:
                rgb = rgb.view(256, 2, 256, 2, 3).mean((1, 3))
            frames.append(rgb)
            row = []
            for b in bodies:
                dz = z - b.center[2]
                row.append(128 + focal * (b.center[0] - x) * dz / (dz**2 - b.radius**2))
            expected.append(row)
        path = out / f"{i:02}.mp4"
        io.mimwrite(
            path,
            torch.stack(frames).mul(255).round().byte().cpu().numpy(),
            fps=16,
            codec="libx264",
            quality=9,
        )
        decoded = np.asarray(io.mimread(path))
        assert decoded.shape == (32, 256, 256, 3)
        contact.append(np.hstack(decoded[[0, 16, 31]])[::3, ::3])
        r, g, b = decoded.astype(float).transpose(3, 0, 1, 2)
        seen = []
        for mask in [(r - b > 55) & (r - g > 55), (b - r > 55) & (g - r > 55)]:
            area = mask.sum((1, 2))
            assert area.min() > 340 and not mask[:, [0, -1]].any() and not mask[:, :, [0, -1]].any()
            seen.append(mask.sum(1) @ (np.arange(256) + 0.5) / area)
        observed = np.stack(seen, 1)
        motion = observed[-1] - observed[0]
        err = np.abs(observed - np.array(expected))
        rows.append(
            dict(
                scene=i,
                eye_z=z,
                fov=lens,
                near=near,
                far=far,
                start=start,
                mean_px=err.mean(),
                max_px=err.max(),
                near_px=motion[0],
                far_px=motion[1],
            )
        )
        assert (
            np.max(err) < 2
            and abs(motion[0]) > abs(motion[1])
            and np.sign(motion[0]) == np.sign(start)
        )
    io.imwrite(
        out / "sample.png", np.vstack([np.hstack(contact[j : j + 2]) for j in range(0, 12, 2)])
    )
    (out / "result.json").write_text(json.dumps(rows, indent=2))
    print("Mean, max error", np.mean([r["mean_px"] for r in rows]), max(r["max_px"] for r in rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("weights", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("device")
    parser.add_argument("--seed", type=int, default=61528)
    parser.add_argument("--studio-response", type=Path)
    torch.set_num_threads(4)
    check(**vars(parser.parse_args()))
