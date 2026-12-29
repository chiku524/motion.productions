"""Check existing MP4s against original prompts without rerendering or accessing D1."""
import argparse
from collections import Counter
import json
from pathlib import Path

from src.analysis.verification import verify_output


def evaluate(cases, root):
    if not cases:
        raise ValueError("Provide at least one brief")
    reports = []
    for case in cases:
        plan = json.loads((root / case["plan"]).read_text(encoding="utf-8")) if case.get("plan") else {}
        prompt = case.get("prompt", plan.get("prompt"))
        duration = case.get("duration", plan.get("durationSeconds"))
        if not prompt or not duration or duration <= 0:
            raise ValueError("Each brief needs a prompt and positive duration")
        if plan and (prompt != plan["prompt"] or duration != plan["durationSeconds"]):
            raise ValueError("Plan and brief differ")
        report = verify_output(root / case["video"], prompt, duration,
                               bindings=plan.get("bindings", ()), plan_id=plan.get("id"))
        reports.append({"video": case["video"], **report})
    totals = Counter(report["status"] for report in reports)
    return {"total": len(cases), "counts": dict(totals), "passRate": totals["pass"] / len(cases),
            "reports": reports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", nargs="?")
    parser.add_argument("--plan", help="Optional scene preview for interpreting named values")
    parser.add_argument("--prompt")
    parser.add_argument("--duration", type=float)
    parser.add_argument("--suite", type=Path, help="JSON array of briefs with paths relative to this file")
    args = parser.parse_args()
    if bool(args.suite) == bool(args.video):
        parser.error("Choose a video or a suite")
    if args.suite:
        result = evaluate(json.loads(args.suite.read_text(encoding="utf-8")), args.suite.parent)
    else:
        result = evaluate([{k: v for k, v in vars(args).items() if v is not None}], Path.cwd())
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["passRate"] == 1 else 1


if __name__ == "__main__":
    raise SystemExit(main())
