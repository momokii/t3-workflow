#!/usr/bin/env python3
"""Validate a recorded eval report with the stdlib-only eval gate.

    python3 evals/run_eval.py --report eval.json [--key ~/.config/t3-workflow/evals/holdout-key.json] [--config config.json]

Exit 0 means the report passed the frozen gate; exit 1 means FAIL; exit 2 means the
report/key could not be read. A 10/10 result is evidence for these cases, not a
certification of the skill in every context.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from eval_gate import DEFAULT_KEY, validate_report_file  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True)
    parser.add_argument("--key", default="", help="holdout key outside the worker workspace")
    parser.add_argument("--config", default="")
    args = parser.parse_args()
    config = {}
    if args.config:
        try:
            config = json.loads(Path(args.config).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"config unreadable: {exc}", file=sys.stderr)
            return 2
    result = validate_report_file(args.report, config, key_path=args.key or None)
    print(json.dumps(result, indent=2, sort_keys=True))
    if result["ok"]:
        return 0
    return 2 if result["result"] == "BLOCKED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
