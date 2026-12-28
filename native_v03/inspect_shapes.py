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


def inspect(weights, clip, out, device, temporal=False, cut=(), multiscale=False):
    if cut and not temporal:
        raise ValueError("Use --cut with --temporal")
    if multiscale and not temporal:
        raise ValueError("Use --multiscale with --temporal")
    net = load_shapes(weights, device)
    out.mkdir(parents=True)
    batches = []
    pending = []

    def emit(writer):
        batch = classify(net, np.stack(pending), temporal=temporal, cuts=cut, multiscale=multiscale)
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
    torch.set_num_threads(4)
    inspect(**vars(p.parse_args()))
