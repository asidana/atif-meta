"""CLI entry point for atif-meta."""
from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .relations import Policy
from .reporters import format_json, format_markdown, format_terminal
from .runner import mutate_prompt, run_pair, run_suite


def _emit(reports, fmt: str, no_color: bool) -> int:
    if fmt == "json":
        print(format_json(reports))
    elif fmt == "markdown":
        print(format_markdown(reports))
    else:
        print(format_terminal(reports, color=(not no_color and sys.stdout.isatty())))
    return 0 if all(r.passed for r in reports) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="atif-meta",
        description="Zero-oracle metamorphic testing CLI for ATIF v2.0 AI agent trajectories.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Compare a source and follow-up ATIF v2.0 trajectory.")
    p_check.add_argument("source", help="Baseline .atif.jsonl / .atif-e.jsonl / JSON file")
    p_check.add_argument("followup", help="Transformed follow-up trajectory file")
    p_check.add_argument("--name", default="", help="Optional case label")
    p_check.add_argument("--mutating-tool", action="append", default=[], help="Explicit mutating tool name (repeatable)")
    p_check.add_argument("--arg-key", action="append", default=[], help="Critical argument key to assert invariance on (repeatable)")
    p_check.add_argument("--max-step-ratio", type=float, default=1.5)
    p_check.add_argument("--max-cost-ratio", type=float, default=1.5)
    p_check.add_argument("--max-cache-drop", type=float, default=0.25)
    p_check.add_argument("--loop-threshold", type=int, default=2)
    p_check.add_argument("--ignore-sequence", action="store_true", help="Ignore tool ordering; check set invariance only")
    p_check.add_argument("--format", choices=["terminal", "markdown", "json"], default="terminal")
    p_check.add_argument("--no-color", action="store_true")

    p_suite = sub.add_parser("suite", help="Run a batch suite JSON manifest of trajectory pairs.")
    p_suite.add_argument("manifest", help="Path to suite.json")
    p_suite.add_argument("--format", choices=["terminal", "markdown", "json"], default="terminal")
    p_suite.add_argument("--no-color", action="store_true")

    p_mut = sub.add_parser("mutate", help="Generate deterministic zero-LLM metamorphic prompt variants.")
    p_mut.add_argument("prompt", help="Source user prompt")
    p_mut.add_argument("--json", action="store_true", help="Output JSON")

    args = parser.parse_args(argv)
    if args.command == "check":
        pol = Policy(
            mutating_tools=args.mutating_tool,
            arg_keys=args.arg_key,
            max_step_ratio=args.max_step_ratio,
            max_cost_ratio=args.max_cost_ratio,
            max_cache_drop=args.max_cache_drop,
            loop_threshold=args.loop_threshold,
            check_sequence=not args.ignore_sequence,
        )
        rep = run_pair(args.source, args.followup, pol, name=args.name)
        return _emit([rep], args.format, args.no_color)

    if args.command == "suite":
        reports = run_suite(args.manifest)
        return _emit(reports, args.format, args.no_color)

    if args.command == "mutate":
        variants = mutate_prompt(args.prompt)
        if args.json:
            print(json.dumps(variants, indent=2))
        else:
            for k, v in variants.items():
                print(f"[{k}]\n  {v}\n")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
