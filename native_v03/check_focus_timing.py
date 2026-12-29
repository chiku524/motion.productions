"""Compare full-shot and timed focus pulls with matched centre-ray buffers."""

import argparse
import json
from pathlib import Path

import imageio.v2 as io
import numpy as np
import torch

from direct import RESOLUTIONS, parse
from take import take


CASES = (
    (
        "A large orange wooden ball stands in front of a large green wooden cube",
        "first",
        "second",
        12,
        21,
    ),
    (
        "A small blue cylinder stands behind a red ball with a truck left camera moving from frame 6 to 24",
        "second",
        "first",
        6,
        16,
    ),
    (
        "A small violet ball rolls behind a yellow cube and in front of a green cylinder then cut to a tracking camera at frame 16",
        "second",
        "third",
        14,
        26,
    ),
)


def run(root, out, res, device):
    dst = out / res
    dst.mkdir(parents=True)
    rows = []
    samples = []
    step = {"256x256": 2, "512x288": 4, "832x480": 6}[res]
    with io.get_writer(dst / "compare.mp4", fps=16, codec="libx264", quality=9) as writer:
        for i, (shot, src, target, a, b) in enumerate(CASES):
            videos = []
            metadata = []
            depths = []
            for j in (0, 1):
                prompt = shot
                if j:
                    prompt += f" shifting focus from the {src} to the {target} subject from frame {a} to {b}"
                folder = dst / f"{i}-{j}"
                take(
                    prompt,
                    folder,
                    weights=root,
                    device=device,
                    resolution=res,
                    buffers=True,
                    motion_blur=i == 2,
                    lens_preview=i != 0,
                    focus=None if j else f"{src}-to-{target}",
                )
                meta = json.loads((folder / "take.json").read_text())
                assert meta["focus"] == f"{src}-to-{target}"
                assert meta.get("focus_frames") == ([a, b] if j else None)
                metadata.append(meta["frames"])
                depths.append([r["focus_distance"] for r in meta["frames"]])
                with io.get_reader(folder / "take.mp4") as reader:
                    frames = np.stack([f for f in reader])
                assert frames.shape == (32, *reversed(RESOLUTIONS[res]), 3)
                videos.append(frames)
            for x, y in zip(*metadata, strict=True):
                assert x["objects"] == y["objects"] and x["camera"] == y["camera"]
            with np.load(dst / f"{i}-0/take.npz") as p, np.load(dst / f"{i}-1/take.npz") as q:
                assert all(np.array_equal(p[k], q[k]) for k in ("instance_id", "range_world"))
                ids = p["instance_id"]
            assert depths[0][0] == depths[1][0] and depths[0][-1] == depths[1][-1]
            row = dict(prompt=prompt, depths=depths, preview=i != 0, blur=i == 2)
            if i == 0:
                assert np.all(np.diff(depths[0]) > 0)
                assert (np.flatnonzero(np.diff(depths[1])) + 2).tolist() == list(
                    range(a + 1, b + 1)
                )
                # Compare horizontal detail inside the same visible surfaces.
                delta = np.abs(np.diff(videos[1].astype(float), axis=2)).mean(-1)
                details = []
                for n in (1, 2):
                    mask = (ids[:, :, 1:] == n) & (ids[:, :, :-1] == n)
                    details.append(
                        [float(delta[s][mask[s]].mean()) for s in (slice(0, a), slice(b - 1, None))]
                    )
                row["detail"] = details
                assert details[0][0] > details[0][1] and details[1][1] > details[1][0]
            pair = np.concatenate(videos, axis=2)
            for frame in pair:
                writer.append_data(frame)
            samples.append(np.hstack([pair[k, ::step, ::step] for k in (a - 1, 15, b - 1)]))
            rows.append(row)
            print(res, i, row.get("detail"), flush=True)
    with io.get_reader(dst / "compare.mp4") as reader:
        assert reader.count_frames() == 32 * len(CASES)
    (dst / "metrics.json").write_text(json.dumps(rows, indent=2))
    io.imwrite(dst / "samples.png", np.vstack(samples))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--resolution", nargs="+", choices=RESOLUTIONS, default=["256x256"])
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = p.parse_args()
    torch.set_num_threads(4)
    for shot, src, target, a, b in CASES:
        parse(
            shot + f" shifting focus from the {src} to the {target} subject from frame {a} to {b}"
        )
    for res in args.resolution:
        run(args.root, args.out, res, args.device)
