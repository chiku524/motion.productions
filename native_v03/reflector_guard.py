"""Auxiliary primary-surface exclusion for native sphere tracking."""

import hashlib
import numpy as np
import torch


def non_spherical_metal(labels, objects):
    surface = torch.zeros_like(labels, dtype=torch.bool)
    for obj in objects:
        if obj.material == "metal" and obj.shape != "sphere":
            surface |= labels == obj.identity
    return surface


def save_guard(clip, surface):
    np.savez_compressed(
        clip.with_suffix(".reflectors.npz"),
        non_spherical_metal=surface.cpu().numpy(),
        video_sha256=hashlib.sha256(clip.read_bytes()).hexdigest(),
    )


def load_guard(clip, shape):
    with np.load(clip.with_suffix(".reflectors.npz"), allow_pickle=False) as data:
        if data["video_sha256"].item() != hashlib.sha256(clip.read_bytes()).hexdigest():
            raise ValueError("Reflector mask belongs to a different video")
        mask = data["non_spherical_metal"]
    if mask.dtype != np.bool_ or mask.shape != tuple(shape):
        raise ValueError("Invalid reflector mask")
    return mask
