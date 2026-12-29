"""Write a shape label map for each frame of a native studio clip."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from direct import RESOLUTIONS
from shape_net import CLASSES, classify, load_shapes

PALETTE = np.array(
    [[16, 21, 39], [61, 215, 192], [246, 162, 54], [215, 100, 180], [144, 140, 254]], dtype=np.uint8
)


def inspect(
    weights,
    clip,
    out,
    device,
    temporal=False,
    cut=(),
    multiscale=False,
    return_weights=None,
    stationary=False,
):
    if cut and not temporal:
        raise ValueError("Use --cut with --temporal")
    if multiscale and not temporal:
        raise ValueError("Use --multiscale with --temporal")
    if stationary and (not temporal or multiscale or return_weights is not None):
        raise ValueError("Use --stationary with ordinary --temporal only")
    model = None
    if return_weights is not None:
        from return_net import load_return

        if not temporal or multiscale:
            raise ValueError("Use --return-weights with ordinary --temporal only")
        model = load_return(return_weights, device)
    net = load_shapes(weights, device)
    out.mkdir(parents=True)
    batches = []
    pending = []

    def emit(writer):
        batch = classify(
            net,
            np.stack(pending),
            temporal=temporal,
            cuts=cut,
            multiscale=multiscale,
            return_model=model,
        )
        if stationary:
            from stationary import stationary_memory

            batch = stationary_memory(batch, cut)
        batches.append(batch)
        for frame, labels in zip(pending, batch, strict=True):
            writer.append_data(np.hstack([frame, PALETTE[labels]]))
        pending.clear()

    with io.get_reader(clip) as reader:
        fps = reader.get_meta_data()["fps"]
        with io.get_writer(out / "shapes.mp4", fps=fps, codec="libx264", quality=9) as writer:
            for i, frame in enumerate(reader):
                if (
                    i >= 64
                    or frame.ndim != 3
                    or frame.shape[2] != 3
                    or frame.shape[1::-1] not in RESOLUTIONS.values()
                ):
                    raise ValueError("Expected at most 64 native RGB frames")
                pending.append(frame)
                if not temporal and len(pending) == 8:
                    emit(writer)
            if pending:
                emit(writer)
    if not batches:
        raise ValueError("Empty clip")
    labels = np.concatenate(batches)
    with io.get_reader(out / "shapes.mp4") as reader:
        if reader.count_frames() != len(labels):
            raise ValueError("Failed to decode the complete shape preview")
    np.savez_compressed(out / "shapes.npz", labels=labels)
    report = dict(
        classes=CLASSES,
        colours=PALETTE.tolist(),
        fps=fps,
        **(dict(temporal=True, cuts=sorted(set(cut))) if temporal else {}),
        pixels=[np.bincount(f.ravel(), minlength=len(CLASSES)).tolist() for f in labels],
    )
    if stationary:
        report["stationary"] = True
    if model is not None:
        report["return_weights"] = return_weights.name
    if multiscale:
        report["multiscale"] = True
    (out / "shapes.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("weights", "clip", "out"):
        p.add_argument(name, type=Path)
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument(
        "--multiscale",
        action="store_true",
        help="Pool four image scales with --temporal",
    )
    p.add_argument(
        "--temporal", action="store_true", help="Pool shape evidence over neighbouring frames"
    )
    p.add_argument(
        "--cut",
        type=int,
        action="append",
        default=[],
        help="One-based frame starting a new view, repeat for each cut",
    )
    p.add_argument("--return-weights", type=Path, help="Optional temporal shape checkpoint")
    p.add_argument(
        "--stationary",
        action="store_true",
        help="Fixed camera and one mover behind an opaque obstacle",
    )
    torch.set_num_threads(4)
    inspect(**vars(p.parse_args()))
