"""Closed-form ray hits specialised to the fitted piecewise constraints."""

import torch
import math
from torch.nn.functional import normalize
from geometry import rotation


def valid_fit(model):
    """Supported fits have positive slopes and negative offsets."""
    if not ((model.scale > 0).all() and (model.bias < 0).all()):
        raise ValueError("Use a converged, convex piecewise checkpoint")


def disk_directions(key, samples=13):
    """Use the original floor pattern or a uniform-area sunflower disk."""
    helper = key.new_tensor([0.0, 0.0, 1.0])
    tangent = normalize(torch.linalg.cross(key, helper), dim=0)
    up = torch.linalg.cross(key, tangent)
    # Fixed pattern prevents independent frame noise.
    offsets = []
    if samples == 13:
        offsets.append((0.0, 0.0))
        for count, radius, phase in [(4, 0.045, 0.0), (8, 0.095, 0.5)]:
            for i in range(count):
                a = 2 * math.pi * (i + phase) / count
                offsets.append((radius * math.cos(a), radius * math.sin(a)))
    else:
        for i in range(samples):
            a = i * math.pi * (3 - math.sqrt(5))
            radius = 0.11 * math.sqrt((i + 0.5) / samples)
            offsets.append((radius * math.cos(a), radius * math.sin(a)))
    disk = key.new_tensor(offsets)
    return normalize(key + disk[:, :1] * tangent + disk[:, 1:] * up, dim=-1)


def blocked_rays(model, obj, points, directions):
    turn = rotation(obj.yaw, obj.pitch, points.device)
    origins = (points - points.new_tensor(obj.center)) @ turn / obj.radius
    hits = first_hit(model, obj.shape, origins.unsqueeze(-2), directions @ turn)
    return torch.isfinite(hits)


def soft_visibility(model, obj, points, key):
    """Floor response, including ambient fill and approximate glass attenuation."""
    blocked = blocked_rays(model, obj, points, disk_directions(key)).float().mean(-1, keepdim=True)
    return 1 - (0.24 if obj.material == "glass" else 0.68) * blocked


def key_visibility(model, casters, points, directions):
    """Fraction of direct light reaching a visible surface, jointly over all casters."""
    transmission = points.new_ones((*points.shape[:-1], len(directions)))
    for obj in casters:
        hit = blocked_rays(model, obj, points, directions)
        transmission *= 1.0 - hit.float() * (0.24 if obj.material == "glass" else 1.0)
    return transmission.mean(-1, keepdim=True)


def floor_visibility(model, objects, points, key, static=None):
    """Share floor light samples. A ray occluded twice loses the direct term only once."""
    directions = disk_directions(key)
    opaque = glass = None
    for obj in objects:
        cache = static.get(obj.identity) if static else None
        if cache is not None and "floor_hits" in cache:
            hits = cache["floor_hits"]
        else:
            hits = blocked_rays(model, obj, points, directions)
            if cache is not None:
                cache["floor_hits"] = hits
        if obj.material == "glass":
            glass = hits
        else:
            opaque = hits if opaque is None else opaque | hits
    result = 1.0
    if opaque is not None:
        result = result - 0.68 * opaque.float().mean(-1, keepdim=True)
    if glass is not None:
        transmitted = glass if opaque is None else glass & ~opaque
        result = result - 0.24 * transmitted.float().mean(-1, keepdim=True)
    return result


def roots(a, b, c):
    """Return both roots of a*t^2 + 2*b*t + c, including the linear limit."""
    disc = b.square() - a * c
    q = -b - torch.copysign(disc.clamp_min(0).sqrt(), b)
    x = torch.where(a.abs() > 1e-8, q / a, torch.inf)
    y = torch.where(q.abs() > 1e-10, c / q, torch.zeros_like(c))
    return torch.where(disc >= 0, x, torch.inf), torch.where(disc >= 0, y, torch.inf)


def first_hit(model, shape, o, d):
    """Local range for unit ray directions, +inf on miss. Origins must be exterior."""
    s, b = model.scale, model.bias
    extent = -b / s[:8]
    if shape == "sphere":
        dot = (o * d).sum(-1)
        delta = dot.square() - o.square().sum(-1) + extent[0].square()
        t = -dot - delta.clamp_min(0).sqrt()
        return torch.where((delta >= 0) & (t > 0), t, torch.inf)
    if shape == "cube":
        r = extent[1:4]
        parallel = d.abs() < 1e-8
        safe = d.masked_fill(parallel, 1.0)
        first, last = (-r - o) / safe, (r - o) / safe
        entry = torch.minimum(first, last).masked_fill(parallel, -torch.inf).amax(-1)
        exit = torch.maximum(first, last).masked_fill(parallel, torch.inf).amin(-1)
        outside = (parallel & (o.abs() > r)).any(-1)
        return torch.where((entry <= exit) & (entry > 0) & ~outside, entry, torch.inf)
    x, y, z = o.unbind(-1)
    u, v, w = d.unbind(-1)
    if shape == "cone":
        slope = s[8] / s[6]
        radius = extent[6] - slope * y
        rate = -slope * v
        low, high = -extent[7], -b[6] / s[8]
    elif shape == "cylinder":
        radius = extent[4]
        rate = torch.zeros_like(v)
        low, high = -extent[5], extent[5]
    else:
        raise ValueError(shape)
    a = u * u + w * w - rate * rate
    h = x * u + z * w - radius * rate
    c = x * x + z * z - radius * radius
    hits = []
    for t in roots(a, h, c):
        height = y + t * v
        hits.append(torch.where((t > 0) & (height >= low) & (height <= high), t, torch.inf))
    for level in [low] if shape == "cone" else [low, high]:
        t = (level - y) / v
        radial = (x + t * u).square() + (z + t * w).square()
        inside = radial <= (radius + rate * t).square()
        hits.append(torch.where((v.abs() > 1e-8) & (t > 0) & inside, t, torch.inf))
    return torch.stack(hits).amin(0)


def fitted_hit(model, obj, eye, d):
    turn = rotation(obj.yaw, obj.pitch, eye.device)
    origin = (eye - eye.new_tensor(obj.center)) @ turn / obj.radius
    ray = d @ turn
    t = first_hit(model, obj.shape, origin, ray)
    hit = torch.isfinite(t)
    t = t.masked_fill(~hit, 0.0)
    p = origin + ray * t[..., None]
    s, b = model.scale, model.bias
    if obj.shape == "sphere":
        n = normalize(p, dim=-1)
    elif obj.shape == "cube":
        axis = (s[1:4] * p.abs() + b[1:4]).argmax(-1, keepdim=True)
        n = torch.zeros_like(p).scatter_(-1, axis, 1.0) * p.sign()
    else:
        x, y, z = p.unbind(-1)
        r = (x * x + z * z).sqrt().clamp_min(1e-8)
        zero = torch.zeros_like(y)
        if obj.shape == "cone":
            side = r * s[6] + y * s[8] + b[6]
            cap = -y * s[7] + b[7]
            ny = torch.where(side > cap, s[8] / s[6], -1.0)
        else:
            side = r * s[4] + b[4]
            cap = y.abs() * s[5] + b[5]
            ny = torch.where(side > cap, zero, y.sign())
        f = (side > cap).float() / r
        n = normalize(torch.stack([f * x, ny, f * z], -1), dim=-1)
    return hit, t * obj.radius, p, n @ turn.T
