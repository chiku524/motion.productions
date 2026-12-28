"""Compare RGB-only observers on glass, reflective metals and the prior opaque suite."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from check_shapes import foreground_iou, truth, summarize
from check_temporal import HELD, measure
from direct import parse, RESOLUTIONS
from inspect_shapes import PALETTE
from shape_net import classify, load_shapes
from take import take

GLASS = (
    "A large white glass sphere moves right on the stone floor with sunset reflections",
    "A medium cyan glass cube stands still on an oak floor with an orbit camera",
    "A large white glass cylinder moves left with overcast reflections with a tracking camera",
    "A large blue glass cone stands still on a slate floor with a three-quarter left camera",
    "A small red wooden cube passes behind a large white glass sphere with softbox reflections",
    "A medium orange glass cube passes in front of a green sphere on a stone floor with a tracking camera",
    "A small yellow plastic ball rolls behind a large teal glass cylinder on an oak floor with filled sunset reflections",
    "A large white glass cone stands directly in front of a medium green cube with a truck left camera",
)
METAL = (
    "A medium polished white metal sphere bounces left with filled sunset reflections",
    "A large rough green metal cube moves right on the slate floor with a three-quarter right camera",
    "A large satin teal metal cylinder stands still with sunset reflections with an orbit camera",
    "A medium pink metal cone moves left on the stone floor with softbox reflections",
)


FRESH = {
    "glass": (
        "A large cyan glass ball stands still on an oak floor with a dolly in camera",
        "A medium white glass cube moves left with overcast reflections with a three-quarter left camera",
        "A large white glass cylinder stands still on the stone floor with a truck right camera",
        "A large orange glass cone moves right with filled sunset reflections",
        "A small green ball rolls behind a medium white glass cube on a slate floor with a tracking camera",
        "A medium white glass sphere passes in front of a red wooden cylinder with softbox reflections",
    ),
    "metal": (
        "A satin orange metal ball bounces left on an oak floor with overcast reflections",
        "A medium polished violet metal cube stands still on the stone floor with an orbit camera",
        "A large green metal cylinder moves left with sunset reflections with a three-quarter right camera",
        "A large rough blue metal cone stands still with softbox reflections with a truck left camera",
        "A small pink ball passes in front of a large satin white metal cylinder with filled sunset reflections",
        "A small polished white metal sphere collides with a medium red metal ball with a tracking camera",
    ),
    "opaque": (
        "A red wooden ball rolls right on the slate floor with a smooth tracking camera",
        "A small pink rubber cube moves left under light from the back with a three-quarter left camera",
        "A medium yellow plastic cylinder moves right with a smooth start on a stone floor",
        "A large white rubber cone stands still on an oak floor with an orbit camera",
        "A medium orange wooden cube passes behind a large green cone then cut to a tracking camera at frame 17",
        "A small cyan plastic sphere rolls behind a medium cyan cylinder on the slate floor",
    ),
}


SCALES = {
    "glass": (
        "A medium yellow glass sphere bounces right on a slate floor with softbox reflections",
        "A large white glass cube stands still on a stone floor with a three-quarter right camera",
        "A medium violet glass cylinder stands still on an oak floor with a truck left camera",
        "A large white glass cone moves left under light from the right",
        "A small white glass ball passes in front of a blue cylinder with a tracking camera",
        "A small wooden teal cube passes behind a large white glass cylinder on a slate floor with sunset reflections",
    ),
    "metal": (
        "A large rough violet metal ball moves right with softbox reflections",
        "A large blue metal cube moves left with overcast reflections with a three-quarter left camera",
        "A medium polished pink metal cylinder stands still with a dolly out camera",
        "A large satin yellow metal cone stands still on the stone floor with filled sunset reflections with an orbit camera",
        "A small polished white metal sphere rolls behind a large green plastic cube with a tracking camera",
        "A medium blue metal cube passes in front of a large pink wooden cylinder with sunset reflections",
    ),
    "opaque": (
        "A small teal ball bounces left with a high rebound on an oak floor",
        "A large violet wooden cube moves right under light from the centre with a three-quarter left camera",
        "A medium red rubber cylinder stands still with a pan left camera",
        "A large green plastic cone moves right on a slate floor with a tracking camera",
        "A yellow wooden sphere rolls behind a large orange cylinder on a stone floor then cut to a tracking camera at frame 18",
        "A small green cone passes in front of a medium white cube with a smooth tracking camera",
    ),
}


def run(weights, out, res, device, previous=None, joint=False, multiscale=False):
    fresh = joint or multiscale
    if fresh and previous:
        raise ValueError("Use fresh shots for the selected comparison")
    dst = out / res
    dst.mkdir(parents=True)
    nets = [
        load_shapes(weights / name / "shapes.pt", device)
        for name in ("semantic-stage", "semantic-mixed")
    ]
    names = ["old", "mixed"]
    if joint:
        nets.append(
            load_shapes(
                weights / "semantic-mixed/shapes.pt",
                device,
                second_classifier=weights / "semantic-stage/shapes.pt",
            )
        )
        names.append("joint")
    if multiscale:
        names.append("scales")
    reports = {}
    samples = []
    with io.get_writer(dst / "compare.mp4", fps=16, codec="libx264", quality=9) as writer:
        groups = (
            SCALES
            if multiscale
            else FRESH
            if joint
            else dict(glass=GLASS, metal=METAL, opaque=HELD)
        )
        for group, prompts in groups.items():
            total = np.zeros((len(names), 5, 5), dtype=np.int64)
            records = []
            for i, prompt in enumerate(prompts):
                folder = dst / f"{group}-{i}"
                if group == "opaque" and previous:
                    folder = previous / res / str(i)
                else:
                    opts = {}
                    if group == "opaque" and not fresh:
                        opts["floor"] = (None, "stone", "oak", "slate")[(i + i // 4) % 4]
                    take(
                        prompt,
                        folder,
                        weights=weights,
                        device=device,
                        resolution=res,
                        buffers=True,
                        **opts,
                    )
                info = json.loads((folder / "take.json").read_text())
                assert info["prompt"] == prompt
                with io.get_reader(folder / "take.mp4") as reader:
                    frames = np.stack([frame for frame in reader])
                assert frames.shape == (32, *reversed(RESOLUTIONS[res]), 3)
                cuts = [n for n, _ in parse(prompt).cuts]
                predicted = [classify(net, frames, temporal=True, cuts=cuts) for net in nets]
                if multiscale:
                    predicted.append(
                        classify(nets[-1], frames, temporal=True, cuts=cuts, multiscale=True)
                    )
                    assert np.array_equal(predicted[-1] == 0, predicted[-2] == 0)
                target = truth(folder)
                row = dict(prompt=prompt)
                for j, name in enumerate(names):
                    matrix, stats = measure(target, predicted[j])
                    total[j] += matrix
                    row[name] = stats
                records.append(row)
                if fresh or group != "opaque":
                    for k, (rgb, y, a, b) in enumerate(
                        zip(frames, target, *predicted[-2:], strict=True)
                    ):
                        panel = np.hstack([rgb, PALETTE[y], PALETTE[a], PALETTE[b]])
                        writer.append_data(panel)
                        if k == 11:
                            step = {"256x256": 2, "512x288": 4, "832x480": 6}[res]
                            samples.append(panel[::step, ::step])
            result = {}
            for matrix, name in zip(total, names, strict=True):
                changed = sum(row[name]["changed"] for row in records)
                stable = sum(row[name]["stable_pixels"] for row in records)
                result[name] = dict(
                    mean=foreground_iou(matrix),
                    iou=summarize(matrix),
                    binary=float(matrix[1:, 1:].sum() / (matrix.sum() - matrix[0, 0])),
                    change=changed / stable,
                )
            reports[group] = dict(summary=result, rows=records)
            print(res, group, {key: val["mean"] for key, val in result.items()}, flush=True)
            (dst / "metrics.json").write_text(json.dumps(reports, indent=2))
    with io.get_reader(dst / "compare.mp4") as r:
        assert r.count_frames() == (576 if fresh else 384)
    io.imwrite(
        dst / "samples.png",
        np.vstack([np.hstack(samples[i : i + 2]) for i in range(0, len(samples), 2)]),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("weights", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--previous", type=Path, help="Reuse prior opaque control clips")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--joint", action="store_true", help="Use new scenes to evaluate paired classifiers"
    )
    mode.add_argument(
        "--multiscale", action="store_true", help="Evaluate temporal voting across scales"
    )
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    for res in args.resolution:
        run(args.weights, args.out, res, args.device, args.previous, args.joint, args.multiscale)
