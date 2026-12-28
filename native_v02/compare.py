"""Paired v0.1 regression test plus v0.2 integration cases. Read-only checkpoints."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys
import torch
from engine import BG, SHAPES, grid, samples, target_path
from render import compose, load, parse, save

sys.path.append(str(Path(__file__).resolve().parents[1] / "native_v01"))
from model import Native as Legacy  # noqa: E402


def paired(old, new, device, seed):
    result = {}
    batch = samples(64, torch.Generator(device=device).manual_seed(seed))
    for name, model in [("v01", old), ("v02", new)]:
        rows = []
        for s in batch.split(4):
            truth = target_path(s)
            centers = model.centers(s)
            repeated = s.repeat_interleave(16, 0)

            def video(path, reference):
                xy = (grid(device) - path.reshape(-1, 1, 2)) / repeated[:, None, 3:4]
                color, alpha = new.layer(
                    xy,
                    s.new_tensor([[[1.0, 0.0, 0.0]]]),
                    s.new_tensor([[[-0.48]]]),
                    repeated[:, None, 5:],
                    0.0,
                    reference,
                )
                return torch.lerp(s.new_tensor(BG), color, alpha), alpha.bool()

            target, mask = video(truth, True)
            output = model(s).view_as(target) if name == "v01" else video(centers, False)[0]
            pred = (output - s.new_tensor(BG)).abs().amax(-1, keepdim=True) > 0.045
            rows.append(
                torch.stack(
                    [
                        (centers - truth).norm(dim=-1).flatten(),
                        (pred & mask).sum((1, 2)) / (pred | mask).sum((1, 2)),
                        ((output - target).abs() * mask).sum((1, 2)) / (3 * mask.sum((1, 2))),
                    ],
                    1,
                )
            )
        err, iou, mae = torch.cat(rows).T
        result[name] = dict(
            mean_center_px=err.mean().item(),
            p95_center_px=err.quantile(0.95).item(),
            mean_visible_iou=iou.mean().item(),
            foreground_mae=mae.mean().item(),
        )
    return result


def cases():
    for j, shape in enumerate(SHAPES):
        for finish in ["matte", "glossy"]:
            for light in ["left", "right", "centre"]:
                for i, action in enumerate(
                    ["bounces left", "passes behind", "passes in front of", "collides with"]
                ):
                    color = ["orange", "cyan", "pink", "red"][i]
                    second = "" if not i else " a matte blue " + SHAPES[(j + 1) % 3]
                    yield (
                        shape,
                        finish,
                        action,
                        f"a {finish} {color} {shape} {action}{second} under light from the {light}",
                    )


def extended(model, out):
    groups = defaultdict(list)
    examples = []
    for shape, finish, action, prompt in cases():
        spec = parse(prompt)
        result, alpha = compose(model, spec)
        target, mask = compose(model, spec, True)
        # Evaluate individual contours before occlusion, then the composited foreground.
        a, b = alpha > 0.5, mask.bool()
        iou = ((a & b).sum((2, 3, 4)) / (a | b).sum((2, 3, 4))).mean()
        region = b.any(0)
        mae = ((result - target).abs() * region).sum() / (3 * region.sum())
        for k in ["all", shape, finish, action]:
            groups[k].append(torch.stack([iou, mae]))
        if prompt in [
            "a glossy orange ball bounces left under light from the right",
            "a glossy cyan diamond passes behind a matte blue ball under light from the left",
            "a matte pink square passes in front of a matte blue diamond under light from the right",
            "a glossy red ball collides with a matte blue square under light from the left",
        ]:
            examples.append(result)
            print(prompt, flush=True)
    save(out / "examples.mp4", torch.cat(examples))
    stats = {}
    for k, v in groups.items():
        t = torch.stack(v)
        stats[k] = dict(
            clips=len(v),
            layer_iou=t[:, 0].mean().item(),
            foreground_mae=t[:, 1].mean().item(),
            worst_clip_mae=t[:, 1].max().item(),
        )
    return stats


@torch.inference_mode()
def run(old_weights, new_weights, out, device):
    out.mkdir(exist_ok=True, parents=True)
    old = Legacy()
    old.load_state_dict(torch.load(old_weights, map_location="cpu", weights_only=True))
    old.eval().to(device)
    model = load(new_weights, device)
    metrics = {}
    for seed in (20401, 20402, 20403):
        metrics[str(seed)] = paired(old, model, device, seed)
        print(seed, metrics[str(seed)], flush=True)
    metrics["extended"] = extended(model, out)
    print(metrics["extended"])
    (out / "comparison.json").write_text(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("old_weights")
    p.add_argument("new_weights")
    p.add_argument("out", type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    run(**vars(p.parse_args()))
