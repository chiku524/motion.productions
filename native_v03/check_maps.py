"""Held-out rough reflection comparisons against dense angular integration."""

import argparse
import json
from pathlib import Path
import time

import imageio.v2 as io
import numpy as np
import torch

from direct import export, parse, RESOLUTIONS
from environments import MAPS
from reflection import disk, target, load_reflection, SelectedMap
from take import MODELS, modules, take

SCENES = (
    (
        "softbox",
        "A small yellow plastic sphere rolls behind a large satin blue metal cylinder with a tracking camera",
    ),
    ("sunset", "A medium polished orange metal cube moves left with a three-quarter right camera"),
    ("overcast", "A medium rough white metal sphere passes behind a large white glass cylinder"),
)


class Integral:
    def __init__(self, name, device):
        self.environment_name = name
        self.samples = disk(1024, device)

    def __call__(self, ray, width):
        return torch.cat(
            [
                target(a, b, self.samples, 0.794, MAPS[self.environment_name])
                for a, b in zip(ray.split(1024), width.split(1024), strict=True)
            ]
        )


def compare(weights, out, resolution, device):
    folder = out / resolution
    folder.mkdir(parents=True)
    rows = []
    samples = []
    with io.get_writer(folder / "comparison.mp4", fps=16, codec="libx264", quality=9) as writer:
        for env, prompt in SCENES:
            plan = parse(prompt)
            names = modules(plan)
            models = {
                k: MODELS[k][1](weights / MODELS[k][0], device) for k in names if k != "reflection"
            }
            geometry = models.pop("geometry")
            row = dict(environment=env, prompt=prompt)
            paths = []
            for mode in ("reference", "basic", "sky"):
                dst = folder / f"{env}-{mode}"
                clip = dst / "take.mp4"
                start = time.perf_counter()
                if mode == "sky":
                    report = take(
                        prompt,
                        dst,
                        weights=weights,
                        device=device,
                        resolution=resolution,
                        buffers=True,
                        environment=env,
                    )
                    assert report["models"]["reflection"]["file"] == "maps-sky-long/reflection.pt"
                else:
                    lighting = (
                        Integral(env, device)
                        if mode == "reference"
                        else SelectedMap(
                            load_reflection(
                                weights / "maps-basic/reflection.pt", device, "maps-basic"
                            ),
                            env,
                        )
                    )
                    export(
                        geometry,
                        prompt,
                        clip,
                        reflection=lighting,
                        quality="studio",
                        framing="fit",
                        resolution=resolution,
                        environment=env,
                        buffers=True,
                        object_shadows=len(plan.objects) > 1,
                        **models,
                    )
                elapsed = time.perf_counter() - start
                paths.append(clip)
                with np.load(clip.with_suffix(".npz")) as arrays:
                    if mode == "reference":
                        ids = arrays["instance_id"]
                        depth = arrays["range_world"]
                    else:
                        assert np.array_equal(ids, arrays["instance_id"]) and np.array_equal(
                            depth, arrays["range_world"]
                        )
                data = json.loads(clip.with_suffix(".json").read_text())
                if mode == "reference":
                    original = data
                assert original == data
                row[mode] = dict(seconds=elapsed)
            mask = ids == next(o.identity for o in plan.objects if o.roughness is not None)
            assert mask.any()
            with (
                io.get_reader(paths[0]) as ref,
                io.get_reader(paths[1]) as baseline,
                io.get_reader(paths[2]) as candidate,
            ):
                totals = np.zeros((2, 2))
                counts = np.zeros(2)
                previous = None
                for i, frames in enumerate(zip(ref, baseline, candidate, strict=True)):
                    panel = np.hstack(frames)
                    writer.append_data(panel)
                    if i == 11:
                        samples.append(panel)
                    delta = np.stack(frames[1:]).astype(np.int16) - frames[0]
                    totals[:, 0] += np.abs(delta[:, mask[i]]).sum((1, 2))
                    counts[0] += mask[i].sum() * 3
                    if previous is not None:
                        same = mask[i] & mask[i - 1]
                        totals[:, 1] += np.abs((delta - previous)[:, same]).sum((1, 2))
                        counts[1] += same.sum() * 3
                    previous = delta
                assert i == 31 and counts.min() > 0
                for mode, (rgb, temporal) in zip(("basic", "sky"), totals / counts, strict=True):
                    row[mode].update(rgb=rgb, temporal=temporal)
            print(resolution, env, totals / counts, flush=True)
            rows.append(row)
    with io.get_reader(folder / "comparison.mp4") as reader:
        assert sum(1 for _ in reader) == 32 * len(rows)
    io.imwrite(folder / "samples.png", np.vstack(samples))
    (folder / "metrics.json").write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    for res in args.resolution:
        compare(args.weights, args.out, res, args.device)
