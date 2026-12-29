"""Render an offline, labelled side-by-side comparison from saved predictions."""

import argparse
from pathlib import Path
import json
import imageio.v2 as io
from PIL import Image, ImageDraw, ImageFont
import numpy as np
from identify import overlay, COLOURS


def review(source, first, second, out, size):
    out.mkdir(parents=True)
    title = ImageFont.load_default(size=22)
    text = ImageFont.load_default(size=17)
    samples = []
    rows = json.loads((first / f"{size}.json").read_text())["rows"]
    with io.get_writer(out / "comparison.mp4", fps=16, quality=9) as writer:
        for i, row in enumerate(rows):
            spec = row["spec"]
            path = source / size / str(i)
            with np.load(first / f"{size}-{i}.npz") as d:
                base = d["v04"]

            with np.load(second / f"{size}-{i}.npz") as d:
                varied = d["v05"]
                assert np.array_equal(base, d["v04"])
            with np.load(path / "target.npz") as d:
                ids = d["ids"]
            with io.get_reader(path / "take.mp4") as reader:
                for j, rgb in enumerate(reader):
                    panel = Image.new("RGB", (1088, 736), "#0c1422")
                    draw = ImageDraw.Draw(panel)
                    draw.text(
                        (18, 10),
                        f"MOTION   /   Native tracking     {i + 1:02} of {len(rows)}",
                        fill="white",
                        font=title,
                    )
                    view = "Reverse angle" if spec.get("reverse") else "Forward view"
                    cut = spec["cut"]
                    timing = f"Cut at {cut}" if cut else "Continuous"
                    draw.text(
                        (690, 13),
                        f"{view}     /     {timing}     /     Frame {j + 1:02}",
                        fill="#b7cbe3",
                        font=text,
                    )
                    for k in range(2):
                        label = f"{k + 1}    {spec['colours'][k]} {spec['materials'][k]} {spec['shapes'][k]}"
                        draw.text((20 + 280 * k, 44), label, fill=tuple(COLOURS[k + 1]), font=text)
                    draw.rectangle((690, 48, 1066, 53), fill="#20354e")
                    draw.rectangle((690, 48, 690 + round(376 * (j + 1) / 32), 53), fill="#65e6c8")
                    if cut:
                        x = 690 + round(376 * (cut - 1) / 32)
                        draw.line((x, 43, x, 58), fill="#ffad40", width=3)
                    for k, (caption, m) in enumerate(
                        [
                            ("RGB   /   original render", None),
                            ("Reference   /   visible surfaces", ids),
                            ("v0.4   /   size roles", base),
                            ("v0.5   /   varied views", varied),
                        ]
                    ):
                        x = 20 + 528 * (k % 2)
                        y = 77 + 326 * (k // 2)
                        draw.text((x, y), caption, fill="#dde8f6", font=text)
                        frame = Image.fromarray(rgb if m is None else overlay(rgb, m[j]))
                        panel.paste(frame.resize((512, 288)), (x, y + 24))
                    writer.append_data(np.asarray(panel))
                    if j == 28:
                        samples.append(np.asarray(panel.resize((408, 276))))
    with io.get_reader(out / "comparison.mp4") as reader:
        assert sum(1 for _ in reader) == 32 * len(rows)
    io.imwrite(
        out / "samples.png",
        np.vstack([np.hstack(samples[i : i + 4]) for i in range(0, len(samples), 4)]),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("source", "first", "second", "out"):
        p.add_argument(name, type=Path)
    p.add_argument("--size", default="512x288")
    review(**vars(p.parse_args()))
