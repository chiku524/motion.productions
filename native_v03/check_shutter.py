"""Compare native motion blur with dense temporal sampling on synthetic shots."""

import argparse
from dataclasses import replace
import json
from pathlib import Path
import imageio.v2 as io
import numpy as np
import torch
from appearance import load_response
from camera import render
from direct import RESOLUTIONS, expose, parse, timeline, unframed
from grain import WoodResponse, load_texture
from learn import load_field
from take import take
from rebound import load_controller

IMPACTS = (
    "A small orange wooden sphere collides with a large white metal ball at frame 17",
    "A blue metal sphere collides with a red rubber ball",
    "A green ball bounces left",
    "A red rubber sphere bounces right with a high rebound with a tracking camera",
)

PROMPTS = (
    "A medium orange wooden ball rolls clockwise around a large white metal cylinder",
    "A medium green wooden ball rolls counterclockwise around a large white metal cylinder with a tracking camera",
    "A blue rubber ball passes behind a large orange cube with a smooth start and stop under light moving from front to back",
    "A red wooden sphere rolls right with a smooth start then cut to a tracking camera at frame 17",
)


@torch.inference_mode()
def dense(weights, device, prompts):
    field = load_field(weights / "edges2/geometry.pt", device)
    response = WoodResponse(
        load_texture(weights / "wood-uniform/texture.pt", device),
        load_response(weights / "relight-632-components/response.pt", device),
    )
    rows = []
    for i, prompt in enumerate(prompts):
        plan = parse(prompt)
        options = dict(
            size=256,
            response=response,
            fast=True,
            shadows=True,
            object_shadows=len(plan.objects) > 1,
            object_reflections=i < 2,
        )
        controller = (
            load_controller(weights / "rebound-timing/controller.pt") if plan.rebound else None
        )
        shots = list(timeline(plan, controller))
        for frame in [2, 6, 11, 15, 16, 21, 28]:
            camera, objects = shots[frame]
            center = render(field, camera, objects, light=plan.light_at(frame), **options)[0]
            blur = expose(field, plan, frame, camera, center, options, controller=controller)
            reference = torch.zeros_like(center)
            mode = plan.camera
            for start, view_mode in plan.cuts:
                if start <= frame + 1:
                    mode = view_mode
            times = np.linspace(frame - 0.25, frame + 0.25, 48, endpoint=False) + 0.25 / 48
            for t, (view, cast) in zip(
                times, unframed(replace(plan, camera=mode), controller, times=times), strict=True
            ):
                reference += (
                    render(
                        field,
                        replace(view, fov=camera.fov),
                        cast,
                        light=plan.light_at(t),
                        **options,
                    )[0]
                    / 48
                )
            a, b = [float((img - reference).abs().mean() * 255) for img in (center, blur)]
            rows.append(dict(prompt=i, frame=frame, sharp=a, blur=b))
        print(i, [(round(r["sharp"], 4), round(r["blur"], 4)) for r in rows[-7:]], flush=True)
    return rows


def run(weights, out, resolution, device, impacts=False):
    prompts = IMPACTS if impacts else PROMPTS
    folder = out / resolution
    folder.mkdir(parents=True)
    if resolution == "256x256":
        rows = dense(weights, device, prompts)
        (folder / "error.json").write_text(json.dumps(rows, indent=2))
    w, h = RESOLUTIONS[resolution]
    with io.get_writer(folder / "pairs.mp4", fps=16, quality=9, codec="libx264") as writer:
        for i, prompt in enumerate(prompts):
            pair = []
            for blur in (False, True):
                target = folder / f"{i}-{int(blur)}"
                take(
                    prompt,
                    target,
                    weights=weights,
                    device=device,
                    resolution=resolution,
                    buffers=True,
                    object_reflections=i < 2,
                    motion_blur=blur,
                )
                pair.append(target)
            with np.load(pair[0] / "take.npz") as a, np.load(pair[1] / "take.npz") as b:
                assert all(np.array_equal(a[k], b[k]) for k in ("instance_id", "range_world"))
            original, blurred = [json.loads((p / "take.json").read_text()) for p in pair]
            assert blurred.pop("motion_blur")["samples"] == 5 and original == blurred
            with io.get_reader(pair[0] / "take.mp4") as a, io.get_reader(pair[1] / "take.mp4") as b:
                for frame, (x, y) in enumerate(zip(a, b, strict=True)):
                    writer.append_data(np.hstack([x, y]))
                assert frame == 31
            print(resolution, i, flush=True)
    with io.get_reader(folder / "pairs.mp4") as reader:
        samples = []
        for n, frame in enumerate(reader):
            assert frame.shape == (h, 2 * w, 3)
            if n % 32 == ([16, 11, 11, 11][n // 32] if impacts else 4):
                samples.append(frame)
        assert n == 127
        io.imwrite(folder / "review.png", np.vstack(samples))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--resolution", choices=RESOLUTIONS, required=True)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--impacts", action="store_true")
    run(**vars(p.parse_args()))
