"""Matched colour changes under camera motion and occlusion with a fixed scene plan."""

import argparse
from dataclasses import replace
from pathlib import Path
import json
import random

import imageio.v2 as io
import numpy as np
import torch
from appearance import load_response
from camera import render
from direct import DISCOVERIES, export, parse, timeline
from learn import load_field


def prompts(seed):
    choices = random.Random(seed).sample(sorted(DISCOVERIES), 7)
    for i, action in enumerate(
        (
            "sphere bounces left",
            "sphere collides with a green ball",
            "cylinder stands still with an arc camera",
            "cone moves right with a tracking camera",
            "cube passes behind a large yellow cylinder",
            "ball passes in front of a large cyan cube under light moving from left to right",
            "sphere moves left with a truck right camera",
            "cube stands still with a static camera",
        )
    ):
        source, dest = ("red", "blue") if i == 0 else ("red", choices[i - 1])
        yield [f"a rubber {c} {action}" for c in (source, dest)]


def verify(model, response, pair):
    a, b = map(parse, pair)
    assert a.objects[0].color != b.objects[0].color
    restored = replace(b.objects[0], color=a.objects[0].color)
    assert a == replace(b, objects=(restored, *b.objects[1:]))
    changes = []
    for i, ((cam, objects), (other, cast)) in enumerate(zip(timeline(a), timeline(b), strict=True)):
        assert cam == other
        assert objects == [replace(cast[0], color=objects[0].color), *cast[1:]]
        args = dict(light=a.light_at(i), response=response, fast=True, shadows=True)
        x, ids, z = render(model, cam, objects, **args)
        y, next_ids, next_z = render(model, other, cast, **args)
        assert torch.equal(ids, next_ids) and torch.equal(z, next_z)
        delta = (x - y).abs().amax(-1)
        changes.append(torch.stack([delta.masked_fill(ids == 1, 0).max(), delta.max()]))
    changes = torch.stack(changes)
    assert changes[:, 0].max() == 0 and changes[:, 1].max() > 0.1
    return float(changes[:, 1].max())


def run(args):
    model = load_field(args.geometry, args.device)
    response = load_response(args.response, args.device)
    args.out.mkdir(parents=True, exist_ok=False)
    rows = []
    with io.get_writer(args.out / "paired.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, pair in enumerate(prompts(args.seed)):
            peak = verify(model, response, pair)
            frames = []
            for j, prompt in enumerate(pair):
                path = args.out / f"{i}-{j}.mp4"
                export(model, prompt, path, response=response, quality="studio")
                frames.append(np.asarray(io.mimread(path)))
            assert frames[0].shape == frames[1].shape == (32, 256, 256, 3)
            assert not np.array_equal(*frames)
            rows.append(dict(pair=pair, peak_change=peak))
            for frame in np.concatenate(frames, axis=2):
                writer.append_data(frame)
            print(i, pair[1], peak, flush=True)
    (args.out / "results.json").write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("geometry", "response", "out"):
        p.add_argument(name, type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--seed", type=int, default=66170)
    torch.set_num_threads(4)
    run(p.parse_args())
