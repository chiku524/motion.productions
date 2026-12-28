"""Deterministic two-dimensional sphere dynamics for a fixed-depth studio."""

from dataclasses import dataclass, replace
import math


@dataclass
class Ball:
    x: float
    y: float
    vx: float
    vy: float
    radius: float = 0.25
    mass: float = 1.0

    def __post_init__(self):
        if not all(map(math.isfinite, vars(self).values())) or min(self.radius, self.mass) <= 0:
            raise ValueError("Use finite parameters and positive radius and mass.")


def contact(a, b, restitution):
    """Resolve overlap along the contact normal with an inelastic normal impulse."""
    dx, dy = b.x - a.x, b.y - a.y
    dist = math.hypot(dx, dy)
    overlap = a.radius + b.radius - dist
    if overlap < 0:
        return
    nx, ny = (dx / dist, dy / dist) if dist else (1.0, 0.0)
    approach = (b.vx - a.vx) * nx + (b.vy - a.vy) * ny
    inv = 1 / a.mass + 1 / b.mass
    impulse = -(1 + restitution) * min(0.0, approach) / inv
    for body, sign in [(a, -1), (b, 1)]:
        weight = sign / body.mass
        body.x += nx * overlap * weight / inv
        body.y += ny * overlap * weight / inv
        body.vx += nx * impulse * weight
        body.vy += ny * impulse * weight


def floor_step(b, dt, g, e, mu):
    # Solve y(t)=radius before applying the rebound. Low speed contacts settle.
    h = max(0.0, b.y - b.radius)
    if h + b.vy * dt - 0.5 * g * dt * dt > 0:
        b.x += b.vx * dt
        b.y = b.radius + h + b.vy * dt - 0.5 * g * dt * dt
        b.vy -= g * dt
        return
    impact = math.sqrt(b.vy * b.vy + 2 * g * h)
    t = min(dt, max(0.0, (b.vy + impact) / g))
    b.x += b.vx * t
    remaining = dt - t
    b.y = b.radius
    b.vy = e * impact
    if b.vy <= g * dt:
        b.vy = 0.0
    braking = mu * (impact + b.vy)
    b.vx = math.copysign(max(0.0, abs(b.vx) - braking), b.vx)
    if b.vy == 0:
        elapsed = min(remaining, abs(b.vx) / (mu * g)) if mu else remaining
        b.x += b.vx * elapsed - math.copysign(0.5 * mu * g * elapsed**2, b.vx)
        b.vx = math.copysign(max(0.0, abs(b.vx) - mu * g * elapsed), b.vx)
    else:
        b.x += b.vx * remaining
        b.y += b.vy * remaining - 0.5 * g * remaining**2
        b.vy -= g * remaining


def simulate(initial, frames=32, fps=16, gravity=9.81, restitution=0.72, friction=0.05):
    if not (
        1 <= len(initial) <= 2
        and 0 <= restitution <= 1
        and 0 <= friction <= 1
        and 0 < gravity <= 100
        and fps > 0
        and frames >= 1
    ):
        raise ValueError("Expected one or two balls and valid motion parameters.")
    bodies = [replace(b) for b in initial]
    if any(b.y < b.radius for b in bodies):
        raise ValueError("Initial bodies must be above the floor")
    if len(bodies) == 2:
        a, b = bodies
        if math.hypot(a.x - b.x, a.y - b.y) < a.radius + b.radius - 1e-8:
            raise ValueError("Bodies overlap at start")
    # Bound travel per substep using total available mechanical energy.
    energy = sum(b.mass * (b.vx**2 + b.vy**2 + 2 * gravity * b.y) for b in bodies)
    speed = math.sqrt(energy / min(b.mass for b in bodies))
    sub = max(1, math.ceil(max(240, 8 * speed / min(b.radius for b in bodies)) / fps))
    if sub > 4096:
        raise ValueError("Requested speed or scale exceeds the solver range")
    dt = 1 / (fps * sub)
    result = [[replace(b) for b in bodies]]
    for _ in range(frames - 1):
        for _ in range(sub):
            for b in bodies:
                floor_step(b, dt, gravity, restitution, friction)
            if len(bodies) == 2:
                contact(*bodies, restitution)
                for b in bodies:
                    b.y = max(b.radius, b.y)
        result.append([replace(b) for b in bodies])
    return result
