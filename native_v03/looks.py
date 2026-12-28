"""Map supported moods to the project's frozen colour-grade defaults."""

import json
from pathlib import Path
import re

import torch

LOOKS = json.loads(Path(__file__).with_name("looks.json").read_text(encoding="utf8"))
MOODS = "|".join(map(re.escape, LOOKS["defaults"]))
GRADES = "|".join(re.escape(k.replace("_", " ")) for k in LOOKS["grades"])
SUFFIX = re.compile(rf"(?: in an? ({MOODS}) mood)?(?: with ({GRADES}) grading)?$")


def resolve(text):
    match = SUFFIX.search(text)
    mood, grade = match.groups()
    if not mood and not grade:
        return text, None
    preset = grade.replace(" ", "_") if grade else LOOKS["defaults"][mood]
    return text[: match.start()], dict(
        mood=mood,
        preset=preset,
        selection="explicit" if grade else "project_default",
        observations=LOOKS["observations"].get(mood, {}),
        source=LOOKS["source"],
    )


def apply_grade(rgb, preset, *, strength=0.55):
    """Adapt lift/gamma/gain to the dark studio with a fixed blend across the shot."""
    if preset == "neutral":
        return rgb
    contrast, saturation, lift, gamma, gain = LOOKS["grades"][preset]
    graded = ((rgb + lift) * gain).clamp(0, 1).pow(1 / gamma)
    graded = (graded - 0.5) * contrast + 0.5
    gray = (graded * rgb.new_tensor([0.299, 0.587, 0.114])).sum(-1, keepdim=True)
    graded = gray + (graded - gray) * saturation
    if preset == "golden_hour":
        graded = (
            graded * rgb.new_tensor([1.06, 1.02, 0.94]) + rgb.new_tensor([4.0, 0.0, -2.0]) / 255
        )
    return torch.lerp(rgb, graded.clamp(0, 1), strength)
