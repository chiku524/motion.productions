"""Reserved v0.6 scenes, including complete occlusion, speed changes and cuts."""

import argparse
import json
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch

from trajectory_net import boxes_from_ids, renderer, scene, times
from suite import SIZES


def cases():
    for i in range(16):
        group = i // 4
        kind = ("twins", "mixed", "twins", "colour")[group]
        if group == 3:
            kind = ("glass", "mixed", "shape", "colour")[i % 4]
        cut = (10, 13, 20, 24)[i % 4]
        s = scene(840615 + i, kind, cut)
        s.update(pace=(-0.64, 0.23, -0.2, 0.61)[i % 4], cut_side=1 if s["view"] < 0 else -1)
        if group < 2:
            s.update(
                reverse=True,
                hold=(3, 5, 7, 4)[i % 4],
                low=0.32,
                lateral=0,
                radii=[0.31, 0.31] if group == 0 else [0.24, 0.39],
            )
        elif i % 2:
            s.update(reverse=True, low=0.91, lateral=-0.29)
        yield s


def run(root, out, device):
    render = renderer(root, device)
    for size in SIZES:
        dims = tuple(map(int, size.split("x")))
        for i, spec in enumerate(cases()):
            folder = out / size / str(i)
            folder.mkdir(parents=True)
            ids = []
            with io.get_writer(folder / "take.mp4", fps=16, quality=9, codec="libx264") as writer:
                for view, label, _ in render(spec, times(spec), dims):
                    writer.append_data((view.clamp(0, 1) * 255).round().byte().cpu().numpy())
                    ids.append(label.byte().cpu())
            np.savez_compressed(folder / "target.npz", ids=torch.stack(ids).numpy())
            spec["boxes"] = boxes_from_ids(ids[0])
            (folder / "scene.json").write_text(json.dumps(spec, indent=2))
            print(size, i, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--device", default="cuda")
    torch.set_num_threads(4)
    run(**vars(parser.parse_args()))
