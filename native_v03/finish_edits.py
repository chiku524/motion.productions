"""Check that changing one object's finish preserves the rest of an opaque scene."""

import argparse
from dataclasses import replace
import json
from pathlib import Path
import random

import imageio.v2 as io
import torch
from camera import render
from direct import DISCOVERIES, RESOLUTIONS, metal_finishes, parse, timeline
from grain import WoodResponse, load_texture
from learn import load_field
from reflection import load_reflection

CASES = (
    (
        1,
        "a large {} {} metal sphere stands behind a polished red metal sphere with a truck right camera",
    ),
    (
        2,
        "a small orange wooden ball rolls behind a large {} {} metal cylinder with a tracking camera",
    ),
    (
        1,
        "a medium {} {} metal cube passes in front of a large teal metal cone under light moving from left to right",
    ),
    (2, "a blue satin metal ball collides with a large {} {} metal sphere"),
    (
        3,
        "a yellow ball passes behind a large green rubber cylinder and in front of a large {} {} metal cone",
    ),
)


@torch.inference_mode()
def compare(model, reflection, texture, path, seed):
    path.mkdir(parents=True)
    colors = random.Random(seed).sample(sorted(DISCOVERIES), len(CASES))
    rows = []
    for resolution, size in RESOLUTIONS.items():
        movie = path / f"{resolution}.mp4"
        with io.get_writer(movie, codec="libx264", fps=16, quality=9) as writer:
            for (identity, case), color in zip(CASES, colors, strict=True):
                plans = [parse(case.format(word, color)) for word in ("polished", "satin", "rough")]
                responses = [
                    metal_finishes(p.objects, reflection, None, WoodResponse(texture))
                    for p in plans
                ]
                records = []
                for i, shots in enumerate(zip(*(timeline(p) for p in plans), strict=True)):
                    camera, objects = shots[0]
                    panels = []
                    for (cam, cast), response in zip(shots, responses, strict=True):
                        changed = identity - 1
                        restored = list(cast)
                        restored[changed] = replace(
                            cast[changed], roughness=objects[changed].roughness
                        )
                        assert camera == cam and restored == objects
                        rgb, labels, depth = render(
                            model,
                            cam,
                            cast,
                            size,
                            plans[0].light_at(i),
                            response=response,
                            shadows=True,
                            fast=True,
                            object_shadows=True,
                        )
                        if not panels:
                            ids, z = labels, depth
                        else:
                            assert torch.equal(ids, labels) and torch.equal(z, depth)
                        panels.append(rgb)
                    d = torch.diff(torch.stack(panels), dim=0).abs().mean(-1)
                    mask = ids == identity
                    assert d[:, ~mask].count_nonzero() == 0
                    records.append(torch.cat([d.sum((1, 2)), mask.sum().view(1)]))
                    writer.append_data(torch.cat(panels, 1).mul(255).round().byte().cpu().numpy())
                a, b, n = torch.stack(records).sum(0).tolist()
                assert len(records) == 32 and min(a, b) > 0 and n > 0
                rows.append(
                    dict(
                        size=resolution,
                        case=case.format("satin", color),
                        identity=identity,
                        polished=a / n,
                        rough=b / n,
                    )
                )
                print(rows[-1], flush=True)
        with io.get_reader(movie) as reader:
            assert reader.count_frames() == 32 * len(CASES)
        (path / "edits.json").write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("geometry", type=Path)
    p.add_argument("reflection", type=Path)
    p.add_argument("texture", type=Path)
    p.add_argument("path", type=Path)
    p.add_argument("--seed", type=int, default=71948)
    p.add_argument("--device", default="cuda")
    args = p.parse_args()
    compare(
        load_field(args.geometry, args.device),
        load_reflection(args.reflection, args.device),
        load_texture(args.texture, args.device),
        args.path,
        args.seed,
    )
