"""Render a development set or a separate, predeclared test suite."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch
from pairs import scene, renderer
from matcher import boxes_from_ids

SIZES = ("256x256", "512x288", "832x480")
KINDS = ("mixed", "shape", "colour", "glass", "twins")


def cases(dev=False, reverse=False, blind=False):
    if blind:
        for i, kind in enumerate(KINDS):
            for j, cut in enumerate((13, 19, 14, 22)):
                spec = scene(261020 + i * 13 + j, kind, cut)
                spec.update(pace=(0.4, -0.6, -0.4, 0.6)[j], cut_side=1 if spec["view"] < 0 else -1)
                if j >= 2:
                    spec.update(reverse=True, low=(0.49, 1.05)[j - 2], lateral=(0.23, -0.35)[j - 2])
                yield spec
        return
    if reverse:
        for i, kind in enumerate(KINDS):
            for j in range(2):
                spec = scene(127006 + 11 * i + j, kind, 21)
                spec.update(reverse=True, radii=[0.31, 0.31])
                yield spec
        return
    for i, kind in enumerate(KINDS):
        for j, cut in enumerate((None, 12, 17, 23) if not dev else (None, 16)):
            spec = scene((80301 if dev else 96017) + i * 11 + j, kind, cut)
            if not dev:
                spec["pace"] = (-0.5, 0.3, -0.3, 0.5)[j]
                spec["cut_side"] = 1 if spec["view"] < 0 else -1
                spec["height"] += 0.18
                spec["view"] *= 1.2
            yield spec


def render_set(root, out, device, dev, reverse=False, blind=False):
    run = renderer(root, device)
    for size in SIZES[:1] if dev else SIZES[1:2] if reverse or blind else SIZES:
        w, h = map(int, size.split("x"))
        for i, spec in enumerate(cases(dev, reverse, blind)):
            dst = out / size / str(i)
            dst.mkdir(parents=True)
            targets = []
            with io.get_writer(dst / "take.mp4", fps=16, codec="libx264", quality=9) as writer:
                for rgb, ids, _ in run(spec, range(32), (w, h)):
                    writer.append_data((rgb.clamp(0, 1) * 255).round().byte().cpu().numpy())
                    targets.append(ids.byte().cpu())
            spec["boxes"] = boxes_from_ids(targets[0])
            (dst / "scene.json").write_text(json.dumps(spec, indent=2))
            np.savez_compressed(dst / "target.npz", ids=torch.stack(targets).numpy())
            print(size, i, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda")
    modes = p.add_mutually_exclusive_group()
    modes.add_argument("--dev", action="store_true")
    modes.add_argument("--reverse", action="store_true")
    modes.add_argument("--blind", action="store_true")
    torch.set_num_threads(4)
    render_set(**vars(p.parse_args()))
