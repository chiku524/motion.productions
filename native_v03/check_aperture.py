"""Fixed aperture budget versus a dense spatial reference."""

import argparse
from pathlib import Path
import torch
import math
import json
from direct import parse, timeline, shutter_samples, focused_exposure
from camera import render
from appearance import load_response
from learn import load_field
from grain import WoodResponse, load_texture
import lens


def run(weights, device, out):
    field = load_field(weights / "edges2/geometry.pt", device)
    response = WoodResponse(
        load_texture(weights / "wood-uniform/texture.pt", device),
        load_response(weights / "relight-632-components/response.pt", device),
    )
    settings = dict(
        size=(384, 224), fast=True, shadows=True, object_shadows=True, response=response
    )

    def spiral(radius, n):
        for i in range(n // 2):
            angle = math.pi * (3 - math.sqrt(5)) * i
            dist = radius * math.sqrt((i + 0.5) / (n // 2))
            x, y = dist * math.cos(angle), dist * math.sin(angle)
            yield x, y
            yield -x, -y

    def dense(radius, n):
        for i in range(n):
            a = math.pi * (3 - math.sqrt(5)) * i + 0.55
            r = radius * math.sqrt((i + 0.5) / n)
            yield r * math.cos(a), r * math.sin(a)

    rows = []
    with torch.inference_mode():
        for prompt, frame, joint in [
            (
                "a large red wooden cube stands behind a blue rubber ball with a truck left camera",
                9,
                False,
            ),
            (
                "a green wooden cylinder stands in front of a large white wooden cone under light from the back right",
                18,
                False,
            ),
            (
                "an orange wooden sphere rolls counterclockwise around a large white cube with a tracking camera",
                8,
                True,
            ),
            ("a yellow ball passes in front of a blue wooden cylinder", 21, True),
        ]:
            plan = parse(prompt)
            cam, objects = list(timeline(plan, aspect=384 / 224))[frame]
            times = [(frame, cam, objects)]
            if joint:
                times.extend(shutter_samples(plan, frame, cam))
            radius = 0.16
            for focus in ("first", "second"):
                result, _ = focused_exposure(
                    field, plan, frame, cam, objects, settings, None, focus, radius, joint
                )
                pinhole = 0
                old = 0
                ref = 0
                mask = torch.zeros((224, 384), dtype=torch.bool, device=device)
                for i, (t, view, cast) in enumerate(times):
                    color, ids, _ = render(field, view, cast, light=plan.light_at(t), **settings)
                    mask |= ids > 0
                    pinhole += color / len(times)
                    depth = lens.distance(view, cast, focus, t / 31)
                    args = (field, view, cast, plan.light_at(t), settings, depth)
                    ref += lens.integrate(*args, list(dense(radius, 96))) / len(times)
                    points = [
                        xy
                        for k, xy in enumerate(spiral(radius, 20 if joint else 16))
                        if (k // 2) % len(times) == i
                    ]
                    old += lens.integrate(*args, points) / len(times)
                errors = [float((v - ref).abs()[mask].mean() * 255) for v in (pinhole, old, result)]
                print(joint, focus, errors, flush=True)
                rows.append(
                    dict(prompt=prompt, frame=frame, joint=joint, focus=focus, errors=errors)
                )
    with out.open("x") as stream:
        json.dump(rows, stream, indent=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("weights", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    run(**vars(parser.parse_args()))
