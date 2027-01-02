"""A static daylight sky over an evolving deep-water surface."""
import numpy as np


def ocean_view(width, height, seed, seconds):
    """Project an analytic slope field with gravity-wave dispersion."""
    rng = np.random.default_rng([int(seed) % 2**32, 0x5EA])
    horizon = int(height * rng.uniform(.34, .41))
    sun = rng.uniform(-.29, .29)
    x = (np.arange(width, dtype=np.float32)[None, :] - width/2) / width
    image = np.empty((height, width, 3), np.float32)
    sky = image[:horizon]
    altitude = np.arange(horizon, 0, -1, dtype=np.float32)[:, None] / height
    distance = (x - sun)**2 + ((altitude - .11)*height/width)**2
    haze = np.exp(-6 * altitude)
    sky[:] = [54, 132, 199]
    sky += haze[..., None] * np.array([165, 103, 47], np.float32)
    sky += (80*np.exp(-45*distance) + 160*np.exp(-3500*distance))[..., None]

    # Intersect view rays with a level plane 1.6 m below the eye. At
    # grazing angles fade unresolved short waves into the horizon haze.
    waves = [(k, rng.uniform(-.95, .95), rng.uniform(0, 2*np.pi)) for k in
             (.8, 1.2, 1.8, 2.5, 3.8, 5.6, 8.2, 12., 18., 26., 38., 55.)]
    for start in range(horizon, height, 128):
        block = image[start:start+128]
        v = (np.arange(start, start+len(block), dtype=np.float32)[:, None] - horizon + .5) / height
        z = 1.6 / (v + .04)
        lateral = x * z
        sx = np.zeros_like(lateral)
        sz = np.zeros_like(lateral)
        for k, angle, phase in waves:
            a, b = float(np.sin(angle)), float(np.cos(angle))
            weight = .075 / (1 + (k*z*z / (5*height))**2)
            slope = weight * np.cos(k * (a*lateral + b*z) + phase + (9.81*k)**.5 * seconds)
            sx += a*slope
            sz += b*slope
        # Schlick Fresnel response and a narrow, broken solar reflection.
        incidence = np.clip((v + .04 - sz - x*sx) / np.sqrt(1 + x*x + v*v), 0, 1)
        fresnel = .02 + .98*(1-incidence)**5
        glint = np.exp(-180*((x - sun - 2*sx)**2 + (v - .11 - 2*sz)**2))
        block[:] = [6, 73, 97]
        block += fresnel[..., None] * np.array([140, 121, 115], np.float32)
        block += (14*np.exp(-12*v) + 170*glint + 55*sz)[..., None]
    return np.clip(image, 0, 255).astype(np.uint8)
