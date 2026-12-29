"""Synthetic radiance for reflective surfaces. The stage and key stay fixed."""

import torch
from materials import shader, studio


def softbox(ray):
    x, y, z = ray.split(1, -1)
    strip = torch.exp(-64 * (x + 0.21 * z).square()) * torch.sigmoid(12 * (y + 0.3))
    return 0.11 + strip * ray.new_tensor([3.8, 2.4, 1.2])


def sunset(ray):
    x, y, z = ray.split(1, -1)
    sky = torch.sigmoid(6 * y) * ray.new_tensor([0.23, 0.36, 0.85])
    return sky + torch.exp(-16 * (y - 0.08).square()) * (1 + x) * ray.new_tensor([1.3, 0.46, 0.21])


def overcast(ray):
    return (1.72 + 0.62 * ray[..., 1:2]) * ray.new_tensor([0.93, 1.0, 1.12])


def cloudy_sky(ray):
    # The raw overcast probe is an HDR stress test. For display, expose the
    # sky below white and fade into a darker lower hemisphere at the horizon.
    return overcast(ray) * (0.09 + 0.27 * torch.sigmoid(14 * ray[..., 1:2]))


def strip_light(ray):
    fill = 0.08 + 0.22 * torch.sigmoid(10 * ray[..., 1:2])
    return fill + softbox(ray) * 0.65


def fill_sunset(warm, cloudy):
    # Linear radiance mixing commutes with averaging over a rough reflection.
    return 0.55 * warm + 0.20 * cloudy + 0.12


def sunset_fill(ray):
    return fill_sunset(sunset(ray), cloudy_sky(ray))


MAPS = {
    "studio": studio,
    "softbox": strip_light,
    "sunset": sunset,
    "overcast": cloudy_sky,
    "sunset-fill": sunset_fill,
}


def validate_environment(objects, name):
    if name not in MAPS:
        raise ValueError("Unknown reflection environment")
    if name != "studio":
        if not any(o.material in ("plastic", "metal", "glass") for o in objects):
            raise ValueError("Reflection environments require plastic, metal or glass")


class EnvironmentResponse:
    def __init__(self, response, name):
        self.environment = MAPS[name]
        self.texture = getattr(response, "texture", None)
        self.base = shader if response is None else response.shade

    def shade(self, material, position, local, normal, eye, light, base, environment=None):
        # Incident light from a nearby object overrides a distant environment.
        source = self.environment if environment is None else environment
        return self.base(material, position, local, normal, eye, light, base, source)
