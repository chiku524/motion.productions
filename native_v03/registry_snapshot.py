"""Derive the portable palette from the checked-in export. No database or network access."""

import argparse
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXPORT = HERE.parent / "json registry exports" / "motion-registries-2026-02-21.json"
SNAPSHOT = HERE / "discoveries.json"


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
    if args.write:
        lines = [json.dumps(name) + ": " + json.dumps(row) for name, row in entries.items()]
        SNAPSHOT.write_text("{\n  " + ",\n  ".join(lines) + "\n}\n", encoding="utf8")
    if json.loads(SNAPSHOT.read_text(encoding="utf8")) != entries:
        raise SystemExit("Discovery snapshot differs from the local registry export")
    print(len(entries), "verified discoveries")
