"""Unseen renders and decoded video evaluation for RGB-only target visibility."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch
from torch.nn.functional import normalize
from observer import load_observer, synthetic, rgb, COLORS
from learn import load_field


def predictions(model, images, targets):
    yield "learned", model(images, targets) > 0
    # Colour-only comparison, no position or instance IDs at inference.
    cosine = (normalize(images, dim=-1) * normalize(targets, dim=-1)[:, None, None, :]).sum(-1)
    yield "cosine", (cosine > 0.97) & (images.amax(-1) > 0.22)


def mask_metrics(mask, truth, targets):
    union = (mask | truth).sum((1, 2))
    iou = (mask & truth).sum((1, 2)) / union.clamp_min(1)
    present = truth.sum((1, 2)) >= 12
    absent = truth.sum((1, 2)) == 0
    by_color = {}
    for name in COLORS:
        select = present & (targets == targets.new_tensor(rgb(name))).all(-1)
        if select.any():
            by_color[name] = round(iou[select].mean().item(), 4)
    return dict(
        present=int(present.sum()),
        absent=int(absent.sum()),
        mean_iou=iou[present].mean().item(),
        absent_false_positives=int((mask[absent].sum((1, 2)) >= 12).sum()),
        detected=int((mask[present].sum((1, 2)) >= 12).sum()),
        per_colour=by_color,
    )


@torch.inference_mode()
def evaluate(geometry, out, held, device, seed=65219, previous=None):
    model = load_observer(out / "observer.pt", device)
    images, labels, targets = synthetic(load_field(geometry, device), seed, 256)
    report = {
        k: mask_metrics(m, labels.bool(), targets) for k, m in predictions(model, images, targets)
    }
    if previous is not None:
        prior = load_observer(previous, device)
        report["previous"] = mask_metrics(prior(images, targets) > 0, labels.bool(), targets)
        print({k: (r["mean_iou"], r["absent_false_positives"]) for k, r in report.items()})
        (out / f"unseen-{seed}.json").write_text(json.dumps(report, indent=2))
        return
    for k in report:
        report[k]["clips"] = []
    overlays = []
    for i in range(16):
        metadata = json.loads((held / f"{i:02}.json").read_text())
        desired = metadata["frames"][0]["objects"][0]["color"]
        truth = np.array([r["visible_pixels"][0] for r in metadata["frames"]])
        video = np.asarray(io.mimread(held / f"{i:02}.mp4"))
        x = torch.tensor(video, device=device, dtype=torch.float32) / 255
        conditions = x.new_tensor(desired)[None].expand(len(x), -1)
        for name, mask in predictions(model, x, conditions):
            count = mask.sum((1, 2)).cpu().numpy()
            present = truth >= 24
            hidden = truth == 0
            seen = count >= 12
            report[name]["clips"].append(
                dict(
                    index=i,
                    frames=len(video),
                    visible=int(present.sum()),
                    invisible=int(hidden.sum()),
                    missed=int((present & ~seen).sum()),
                    false_positive=int((hidden & seen).sum()),
                    area_mae=float(np.abs(count - truth).mean()),
                )
            )
            if name == "learned":
                raw = mask.cpu().numpy()
                highlighted = video.copy()
                highlighted[raw] = [255, 255, 255]
                pair = np.concatenate([video, highlighted], axis=2)
                overlays.append(pair)
        del mask, x
    for name in report:
        data = report[name]["clips"]
        report[name]["summary"] = {
            k: sum(row[k] for row in data)
            for k in ("frames", "visible", "invisible", "missed", "false_positive")
        }
        print(name, {k: v for k, v in report[name].items() if k != "clips"})
    io.mimwrite(out / "masks.mp4", np.concatenate(overlays), fps=16, codec="libx264", quality=9)
    (out / "report.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("geometry", "out", "held"):
        p.add_argument(name, type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--seed", type=int, default=65219)
    p.add_argument(
        "--previous",
        type=Path,
        help="Compare fresh stills with a second checkpoint, skipping video",
    )
    torch.set_num_threads(4)
    evaluate(**vars(p.parse_args()))
