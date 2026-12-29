"""Produce a compact comparison and verify paired baselines."""

import argparse
import json
from pathlib import Path
from benchmark import summary


def report(root):
    result = {}
    for name, left, right, count in (
        ("forward", "final", "final2", 60),
        ("stress", "stress", "stress2", 10),
        ("blind", "blind1", "blind2", 20),
    ):
        runs = []
        for folder in (left, right):
            rows = [
                row
                for f in sorted((root / folder).glob("*.json"))
                for row in json.loads(f.read_text())["rows"]
            ]
            if len(rows) != count:
                raise ValueError(f"Incomplete study {folder}")
            runs.append(rows)
        paired = []
        for a, b in zip(*runs, strict=True):
            if a["spec"] != b["spec"] or a["scores"]["v04"] != b["scores"]["v04"]:
                raise ValueError("Mismatched scenes or v0.4 results")
            paired.append(
                dict(
                    spec=a["spec"],
                    scores=dict(
                        v04=a["scores"]["v04"],
                        forward=a["scores"]["v05"],
                        varied=b["scores"]["v05"],
                    ),
                )
            )
        result[name] = summary(paired)
        if name == "blind":
            for reverse in (True, False):
                result["blind_reverse" if reverse else "blind_forward"] = summary(
                    [r for r in paired if bool(r["spec"].get("reverse")) == reverse]
                )
            result["blind_twins"] = summary([r for r in paired if r["spec"]["kind"] == "twins"])
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    args.output.write_text(json.dumps(report(args.root), indent=2) + "\n")
