"""Measure visible shape recall before and after full occlusion using native buffers."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from check_shapes import foreground_iou, truth
from direct import RESOLUTIONS, parse
from inspect_shapes import PALETTE
from shape_net import classify, load_shapes
from return_metrics import evaluate
from take import take

PROMPTS = (
    "A small red wooden sphere rolls behind a large white rubber cube on an oak floor",
    "A small blue sphere passes behind a large blue cylinder with a tracking camera",
    "A small white plastic cube passes behind a large white rubber cylinder from right to left",
    "A small orange cone passes behind a large teal cube with a smooth tracking camera",
    "A small green cylinder passes behind a large green cube on the stone floor",
    "A small pink wooden sphere rolls behind a large satin white metal cylinder with softbox reflections",
    "A small cyan ball stands directly behind a large cyan cube with a truck left camera",
    "A small blue cylinder stands directly behind a large red cube with a truck right camera",
    "A small yellow metal cone stands directly behind a large green cylinder with sunset reflections with a truck right camera",
    "A small red wooden cube passes behind a large white glass cylinder on a slate floor",
    "A small green sphere rolls behind a large cyan glass cube with overcast reflections with a tracking camera",
    "A small pink glass cone passes behind a large white cylinder with a fixed camera",
    "A small violet metal sphere rolls behind a large orange cube and behind a large blue cylinder",
    "A small orange cube passes behind a large yellow cylinder and behind a large red cylinder from right to left with a tracking camera",
    "A small blue wooden cone passes behind a large orange cube then cut to a tracking camera at frame 16",
    "A small red cylinder passes behind a large white cube with a tracking camera then cut to a fixed camera at frame 18",
)
MODES = ("frame", "temporal", "extended")


def run(root, out, res, device):
    dst = out / res
    dst.mkdir(parents=True)
    net = load_shapes(root / "semantic-mixed/shapes.pt", device)
    results = []
    totals = {name: np.zeros((5, 5), dtype=np.int64) for name in MODES}
    samples = []
    with io.get_writer(dst / "returns.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, prompt in enumerate(PROMPTS):
            plan = parse(prompt)
            folder = dst / str(i)
            take(prompt, folder, weights=root, device=device, resolution=res, buffers=True)
            with io.get_reader(folder / "take.mp4") as reader:
                frames = np.stack([rgb for rgb in reader])
            assert frames.shape == (32, *reversed(RESOLUTIONS[res]), 3)
            cuts = [f for f, _ in plan.cuts]
            outputs = {
                name: classify(
                    net,
                    frames,
                    temporal=name != "frame",
                    cuts=cuts if name != "frame" else (),
                    extended=name == "extended",
                )
                for name in MODES
            }
            y = truth(folder)
            for name, pred in outputs.items():
                assert np.array_equal(pred == 0, outputs["frame"] == 0)
                totals[name] += np.bincount((5 * y + pred).ravel(), minlength=25).reshape(5, 5)
            with np.load(folder / "take.npz") as data:
                ids = data["instance_id"]
            meta = json.loads((folder / "take.json").read_text())
            records = evaluate(ids, meta["frames"][0]["objects"], outputs)
            results.append(dict(prompt=prompt, events=records))
            selected = records[0]["after"][-1] if records else 16
            for k, (rgb, labels, a, b) in enumerate(
                zip(frames, y, outputs["temporal"], outputs["extended"], strict=True), 1
            ):
                panel = np.hstack([rgb, PALETTE[labels], PALETTE[a], PALETTE[b]])
                writer.append_data(panel)
                if k == selected:
                    step = {"256x256": 2, "512x288": 4, "832x480": 6}[res]
                    samples.append(panel[::step, ::step])
    with io.get_reader(dst / "returns.mp4") as reader:
        assert reader.count_frames() == len(PROMPTS) * 32
    io.imwrite(
        dst / "samples.png",
        np.vstack([np.hstack(samples[j : j + 2]) for j in range(0, len(samples), 2)]),
    )
    all_events = [event for shot in results for event in shot["events"]]
    summary = {}
    for name in MODES:
        summary[name] = dict(
            events=len(all_events),
            first=sum(event[name]["recall"][0] >= 0.5 for event in all_events),
            within_three=sum(event[name]["first"] is not None for event in all_events),
            hidden=sum(
                event["hidden"][1] - event["hidden"][0] + 1
                for event in all_events
                if event[name]["false_frames"] is not None
            ),
            false_frames=sum(event[name]["false_frames"] or 0 for event in all_events),
            mean_iou=foreground_iou(totals[name]),
        )
    (dst / "metrics.json").write_text(json.dumps(dict(summary=summary, shots=results), indent=2))
    print(res, summary, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    args = p.parse_args()
    torch.set_num_threads(4)
    for prompt in PROMPTS:
        parse(prompt)
    for res in args.resolution:
        run(args.root, args.out, res, args.device)
