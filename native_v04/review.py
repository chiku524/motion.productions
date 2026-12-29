"""Create a labelled four-panel review of every fresh 832x480 clip."""

import argparse
from pathlib import Path

import imageio.v2 as io
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import torch
from track import CLASSES, load_shapes, load_role, track
from challenge import PROMPTS
from direct import parse


def review(root, weights, folder, out, device):
    net = load_shapes(root / "semantic-mixed/shapes.pt", device)
    role = load_role(weights, device)
    font = ImageFont.load_default(size=18)
    small = ImageFont.load_default(size=15)
    out.mkdir(parents=True)
    stills = []
    with io.get_writer(out / "comparison.mp4", fps=16, quality=9) as writer:
        for i, prompt in enumerate(PROMPTS):
            path = folder / "832x480" / str(i)
            video = np.stack(io.mimread(path / "take.mp4"))
            plan = parse(prompt)
            base, _, mask, records = track(net, role, video, [c for c, _ in plan.cuts])
            truth = np.load(path / "take.npz")["instance_id"] == 1
            cue = plan.objects[0].shape
            hidden = np.flatnonzero(~truth.any((1, 2)))
            selected = min(31, int(hidden[-1]) + 3) if len(hidden) else 16
            for j, rgb in enumerate(video):
                img = Image.new("RGB", (1040, 688), "#101827")
                draw = ImageDraw.Draw(img)
                draw.text(
                    (16, 8),
                    f"Motion Productions     /     Native v0.4      /      {i + 1:02} / 12     /     Frame {j + 1:02}",
                    fill="#7bead0",
                    font=font,
                )
                draw.text((16, 34), prompt, fill="white", font=small)
                panels = [
                    ("Decoded RGB", None),
                    ("Reference  /  visible target", truth[j]),
                    ("v0.3  /  requested shape: " + cue, base[j] == CLASSES.index(cue)),
                    ("v0.4  /  small subject   /   " + (records[j]["shape"] or "unknown"), mask[j]),
                ]
                for k, (caption, m) in enumerate(panels):
                    x, y = 12 + (k % 2) * 516, 60 + (k // 2) * 314
                    draw.text((x, y), caption, fill="white", font=font)
                    frame = rgb
                    if m is not None:
                        frame = rgb // 3
                        frame[m] = [65, 245, 193]
                    img.paste(Image.fromarray(frame).resize((500, 288)), (x, y + 24))
                writer.append_data(np.asarray(img))
                if j == selected:
                    stills.append(np.asarray(img.resize((520, 344))))
    with io.get_reader(out / "comparison.mp4") as reader:
        assert sum(1 for _ in reader) == len(PROMPTS) * 32
    io.imwrite(
        out / "samples.png",
        np.vstack([np.hstack(stills[i : i + 2]) for i in range(0, len(stills), 2)]),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "weights", "folder", "out"):
        p.add_argument(key, type=Path)
    p.add_argument("--device", default="cuda")
    torch.set_num_threads(4)
    review(**vars(p.parse_args()))
