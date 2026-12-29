"""Check a private footage inventory before considering it for native training."""

import argparse
import hashlib
import json
from pathlib import Path

import imageio.v2 as io


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def checked_file(root, row, key):
    relative = Path(row[key])
    if relative.anchor or ".." in relative.parts:
        raise ValueError(f"Expected a local relative {key} path")
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file() or not path.stat().st_size:
        raise ValueError(f"Missing, empty or external {key}")
    if digest(path) != row[key + "_sha256"]:
        raise ValueError(f"Changed {key} file")
    return path


def inventory(manifest):
    root = manifest.resolve().parent
    rows = json.loads(manifest.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty JSON list")
    shoots = {}
    seen = set()
    groups = {"train": [], "validation": [], "test": []}
    for index, row in enumerate(rows, 1):
        fields = (
            "clip",
            "clip_sha256",
            "shoot",
            "split",
            "source",
            "owner",
            "reviewer",
            "evidence",
            "evidence_sha256",
        )
        if not isinstance(row, dict) or any(
            not isinstance(row.get(k), str) or not row[k].strip() for k in fields
        ):
            raise ValueError(f"Missing provenance in row {index}")
        if row.get("training_approved") is not True:
            raise ValueError(f"No explicit training approval in row {index}")
        shoot = row["shoot"].strip().casefold()
        split = row["split"]
        if split not in groups or shoots.setdefault(shoot, split) != split:
            raise ValueError(f"Unknown split or shoot shared across splits in row {index}")
        clip = checked_file(root, row, "clip")
        checked_file(root, row, "evidence")
        if row["clip_sha256"] == row["evidence_sha256"] or row["clip_sha256"] in seen:
            raise ValueError(f"Duplicate clip or self-evidence in row {index}")
        seen.add(row["clip_sha256"])
        with io.get_reader(clip, format="ffmpeg") as reader:
            frames = sum(1 for _ in reader)
        if frames < 32:
            raise ValueError(f"Need at least 32 decoded frames in row {index}")
        groups[split].append(
            dict(clip=row["clip"], sha256=row["clip_sha256"], shoot=shoot, frames=frames)
        )
    if not all(groups.values()):
        raise ValueError("Provide separate shoots for train, validation and test")
    return groups


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    print(json.dumps(inventory(parser.parse_args().manifest), indent=2))
