"""Small neural fields and synthetic supervision. No pretrained components."""

import torch
from torch import nn

N, SIZE, FLOOR = 16, 128, 116
BG = (0.04, 0.07, 0.13)
SHAPES = ("ball", "square", "diamond")


def grid(device):
    u = torch.arange(SIZE, device=device, dtype=torch.float32)
    y, x = torch.meshgrid(u, u, indexing="ij")
    return torch.stack((x, y), -1).reshape(-1, 2)


def samples(n, g):
    u = torch.rand(n, 8, device=g.device, generator=g)
    return u.new_tensor([18, 18, 42, 8, 0.5, 0.2, 0.2, 0.2]) + u * u.new_tensor(
        [91, 91, 42, 7, 0.35, 0.8, 0.8, 0.8]
    )


def target_path(s):
    t = torch.linspace(0, 1, N, device=s.device)
    e = t * (1 + 2 * s[:, 4:5])
    h = torch.where(e <= 1, 1 - e.square(), (e - 1) * (2 * s[:, 4:5] - (e - 1)))
    return torch.stack((torch.lerp(s[:, :1], s[:, 1:2], t), FLOOR - s[:, 3:4] - s[:, 2:3] * h), -1)


def features(xy):
    x, y = xy.clamp(-2, 2).split(1, -1)
    return torch.cat(
        [x, y, (x * x + y * y).sqrt(), torch.maximum(x.abs(), y.abs()), x.abs() + y.abs()], -1
    )


def target_field(f, kind, light):
    # Shape-specific unit contours. Flat tiles have a softly rounded finish.
    x, y = f[:, :, :2].split(1, -1)
    d = (f[:, :, 2:] * kind).sum(-1, keepdim=True)
    roundness = 0.45 + 0.55 * kind[:, :, :1]
    z = (1 - ((x * x + y * y) * roundness.square())).clamp_min(0).sqrt()
    diffuse = (roundness * (light * x - 0.6 * y) + 0.64 * z).clamp(0, 1)
    shine = (roundness * (light * 0.55 * x - 0.33 * y) + 0.9 * z).clamp(0, 1).pow(24)
    return torch.cat([1 - d, 0.3 + 0.7 * diffuse, shine], -1)


def paint(values, rgb, gloss, reference=False):
    distance, shade, highlight = values.split(1, -1)
    base = rgb * shade
    color = torch.lerp(base, torch.ones_like(base), gloss * 0.85 * highlight)
    alpha = (distance >= 0).float() if reference else (distance * 450).sigmoid()
    return color, alpha


def mlp(inputs, width, outputs):
    return nn.Sequential(
        nn.Linear(inputs, width),
        nn.SiLU(),
        nn.Linear(width, width),
        nn.SiLU(),
        nn.Linear(width, width),
        nn.SiLU(),
        nn.Linear(width, outputs),
    )


class Native(nn.Module):
    def __init__(self):
        super().__init__()
        self.path = mlp(5, 96, 2 * N)
        self.field = mlp(9, 64, 3)

    def centers(self, s):
        return (
            self.path(s[:, :5] / s.new_tensor([64, 64, 64, 12, 0.67]) - 1).view(-1, N, 2) + 1
        ) * 64

    def predict(self, f, kind, light):
        v = self.field(
            torch.cat([f, kind.expand(*f.shape[:-1], 3), light.expand(*f.shape[:-1], 1)], -1)
        )
        return torch.cat([v[:, :, :1], v[:, :, 1:].sigmoid()], -1)

    def layer(self, xy, kind, light, rgb, gloss, reference=False):
        f = features(xy)
        values = (target_field if reference else self.predict)(f, kind, light)
        return paint(values, rgb, gloss, reference)
