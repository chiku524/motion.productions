"""Whole-shot regularization of the native tracking camera."""

from dataclasses import replace
from functools import lru_cache
import numpy as np


@lru_cache(maxsize=8)
def operators(n):
    # Third differences leave constant velocity and constant acceleration intact.
    identity = np.eye(n)
    delta = np.diff(identity, n=3, axis=0)
    smooth = np.linalg.solve(identity + 24.0 * delta.T @ delta, identity)
    # Natural cubic through the filtered knots. Only the two end curvatures
    # are fixed. Subframes on each side of a knot share slope and curvature.
    inner = np.eye(n - 2)
    off = np.eye(n - 2, k=1)
    curvature = np.zeros_like(identity)
    curvature[1:-1] = np.linalg.solve(4 * inner + off + off.T, 6 * np.diff(smooth, n=2, axis=0))
    return smooth, curvature


def follow(frames, times, poses):
    cameras = np.array([(*c.eye, *c.target) for c, _ in frames])
    smooth, curvature = operators(len(frames))
    positions = smooth @ cameras
    bend = curvature @ cameras
    for t, (view, objects) in zip(times, poses, strict=True):
        if not 0 <= t <= len(frames) - 1:
            raise IndexError(t)
        i = min(int(t), len(frames) - 2)
        b = t - i
        a = 1 - b
        p = (
            a * positions[i]
            + b * positions[i + 1]
            + ((a**3 - a) * bend[i] + (b**3 - b) * bend[i + 1]) / 6
        )
        yield replace(view, eye=tuple(p[:3]), target=tuple(p[3:])), objects
