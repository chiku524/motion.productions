"""Motion v0.1. Scene columns are start x, end x, drop height, radius, rebound, R, G, B."""

import torch
from torch import nn

SIZE, FRAMES, FLOOR = 128, 16, 116
BG = (0.04, 0.07, 0.13)


def scenes(n, generator):
    u = torch.rand(n, 8, generator=generator, device=generator.device)
    return u.new_tensor([18, 18, 42, 8, 0.5, 0.2, 0.2, 0.2]) + u * u.new_tensor(
        [91, 91, 42, 7, 0.35, 0.8, 0.8, 0.8]
    )


def grid(device):
    y, x = torch.meshgrid(*[torch.arange(SIZE, device=device)] * 2, indexing="ij")
    return torch.stack([x, y], -1).float().reshape(-1, 2)


def network(inputs, outputs):
    return nn.Sequential(
        nn.Linear(inputs, 64),
        nn.SiLU(),
        nn.Linear(64, 64),
        nn.SiLU(),
        nn.Linear(64, 64),
        nn.SiLU(),
        nn.Linear(64, outputs),
    )


class Native(nn.Module):
    def __init__(self):
        super().__init__()
        self.path = network(5, FRAMES * 2)
        self.field = network(5, 4)

    def centers(self, s):
        features = s[:, :5] / s.new_tensor([64, 64, 64, 12, 0.67]) - 1
        return (self.path(features).view(-1, FRAMES, 2) + 1) * 64

    def pixels(self, xy, rgb):
        out = self.field(torch.cat([xy.clamp(-2, 2), rgb.expand(*xy.shape[:-1], 3)], -1)).sigmoid()
        return out[:, :, :3], out[:, :, 3:]

    def forward(self, s):
        centers = self.centers(s).reshape(-1, 1, 2)
        repeated = s.repeat_interleave(FRAMES, 0)
        xy = (grid(s.device) - centers) / repeated[:, None, 3:4]
        color, alpha = self.pixels(xy, repeated[:, None, 5:])
        return torch.lerp(s.new_tensor(BG), color, alpha).view(-1, FRAMES, SIZE, SIZE, 3)
