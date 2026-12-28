"""Check quickstart dependencies and parse the take examples without rendering."""

from pathlib import Path
import re
import shlex

from bundle import ARTIFACTS
from direct import parse, validate_blur
import lens
from take import parser


def examples(text):
    cli = parser()
    used = set()
    for line in text.splitlines():
        if not line.strip().startswith("python native_v03/take.py "):
            continue
        args = cli.parse_args(shlex.split(line)[2:])
        if args.weights or not re.fullmatch("[a-z0-9-]+", str(args.out)):
            raise ValueError("Use bundled weights and a simple new directory for each example")
        if args.out in used:
            raise ValueError(f"Repeated take destination {args.out}")
        used.add(args.out)
        plan = parse(args.prompt, spin=args.spin)
        plan.stage_settings(args.floor, args.environment)
        lens.validate_focus(plan, plan.resolve_focus(args.focus), args.aperture, args.lens_preview)
        if args.motion_blur:
            validate_blur(plan)
        yield args


def check():
    path = Path(__file__).with_name("QUICKSTART.md")
    text = path.read_text(encoding="utf8")
    refs = {s.rstrip(".") for s in re.findall(r"output/native-v03/[a-zA-Z0-9_./-]+", text)}
    missing = refs - set(ARTIFACTS)
    if missing:
        raise ValueError(f"Missing kit references {sorted(missing)}")
    cases = list(examples(text))
    if not cases or not refs:
        raise ValueError("Expected take examples and kit references")
    print(len(cases), "take commands and", len(refs), "kit references checked")


if __name__ == "__main__":
    check()
