"""Fresh challenges reserved for the final comparison."""

import argparse
from pathlib import Path
import torch
from role import parse
from take import take

PROMPTS = (
    "A small blue wooden sphere rolls behind a large orange rubber cube with a tracking camera",
    "A small yellow cone passes behind a large yellow cylinder with a smooth tracking camera",
    "A small pink metal cylinder stands directly behind a large green cube with a truck left camera",
    "A small teal cube stands directly behind a large white cylinder with a truck right camera",
    "A small green wooden sphere rolls behind a large white glass cylinder with a smooth tracking camera",
    "A small yellow cylinder passes behind a large blue glass cube from right to left",
    "A small purple cone passes behind a large teal glass cylinder with a tracking camera",
    "A small orange cube passes behind a large white glass cylinder on a stone floor",
    "A small pink cube passes behind a large pink cube with a tracking camera",
    "A small blue cylinder passes behind a large blue cylinder from right to left",
    "A small red cube passes behind a large cyan cube then cut to a tracking camera at frame 16",
    "A small white cylinder passes behind a large orange cylinder with a smooth tracking camera",
)

SIZES = ("256x256", "512x288", "832x480")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    torch.set_num_threads(4)
    for prompt in PROMPTS:
        parse(prompt)
    for size in SIZES:
        for i, prompt in enumerate(PROMPTS):
            take(
                prompt,
                args.out / size / str(i),
                weights=args.root,
                device="cuda",
                resolution=size,
                buffers=True,
            )
            print(size, i, flush=True)
