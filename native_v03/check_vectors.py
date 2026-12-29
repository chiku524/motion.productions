"""Benchmark pose-aware frame correspondence on the native acceptance reel."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np

from direct import RESOLUTIONS
from motion_vectors import analyze
from showcase import SCENES


def run(root, out):
    out.mkdir(parents=True)
    metrics = {}
    images = []
    with io.get_writer(out / "transitions.mp4", fps=16, codec="libx264", quality=9) as writer:
        for res in RESOLUTIONS:
            rows = {}
            for i, (name, prompt, _) in enumerate(SCENES):
                src = root / res / str(i)
                meta = json.loads((src / "take.json").read_text())
                assert meta["prompt"] == prompt
                folder = out / str(i) if res == "256x256" else None
                result = analyze(src / "take.mp4", folder)
                assert 0 < result["valid"] <= result["foreground"]
                rows[name] = result
                if folder:
                    with np.load(folder / "motion.npz") as data, np.load(src / "take.npz") as truth:
                        flow = data["flow"]
                        mask = data["valid"]
                        ids = truth["instance_id"]
                        assert mask.shape == ids[:-1].shape and mask.sum() == result["valid"]
                        assert (flow[~mask] == 0).all() and np.isfinite(flow).all()
                        for start in result["cuts"]:
                            assert not mask[start - 2].any()
                        t, y, x = np.nonzero(mask)
                        u, v = np.rint(flow[t, y, x] + np.column_stack([x, y])).astype(int).T
                        assert np.array_equal(ids[t, y, x], ids[t + 1, v, u])
                    samples = []
                    with (
                        io.get_reader(src / "take.mp4") as original,
                        io.get_reader(folder / "motion.mp4") as motion,
                    ):
                        for k, (rgb, vectors) in enumerate(zip(original, motion, strict=True)):
                            panel = np.hstack([rgb, vectors])
                            writer.append_data(panel)
                            if k in (6, 17, 23):
                                samples.append(panel[::2, ::2])
                    images.append(np.hstack(samples))
            metrics[res] = rows
            valid = sum(r["valid"] for r in rows.values())
            total = sum(r["foreground"] for r in rows.values())
            print(
                res,
                valid,
                total,
                [
                    round(sum(r["mae"][key] * r["valid"] for r in rows.values()) / valid, 4)
                    for key in ("fixed", "translation", "rigid")
                ],
                flush=True,
            )
    with io.get_reader(out / "transitions.mp4") as reader:
        assert reader.count_frames() == 32 * len(SCENES)
    io.imwrite(out / "samples.png", np.vstack(images))
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path, help="Completed showcase output")
    p.add_argument("out", type=Path)
    args = p.parse_args()
    run(args.root, args.out)
