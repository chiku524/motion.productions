"""Held-out integration clips. Test plan fidelity against actual encoded pixels."""

import argparse
import json
from pathlib import Path
import numpy as np
import imageio.v2 as io
import torch
from direct import export
from learn import load_field

CASES = {
    "behind": "A red rubber sphere passes behind a cyan cube under light from the right.",
    "front": "A red rubber sphere passes in front of a cyan cube under light from the right.",
    "collide": "A glossy red ball collides with a cyan rubber sphere.",
    "track": "A red sphere bounces left with a tracking camera.",
    "bounce": "A red sphere bounces left with a fixed camera.",
    "orbit": "An orange wooden cube stands still with an orbit camera.",
    "zoom": "A yellow metal cylinder stands still with a dolly in camera.",
    "glass": "A blue glass cone stands still with a truck right camera.",
    "left": "A red plastic cube moves left under light from the right.",
    "right": "A cyan plastic cube moves right under light from the left.",
    "pan": "A pink rubber cylinder stands still with a pan left camera.",
    "depth": "A red sphere passes behind a cyan cylinder with a tracking camera.",
}


def check(out):
    stats = {}
    preview = []
    for name in CASES:
        frames = np.asarray(io.mimread(out / (name + ".mp4")))
        assert frames.shape == (32, 256, 256, 3)
        preview.append(np.hstack(frames[[0, 8, 16, 24, 31]])[::2, ::2])
        metadata = json.loads((out / (name + ".json")).read_text())["frames"]
        assert len(metadata) == 32
        r, g, b = frames.astype(float).transpose(3, 0, 1, 2)
        red = (r - b > 42) & (r - g > 42)
        cyan = (b - r > 46) & (g - r > 46)
        mask = cyan if name == "right" else red
        counts = mask.sum((1, 2))
        x = mask.sum(1) @ (np.arange(256) + 0.5) / counts.clip(1)
        y = mask.sum(2) @ (np.arange(256) + 0.5) / counts.clip(1)
        stats[name] = {"change": float(np.abs(np.diff(frames.astype(float), axis=0)).mean())}
        assert stats[name]["change"] > 0.05, name
        if name in ("behind", "depth", "front"):
            hidden = np.where(counts < 4)[0]
            stats[name]["hidden"] = hidden.tolist()
            # Use the angular size of the test sphere. A tracking lens may widen
            # to keep the second body in view, so a fixed pixel minimum is invalid.
            for i in (0, -1):
                frame = metadata[i]
                obj = frame["objects"][0]
                z = frame["camera"]["eye"][2] - obj["center"][2]
                focal = 128 / np.tan(np.radians(frame["camera"]["fov"] / 2))
                area = np.pi * (obj["radius"] * focal / z) ** 2
                assert 0.85 < counts[i] / area < 1.2, (name, i, counts[i], area)
                assert abs(counts[i] / frame["visible_pixels"][0] - 1) < 0.05
            assert cyan.sum((1, 2)).min() > 300
            if name == "front":
                assert counts.min() > 650
            else:
                assert len(hidden) >= 4 and (np.diff(hidden) == 1).all()
                assert all(metadata[i]["visible_pixels"][0] < 10 for i in hidden)
            assert abs(1 - counts[-1] / counts[0]) < 0.13
        elif name == "collide":
            assert x.max() - x[0] > 45 and x.max() - x[-1] > 45
            assert cyan.sum((1, 2)).min() > 500 and counts.min() > 500
        elif name == "track":
            delta = np.hypot(x - 128, y - 128)
            stats[name]["max_px"] = float(delta.max())
            assert delta.max() < 3
        elif name == "bounce":
            assert y.max() - y.min() > 100 and x[0] - x[-1] > 100
        elif name in ("left", "right"):
            assert (x[-1] - x[0]) * (1 if name == "right" else -1) > 120
            assert counts.min() > 1200
        elif name == "pan":
            assert x[-1] - x[0] > 45
    io.imwrite(out / "cases.png", np.vstack(preview))
    (out / "metrics.json").write_text(json.dumps(stats, indent=2))
    print(stats)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--verify-only", action="store_true")
    p.add_argument("--quality", choices=("baseline", "fast", "studio"), default="baseline")
    p.add_argument("--response", type=Path)
    args = p.parse_args()
    torch.set_num_threads(4)
    if not args.verify_only:
        model = load_field(args.weights, args.device)
        response = None
        if args.response:
            from appearance import load_response

            response = load_response(args.response, args.device)
        for name, prompt in CASES.items():
            export(
                model, prompt, args.out / (name + ".mp4"), quality=args.quality, response=response
            )
            print(name, flush=True)
    check(args.out)
