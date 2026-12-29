"""Seamless procedural floors with eight-tap anisotropic texture sampling."""

import math

import torch
import torch.nn.functional as F

FLOORS = ("stone", "slate", "oak")


def surface(x, z, kind):
    # Periodic six-unit texture domain on the ground plane.
    u = x * math.tau / 6
    v = z * math.tau / 6
    ripple = (
        torch.sin(4 * u - 2 * v)
        + 0.45 * torch.sin(9 * u + 3 * v)
        + 0.2 * torch.cos(20 * u - 15 * v)
    )
    speckle = torch.sin(77 * u + 31 * v) * torch.cos(47 * v - 33 * u) + 0.5 * torch.sin(
        117 * u - 87 * v
    )
    if kind == "stone":
        vein = torch.sin(3 * u + 5 * v + 1.05 * ripple + 0.45 * torch.cos(5 * u + 7 * v))
        value = 0.73 + 0.04 * ripple - 0.13 * torch.exp(-115 * vein.square()) + 0.024 * speckle
        return value[..., None] * x.new_tensor([1.0, 0.92, 0.815])
    if kind == "slate":
        joint = torch.minimum((x - x.round()).abs(), (z - z.round()).abs())
        value = 0.26 + 0.018 * ripple + 0.025 * speckle - 0.095 * (1 - joint / 0.009).clamp_min(0)
        return value[..., None] * x.new_tensor([0.78, 0.94, 1.0])
    row = torch.floor(4 * z)
    offset = 0.5 * (row % 3)
    seam = torch.minimum(
        (z - (z * 4).round() / 4).abs(), (x - offset - 1.5 * ((x - offset) / 1.5).round()).abs()
    )
    pattern = 48 * v + 2 * ripple + torch.sin(u * 4 + v * 12)
    value = (
        0.60
        + 0.035 * torch.cos(row * math.pi / 3)
        + 0.05 * torch.sin(pattern)
        + 0.025 * torch.sin(3 * pattern)
        + 0.014 * speckle
        - 0.25 * (1 - seam / 0.005).clamp_min(0)
    )
    return value[..., None] * x.new_tensor([1.0, 0.623, 0.354])


class Ground:
    """Bake one periodic six-unit tile per shot. Coordinates are in world units."""

    def __init__(self, kind, device):
        if kind not in FLOORS:
            raise ValueError(f"Unknown floor: {kind}")
        x = (torch.arange(2048, device=device) + 0.5) * 6 / 2048
        bands = []
        for z in x.split(128):
            pixels = surface(x[None, :], z[:, None], kind)
            bands.append(pixels.reshape(64, 2, 1024, 2, 3).mean((1, 3)))
        tile = torch.cat(bands).permute(2, 0, 1)[None]
        levels = []
        while tile.shape[-1] >= 8:
            levels.append(F.pad(tile, (1, 1, 1, 1), mode="circular"))
            tile = F.avg_pool2d(tile, 2)

        # Stack periodic levels vertically so each pixel only samples
        # the two levels bracketing its footprint.
        n = levels[0].shape[-1]
        self.atlas = torch.cat([F.pad(img, (0, n - img.shape[-1])) for img in levels], 2)
        self.lookup = self.atlas.new_tensor(
            [
                [img.shape[-1] - 2, sum(j.shape[-1] for j in levels[:i])]
                for i, img in enumerate(levels)
            ]
        )
        self.scale = self.atlas.new_tensor([2 / n, 2 / self.atlas.shape[-2]])

        self.offsets = (torch.arange(8, device=device)[:, None, None, None] + 0.5) / 8 - 0.5

    def __call__(self, world, tiled=False, valid=None):
        uv = world[..., [0, 2]] / 6
        # Lens previews interleave four cameras. Differentiate only like rays.
        step = 2 if tiled else 1
        if min(uv.shape[:2]) < 2 * step:
            raise ValueError("Floor requires two samples per axis per lens origin")
        dz, dx = torch.empty_like(uv), torch.empty_like(uv)
        for i in range(step):
            for j in range(step):
                idx = (slice(i, None, step), slice(j, None, step))
                if valid is None:
                    dz[idx], dx[idx] = torch.gradient(uv[idx], spacing=step, dim=(0, 1))
                else:
                    dz[idx], dx[idx] = (
                        differential(uv[idx], valid[idx], axis) / step for axis in (0, 1)
                    )
        if valid is not None:
            result = torch.zeros_like(world)
            index = valid.nonzero(as_tuple=True)
            for chunk in zip(*(v.split(65536) for v in index), strict=True):
                if chunk[0].numel():
                    result[chunk] = self.sample(*(v[chunk][:, None] for v in (uv, dx, dz)))[:, 0]
            return result
        batch = max(1, 65536 // uv.shape[1])
        return torch.cat(
            [self.sample(*part) for part in zip(*(a.split(batch) for a in (uv, dx, dz)))]
        )

    def sample(self, uv, dx, dz):
        # Integrate along the longer screen differential. Choose the mip
        # width across it, limiting anisotropy to eight samples per pixel.
        lx = dx.norm(dim=-1)
        lz = dz.norm(dim=-1)
        major = torch.where((lx > lz)[..., None], dx, dz)
        width = torch.maximum(torch.minimum(lx, lz), torch.maximum(lx, lz) / 8) * 0.8
        uv = (uv[None] + major[None] * self.offsets).remainder(1)
        lod = torch.log2((width * 1024).clamp_min(1)).clamp_max(len(self.lookup) - 1)
        lower = lod.long().clamp_max(len(self.lookup) - 2)

        def tap(idx):
            n, y = self.lookup[idx].unbind(-1)
            start = torch.stack([torch.ones_like(y), y + 1], -1)
            grid = (uv * n[..., None] + start) * self.scale - 1
            return (
                F.grid_sample(self.atlas, grid.flatten(0, 1)[None], align_corners=False)[0]
                .permute(1, 2, 0)
                .view(*uv.shape[:-1], 3)
                .mean(0)
            )

        return torch.lerp(tap(lower), tap(lower + 1), (lod - lower)[..., None])


def differential(uv, valid, axis):
    """Avoid differentiating across glass silhouettes and exit-face jumps."""
    points = uv.movedim(axis, 0)
    mask = valid.movedim(axis, 0)
    delta = points.diff(dim=0)
    ok = mask[1:] & mask[:-1]
    left = torch.zeros_like(points)
    right = torch.zeros_like(points)
    left[1:] = right[:-1] = torch.where(ok[..., None], delta, 0)
    a, b = left.norm(dim=-1, keepdim=True), right.norm(dim=-1, keepdim=True)
    # Prefer the local side when one step jumps more than 3x as far.
    centered = (left + right) * 0.5
    both = torch.zeros_like(mask)
    both[1:-1] = ok[:-1] & ok[1:]
    best = torch.where(both[..., None], torch.where(a < b, left, right), left + right)
    return torch.where(torch.maximum(a, b) > 3 * torch.minimum(a, b), best, centered).movedim(
        0, axis
    )
