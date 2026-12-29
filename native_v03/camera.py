"""Perspective renderer for static or animated instances of the fitted convex field."""

from dataclasses import dataclass
import math
import torch
from torch.nn.functional import normalize
from geometry import SHAPES, rotation
from learn import PiecewiseField
from ambient import obstruction, validate_cast
from materials import shader, studio
from surface import fitted_hit, soft_visibility, disk_directions, key_visibility, floor_visibility


@dataclass(frozen=True)
class Camera:
    eye: tuple = (0.0, 1.5, 6.0)
    target: tuple = (0.0, 0.65, 0.0)
    fov: float = 42.0

    def rays(self, size, device):
        # Tuple dimensions follow video order (width, height). Keep vertical FOV.
        width, height = size if isinstance(size, tuple) else (size, size)
        if not 0 < self.fov < 170 or min(width, height) < 1:
            raise ValueError("Invalid camera field of view or size")
        if (self.eye[0], self.eye[2]) == (self.target[0], self.target[2]):
            raise ValueError("Vertical view needs a different up vector")
        eye = torch.tensor(self.eye, device=device, dtype=torch.float32)
        forward = normalize(eye.new_tensor(self.target) - eye, dim=0)
        right = normalize(torch.linalg.cross(forward, eye.new_tensor([0.0, 1.0, 0.0])), dim=0)
        up = torch.linalg.cross(right, forward)
        scale = math.tan(math.radians(self.fov / 2))
        v = ((torch.arange(height, device=device) + 0.5) / height * 2 - 1) * scale
        u = (
            v
            if width == height
            else (
                (torch.arange(width, device=device) + 0.5 - (width - height) / 2) / height * 2 - 1
            )
            * scale
        )
        y, x = torch.meshgrid(-v, u, indexing="ij")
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
    roll: float | None = None
    roughness: float | None = None
    orientation: tuple | None = None

    def __post_init__(self):
        if self.orientation is not None:
            q = self.orientation
            if (
                self.shape != "sphere"
                or self.roll is not None
                or self.yaw
                or self.pitch
                or len(q) != 3
                or any(len(row) != 3 for row in q)
                or not all(math.isfinite(x) for row in q for x in row)
            ):
                raise ValueError("Use a single finite 3x3 orientation for a sphere")
            a, b, c = q
            cross = (
                a[1] * b[2] - a[2] * b[1],
                a[2] * b[0] - a[0] * b[2],
                a[0] * b[1] - a[1] * b[0],
            )
            if (
                any(abs(math.hypot(*row) - 1) > 1e-6 for row in q)
                or math.dist(c, cross) > 1e-6
                or abs(sum(x * y for x, y in zip(a, b))) > 1e-6
            ):
                raise ValueError("Expected a right-handed rotation")
        if self.roughness is not None and (
            self.material != "metal" or not 0.035 <= self.roughness <= 0.45
        ):
            raise ValueError("Roughness requires a metal surface and a spread from 0.035 to 0.45")
        if self.roll is not None and (self.shape != "sphere" or not math.isfinite(self.roll)):
            raise ValueError("Only spheres support a finite rolling angle")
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


def studio_floor(
    eye,
    direction,
    objects,
    model=None,
    key=None,
    static=None,
    joint=False,
    ambient=None,
    ground=None,
    tiled=False,
    valid=None,
):
    # Intersect world-space floor; sky rays have an infinite range.
    depth = -eye[..., 1].clamp_min(0.0001) / direction[..., 1].clamp_max(-1e-5)
    p = eye + direction * depth[..., None]
    x, z = p[..., 0], p[..., 2]
    sky = p.new_tensor([0.06, 0.10, 0.18]) + 0.07 * (direction[..., 1:2] + 0.25)
    if ground is None:
        grid = torch.minimum((x - x.round()).abs(), (z - z.round()).abs())
        floor = p.new_tensor([0.20, 0.24, 0.31]) + 0.07 * (1 - grid[..., None] / 0.022).clamp_min(0)
    elif static and "floor" in static and "rgb" in static["floor"]:
        floor = static["floor"]["rgb"]
    else:
        if valid is not None:
            valid = valid & (depth < 22) & (direction[..., 1] < 0)
        floor = ground(eye + direction * depth.clamp_max(22)[..., None], tiled=tiled, valid=valid)
        if static and "floor" in static:
            static["floor"]["rgb"] = floor
    if ambient is not None:
        # The existing floor has 68% direct key and 32% ambient fill.
        # Estimate the blocked portion of the fill separately.
        loss = 0.0
        for obj in objects:
            cache = static.get(obj.identity) if static else None
            if cache is not None and "ambient" in cache:
                value = cache["ambient"]
            else:
                value = obstruction(ambient, obj, p, model)
                if cache is not None:
                    cache["ambient"] = value
            loss = loss + value
        light = floor_visibility(model, objects, p, key, static)
        floor = floor * (light - 0.32 * loss.clamp_max(1)).clamp_min(0)
        objects = ()
    elif joint and model is not None:
        floor = floor * floor_visibility(model, objects, p, key, static)
        objects = ()
    for obj in objects:
        px, py, pz = obj.center
        if model is not None:
            if not static or obj.identity not in static:
                floor = floor * soft_visibility(model, obj, p, key)
            else:
                layer = static[obj.identity]
                if "shadow" not in layer:
                    layer["shadow"] = soft_visibility(model, obj, p, key)
                floor = floor * layer["shadow"]
            continue
        spread = max(0.05, py - obj.radius)
        r2 = ((x - px - 0.22 * spread) ** 2 + (z - pz + 0.12 * spread) ** 2) / (
            obj.radius + 0.18 * spread
        ) ** 2
        floor = floor * (1 - 0.62 * torch.exp(-0.84 * r2[..., None]) / (1 + spread))
    floor = torch.lerp(floor, sky, (depth[..., None] / 22).clamp(0, 1))
    return floor, depth.masked_fill(direction[..., 1] >= 0, torch.inf)


def shade_surface(obj, world, p, n, d, key, response, hit=None, *, reflected=None):
    if isinstance(response, dict):
        # Resolve the hit object's finish, also for shadows and secondary rays.
        response = response[obj.identity]
    if hit is not None and (
        (obj.material == "wood" and getattr(response, "texture", None) is not None)
        or (obj.material == "metal" and getattr(response, "reflection", None) is not None)
    ):
        # Evaluate detailed materials only at hits. Secondary rays can miss entirely.
        result = torch.zeros_like(world)
        result[hit] = shade_surface(obj, world[hit], p[hit], n[hit], d[hit], key, response)
        return result
    if obj.orientation is not None and obj.material == "wood":
        # Transform only the texture into body coordinates. Geometry stays
        # exactly invariant under a sphere's rotation.
        p = p @ p.new_tensor(obj.orientation)
    elif obj.roll is not None and obj.material == "wood":
        # A sphere is rotationally symmetric. Rotate only its material coordinates.
        c, s = math.cos(obj.roll), math.sin(obj.roll)
        p = p @ p.new_tensor([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    color = world.new_tensor(obj.color)
    shade = shader if response is None else response.shade
    if reflected is not None:
        # The one-bounce path supplies the incident radiance on these metal hits.
        return shade("metal", world, p, n, -d, key, color, lambda direction: reflected)
    lit = shade(obj.material, world, p, n, -d, key, color)
    if obj.material in ("plastic", "rubber"):
        lit = lit + 0.18 * color
    elif obj.material == "wood":
        lit = lit[..., :1] * (0.1 + 0.9 * color)
    return lit


def refract(ray, n, eta):
    """Snell's law. The incident ray points into the surface and n faces it."""
    cosine = -(ray * n).sum(-1, keepdim=True).clamp(-1, 0)
    k = 1 - eta**2 * (1 - cosine.square())
    direction = eta * ray + (eta * cosine - k.clamp_min(0).sqrt()) * n
    return normalize(direction, dim=-1), k >= 0


def shadow_surface(
    model, obj, objects, lit, visible, world, p, n, d, key, response, *, reflected=None
):
    """Remove blocked key light without suppressing fill or reflections."""
    casters = [other for other in objects if other.identity != obj.identity]
    if not casters:
        return lit
    indices = (visible & ((n * key).sum(-1) > 0)).nonzero(as_tuple=True)
    if not indices[0].numel():
        return lit
    points = world[indices]
    normals = n[indices]
    directions = disk_directions(key, 61)
    visibility = torch.cat(
        [key_visibility(model, casters, chunk, directions) for chunk in points.split(32768)]
    )
    # A light pointing into the surface contributes neither diffuse nor specular.
    indirect = shade_surface(
        obj,
        points,
        p[indices],
        normals,
        d[indices],
        -normals,
        response,
        reflected=reflected[indices] if reflected is not None else None,
    )
    result = lit.clone()
    direct = (lit[indices] - indirect).clamp_min(0)
    result[indices] = lit[indices] - direct * (1 - visibility)
    return result


def validate_reflections(objects, fast=True, response=None):
    if (
        not fast
        or len(objects) < 2
        or any(o.material == "glass" for o in objects)
        or not any(o.material == "metal" for o in objects)
        or any(o.roughness is not None for o in objects)
        or any(
            getattr(
                response.get(o.identity) if isinstance(response, dict) else response,
                "reflection",
                None,
            )
            is not None
            for o in objects
            if o.material == "metal"
        )
    ):
        raise ValueError(
            "Object reflections require fast or studio, sharp metal and another opaque object, without glass or rough finishes"
        )


def reflected_objects(model, mirror, objects, origin, ray, key, response, shadows):
    """Trace one secondary segment. Misses retain the original studio lighting."""
    distance = torch.full_like(origin[..., 0], torch.inf)
    light = torch.zeros_like(origin)
    for obj in objects:
        if obj.identity == mirror.identity:
            continue
        hit, t, p, n = fitted_hit(model, obj, origin, ray)
        closer = hit & (t > 0) & (t < distance)
        if not closer.any():
            continue
        d = ray[closer]
        world = origin[closer] + d * t[closer, None]
        local, normal = p[closer], n[closer]
        color = shade_surface(obj, world, local, normal, d, key, response)
        if shadows:
            color = shadow_surface(
                model,
                obj,
                objects,
                color,
                torch.ones_like(t[closer], dtype=torch.bool),
                world,
                local,
                normal,
                d,
                key,
                response,
            )
        light[closer] = color
        distance[closer] = t[closer]
    return distance.isfinite(), light


def mirror_layer(model, objects, eye, d, key, response, shadows, ids, rgb):
    # This runs after primary visibility and static shading reuse. A stationary
    # reflector can show a different moving object on every frame.
    for mirror in objects:
        if mirror.material != "metal":
            continue
        visible = ids == mirror.identity
        rays = d[visible]
        if not len(rays):
            continue
        origin = eye if eye.ndim == 1 else eye[visible]
        _, t, p, n = fitted_hit(model, mirror, origin, rays)
        world = origin + rays * t[:, None]
        bounce = rays - 2 * (n * rays).sum(-1, keepdim=True) * n
        hit, light = reflected_objects(
            model, mirror, objects, world, bounce, key, response, shadows
        )
        if not hit.any():
            continue
        args = (world[hit], p[hit], n[hit], rays[hit], key, response)
        color = shade_surface(mirror, *args, reflected=light[hit])
        if shadows:
            color = shadow_surface(
                model,
                mirror,
                objects,
                color,
                torch.ones_like(t[hit], dtype=torch.bool),
                *args,
                reflected=light[hit],
            )
        pixels = rgb[visible]
        pixels[hit] = color
        rgb[visible] = pixels


def glass_layer(
    model, obj, objects, entry, n, d, key, response, object_shadows, ground, mask, tiled
):
    inside, _ = refract(d, n, 1 / 1.5)
    # The back face is the first hit when tracing back from beyond this convex body.
    beyond = entry + 4 * obj.radius * inside
    found, back_t, _, back_n = fitted_hit(model, obj, beyond, -inside)
    exit_point = beyond - inside * back_t[..., None]
    exit_ray, transmits = refract(inside, -back_n, 1.5)
    others = [o for o in objects if o.identity != obj.identity]
    through, depth = studio_floor(
        exit_point,
        exit_ray,
        others,
        model,
        key,
        joint=object_shadows,
        ground=ground,
        tiled=tiled,
        valid=mask & found & transmits[..., 0] if ground is not None else None,
    )
    for other in others:
        hit, t, p, normal = fitted_hit(model, other, exit_point, exit_ray)
        closer = hit & (t < depth)
        world = exit_point + exit_ray * t[..., None]
        color = shade_surface(other, world, p, normal, exit_ray, key, response, closer)
        if object_shadows:
            color = shadow_surface(
                model, other, objects, color, closer, world, p, normal, exit_ray, key, response
            )
        through = torch.where(closer[..., None], color, through)
        depth = torch.where(closer, t, depth)
    path = (exit_point - entry).norm(dim=-1, keepdim=True)
    tint = torch.exp(-0.48 * path * (1 - d.new_tensor(obj.color)))
    facing = -(n * d).sum(-1, keepdim=True).clamp(-1, 0)
    finish = response[obj.identity] if isinstance(response, dict) else response
    environment = getattr(finish, "environment", studio)
    reflected = environment(d + 2 * facing * n)
    fresnel = 0.04 + 0.96 * (1 - facing).pow(5)
    # Total internal reflection uses the studio approximation, not recursive bounces.
    fresnel = torch.where(found[..., None] & transmits, fresnel, 1.0)
    shine = (n * normalize(key - d, dim=-1)).sum(-1, keepdim=True).clamp(0, 1).pow(140)
    return torch.lerp(through * tint, reflected, fresnel) + 0.85 * shine


def render_sequence(
    model,
    frames,
    size,
    light,
    *,
    response=None,
    fast=False,
    shadows=False,
    object_shadows=False,
    object_reflections=False,
    ambient=None,
    ground=None,
):
    """Reuse only fixed opaque surfaces for the lifetime of one fixed-camera shot."""
    frames = list(frames)
    static = {}
    if fast and frames and all(cam == frames[0][0] for cam, _ in frames):
        if ground is not None:
            static["floor"] = {}
        for obj in frames[0][1]:
            if obj.material != "glass" and all(obj in cast for _, cast in frames):
                static[obj.identity] = {}
    for cam, objects in frames:
        yield _render(
            model,
            cam,
            objects,
            size,
            light,
            response=response,
            fast=fast,
            shadows=shadows,
            object_shadows=object_shadows,
            object_reflections=object_reflections,
            ambient=ambient,
            ground=ground,
            static=static,
        )


def render(
    model,
    camera,
    objects,
    size=256,
    light=(-0.58, 0.79, 0.64),
    *,
    response=None,
    fast=False,
    shadows=False,
    object_shadows=False,
    object_reflections=False,
    ambient=None,
    ground=None,
):
    return _render(
        model,
        camera,
        objects,
        size,
        light,
        response=response,
        fast=fast,
        shadows=shadows,
        object_shadows=object_shadows,
        object_reflections=object_reflections,
        ambient=ambient,
        ground=ground,
    )


@torch.inference_mode()
def _render(
    model,
    camera,
    objects,
    size=256,
    light=(-0.58, 0.79, 0.64),
    *,
    response=None,
    fast=False,
    shadows=False,
    object_shadows=False,
    object_reflections=False,
    ambient=None,
    ground=None,
    static=None,
):
    if not isinstance(model, PiecewiseField):
        raise ValueError("Use the fitted piecewise checkpoint")
    if ambient is not None:
        if not (fast and shadows and objects):
            raise ValueError("Ambient floor occlusion requires studio quality and an object")
        validate_cast(objects)
    if object_shadows and not (fast and shadows):
        raise ValueError("Object shadows require the studio solver and floor shadows")
    if len({obj.identity for obj in objects}) != len(objects):
        raise ValueError("Duplicate object id")
    glass_count = sum(obj.material == "glass" for obj in objects)
    if object_reflections:
        validate_reflections(objects, fast, response)
    if glass_count and ground is not None and not fast:
        raise ValueError("Glass over textured floors requires the fitted solver")
    if glass_count > 1 or (glass_count and len(objects) > 1 and not fast):
        raise ValueError("A glass pair requires the fitted solver and one opaque object")
    eye, d = camera.rays(size, next(model.parameters()).device)
    if camera.eye[1] <= 0:
        raise ValueError("Camera must be above the floor")
    key = normalize(eye.new_tensor(light), dim=0)
    if shadows and light[1] <= 0:
        raise ValueError("The key must be above the ground for shadows")
    rgb, depth = studio_floor(
        eye,
        d,
        objects,
        model if shadows else None,
        key,
        static,
        joint=object_shadows,
        ambient=ambient,
        ground=ground,
        tiled=eye.ndim == 3,
    )
    ids = torch.zeros_like(depth, dtype=torch.long)
    for obj in objects:
        cached = static.get(obj.identity) if static else None
        if cached is not None and "surface" in cached:
            mask, t, lit = cached["surface"]
            if object_shadows:
                world, p, n = cached["geometry"]
        else:
            mask, t, p, n = (fitted_hit if fast else intersect)(model, obj, eye, d)
            world = eye + d * t[..., None]
            if fast and obj.material == "glass":
                lit = glass_layer(
                    model,
                    obj,
                    objects,
                    world,
                    n,
                    d,
                    key,
                    response,
                    object_shadows,
                    ground,
                    mask,
                    eye.ndim == 3,
                )
            else:
                lit = shade_surface(obj, world, p, n, d, key, response, mask)
            if cached is not None:
                cached["surface"] = (mask, t, lit)
                if object_shadows:
                    cached["geometry"] = (world, p, n)
        visible = mask & (t < depth)
        if object_shadows and obj.material != "glass":
            lit = shadow_surface(model, obj, objects, lit, visible, world, p, n, d, key, response)
        rgb = torch.where(visible[..., None], lit, rgb)
        ids = torch.where(visible, obj.identity, ids)
        depth = torch.where(visible, t, depth)
    if object_reflections:
        mirror_layer(model, objects, eye, d, key, response, object_shadows, ids, rgb)
    return rgb.clamp(0, 1), ids, depth
