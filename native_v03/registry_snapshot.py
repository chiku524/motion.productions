"""Derive the portable palette from the checked-in export. No database or network access."""

import argparse
import ast
from collections import Counter
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXPORT = HERE.parent / "json registry exports" / "motion-registries-2026-02-21.json"
SNAPSHOT = HERE / "discoveries.json"
LOOKS = HERE / "looks.json"


def literal(relative, name):
    tree = ast.parse((HERE.parent / relative).read_text(encoding="utf8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id == name for t in targets):
                return ast.literal_eval(node.value)
    raise ValueError(name)


def derive_looks():
    data = json.loads(EXPORT.read_text(encoding="utf8"))["registries"]
    moods = {row["value"] for row in data["semantic_narrative"]["mood"]}
    tones = literal("src/creation/builder.py", "tone_to_lighting")
    presets = literal("src/lighting/grading.py", "LIGHTING_PRESETS")
    counts = {k: Counter() for k in tones}
    for entry in data["interpretation"]:
        instruction = entry["instruction"]
        tone = instruction.get("tone")
        if tone in counts:
            counts[tone][instruction["lighting_preset"]] += 1
    if not tones.keys() <= moods or not set(tones.values()) <= presets.keys():
        raise ValueError("Unrecognised tone or preset in project defaults")
    return dict(
        source=EXPORT.name,
        defaults=tones,
        observations=counts,
        grades={k: list(v) for k, v in presets.items()},
    )


def derive():
    data = json.loads(EXPORT.read_text(encoding="utf8"))["registries"]
    pure = data["pure_static"]
    protected = {r["name"].lower() for r in pure["primitives"]["color_primaries"]}
    entries = {}
    for row in sorted(pure["discoveries"]["colors"], key=lambda r: (-r["count"], r["key"])):
        name = row["name"].lower()
        if name not in protected:
            entries.setdefault(name, dict(key=row["key"], rgb=[row[c] for c in "rgb"]))
    canonical = data["blended_dynamic"]["canonical"]["camera_motion"]
    for name in ("static", "arc", "pan", "dolly", "truck", "tracking"):
        if name not in canonical:
            raise ValueError(name)
    return dict(sorted(entries.items()))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true", help="Refresh the checked-in local snapshot")
    args = p.parse_args()
    entries = derive()
    looks = derive_looks()
    if args.write:
        LOOKS.write_text(json.dumps(looks, indent=2, sort_keys=True) + "\n", encoding="utf8")
        lines = [json.dumps(name) + ": " + json.dumps(row) for name, row in entries.items()]
        SNAPSHOT.write_text("{\n  " + ",\n  ".join(lines) + "\n}\n", encoding="utf8")
    if json.loads(SNAPSHOT.read_text(encoding="utf8")) != entries:
        raise SystemExit("Discovery snapshot differs from the local registry export")
    if json.loads(LOOKS.read_text(encoding="utf8")) != looks:
        raise SystemExit("Native looks differ from the project settings or export")
    print(len(entries), "verified discoveries")
