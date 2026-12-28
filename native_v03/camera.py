"""Perspective renderer for static or animated instances of the fitted convex field."""

from dataclasses import dataclass
import math
import torch
from torch.nn.functional import normalize
from geometry import SHAPES, rotation
from learn import PiecewiseField
from materials import shader


@dataclass(frozen=True)
class Camera:
    eye: tuple = (0.0, 1.5, 6.0)
    target: tuple = (0.0, 0.65, 0.0)
    fov: float = 42.0

    def rays(self, size, device):
        if not 0 < self.fov < 170 or size < 1:
            raise ValueError("Invalid camera field of view or size")
        if (self.eye[0], self.eye[2]) == (self.target[0], self.target[2]):
            raise ValueError("Vertical view needs a different up vector")
        eye = torch.tensor(self.eye, device=device, dtype=torch.float32)
        forward = normalize(eye.new_tensor(self.target) - eye, dim=0)
        right = normalize(torch.linalg.cross(forward, eye.new_tensor([0.0, 1.0, 0.0])), dim=0)
        up = torch.linalg.cross(right, forward)
        u = ((torch.arange(size, device=device) + 0.5) / size * 2 - 1) * math.tan(
            math.radians(self.fov / 2)
        )
        y, x = torch.meshgrid(-u, u, indexing="ij")
        return eye, normalize(forward + x[..., None] * right + y[..., None] * up, dim=-1)


@dataclass(frozen=True)
class Object:
    identity: int
    shape: str
    center: tuple
    radius: float
    color: tuple
    material: str = "plastic"
    yaw: float = 0.0
    pitch: float = 0.0

    def __post_init__(self):
        if self.identity <= 0 or self.shape not in SHAPES or self.radius <= 0:
            raise ValueError("Invalid instance, shape or scale")


def intersect(model, entity, eye, direction):
    """Find the first convex crossing by minimization and bisection in local units."""
    turn = rotation(entity.yaw, entity.pitch, eye.device)
    origin = (eye - eye.new_tensor(entity.center)) @ turn / entity.radius
    ray = direction @ turn
    axis = SHAPES.index(entity.shape)

    def value(t):
        return model(origin + t[..., None] * ray)[..., axis]

    closest = -(ray * origin).sum(-1)
    # All fitted surfaces fit within a radius of 1.8 in local space.
    near = (closest - 1.8).clamp_min(0.0)
    lo, hi = near, (closest + 1.8).clamp_min(0.0)
    for _ in range(18):
        left, right = (2 * lo + hi) / 3, (lo + 2 * hi) / 3
        lower = value(left) < value(right)
        lo, hi = torch.where(lower, lo, left), torch.where(lower, right, hi)
    # Convex field: bisect the front crossing up to the minimum.
    t = (lo + hi) / 2
    mask = (value(t) <= 0) & (closest + 1.8 > 0)
    lo, hi = near, t
    for _ in range(15):
        mid = (lo + hi) / 2
        inside = value(mid) <= 0
        lo, hi = torch.where(inside, lo, mid), torch.where(inside, mid, hi)
    p = origin + hi[..., None] * ray
    offsets = torch.eye(3, device=p.device) * 0.001
    gradient = torch.stack([model(p + o)[..., axis] - model(p - o)[..., axis] for o in offsets], -1)
    normal = normalize(gradient, dim=-1) @ turn.T
    return mask, hi * entity.radius, p, normal


def studio_floor(eye, direction, objects):
    # Intersect world-space floor; sky rays have an infinite range.
    depth = -eye[1] / direction[..., 1].clamp_max(-1e-5)
    p = eye + direction * depth[..., None]
    x, z = p[..., 0], p[..., 2]
    grid = torch.minimum((x - x.round()).abs(), (z - z.round()).abs())
    sky = p.new_tensor([0.06, 0.10, 0.18]) + 0.07 * (direction[..., 1:2] + 0.25)
    floor = p.new_tensor([0.20, 0.24, 0.31]) + 0.07 * (1 - grid[..., None] / 0.022).clamp_min(0)
    for obj in objects:
        px, py, pz = obj.center
        spread = max(0.05, py - obj.radius)
        r2 = ((x - px - 0.22 * spread) ** 2 + (z - pz + 0.12 * spread) ** 2) / (
            obj.radius + 0.18 * spread
        ) ** 2
        floor = floor * (1 - 0.62 * torch.exp(-0.84 * r2[..., None]) / (1 + spread))
    floor = torch.lerp(floor, sky, (depth[..., None] / 22).clamp(0, 1))
    return floor, depth.masked_fill(direction[..., 1] >= 0, torch.inf)


@torch.inference_mode()
def render(model, camera, objects, size=256, light=(-0.58, 0.79, 0.64)):
    if not isinstance(model, PiecewiseField):
        raise ValueError("Use the fitted piecewise checkpoint")
    if len({obj.identity for obj in objects}) != len(objects):
        raise ValueError("Duplicate object id")
    eye, d = camera.rays(size, next(model.parameters()).device)
    if camera.eye[1] <= 0:
        raise ValueError("Camera must be above the floor")
    key = normalize(eye.new_tensor(light), dim=0)
    rgb, depth = studio_floor(eye, d, objects)
    ids = torch.zeros_like(depth, dtype=torch.long)
    for obj in objects:
        mask, t, p, n = intersect(model, obj, eye, d)
        visible = mask & (t < depth)
        color = eye.new_tensor(obj.color)
        lit = shader(obj.material, eye + d * t[..., None], p, n, -d, key, color)
        if obj.material in ("plastic", "rubber"):
            lit = lit + 0.18 * color
        elif obj.material == "wood":
            # Preserve grain intensity while applying the requested stain.
            lit = lit[..., :1] * (0.1 + 0.9 * color)
        rgb = torch.where(visible[..., None], lit, rgb)
        ids = torch.where(visible, obj.identity, ids)
        depth = torch.where(visible, t, depth)
    return rgb.clamp(0, 1), ids, depth
