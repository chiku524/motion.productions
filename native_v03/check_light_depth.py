"""Check depth-axis lighting against reversed sweeps and unchanged geometry."""

import json
import argparse
from pathlib import Path
import imageio.v2 as io
import numpy as np
from take import take


def run(weights, out, device, resolution):
    folder = out / resolution
    folder.mkdir(parents=True)
    records = []
    for finish in ("rubber", "wooden", "metal"):
        videos = []
        for src, dst in (("front", "back"), ("back", "front")):
            shot = folder / f"{finish}-{src}"
            take(
                f"A large orange {finish} sphere stands still under light moving from {src} to {dst}",
                shot,
                weights=weights,
                device=device,
                resolution=resolution,
                buffers=True,
            )
            with np.load(shot / "take.npz") as data:
                for key in ("range_world", "instance_id"):
                    arr = data[key]
                    assert (arr == arr[:1]).all()
                mask = data["instance_id"][0] == 1
                if src == "front":
                    target = mask.copy()
                    depth = data["range_world"][0].copy()
                else:
                    assert np.array_equal(mask, target) and np.array_equal(
                        depth, data["range_world"][0]
                    )
            video = np.stack(io.mimread(shot / "take.mp4", memtest=False))
            videos.append(video if src == "front" else video[::-1])
        a, b = videos
        assert a.shape[0] == 32 and target.any()
        error = float(np.abs(a[:, target].astype(np.int16) - b[:, target]).mean())
        change = float(np.abs(a[0, target].astype(np.int16) - a[-1, target]).mean())
        assert error < change
        records.append(dict(finish=finish, reversal_mae=error, endpoint_mae=change))
        io.imwrite(folder / f"{finish}.png", np.hstack([a[i] for i in (0, 15, 31)]))
    (folder / "metrics.json").write_text(json.dumps(records, indent=2))
    print(resolution, records, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("weights", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--resolution", required=True)
    parser.add_argument("--device", default="cuda")
    run(**vars(parser.parse_args()))
