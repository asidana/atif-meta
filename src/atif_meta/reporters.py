"""Terminal, Markdown (GitHub Action PR comment), and JSON reporters."""
from __future__ import annotations

import json

from .runner import PairReport


def format_terminal(reports: list[PairReport], color: bool = True) -> str:
    g = "\033[32m" if color else ""
    y = "\033[33m" if color else ""
    r = "\033[31m" if color else ""
    b = "\033[1m" if color else ""
    dim = "\033[2m" if color else ""
    rst = "\033[0m" if color else ""

    lines: list[str] = []
    for rep in reports:
        status = f"{g}PASS{rst}" if rep.passed else f"{r}FAIL{rst}"
        warn_note = f", {rep.warn_count} warn" if rep.warn_count else ""
        lines.append(f"{b}atif-meta{rst} · {rep.name}  [{status} {rep.pass_count}/{len(rep.results)}{warn_note}]")
        for res in rep.results:
            if res.passed:
                badge = f"{g}PASS{rst}"
            elif res.severity == "warn":
                badge = f"{y}WARN{rst}"
            else:
                badge = f"{r}FAIL{rst}"
            lines.append(f"  {badge}  {res.relation:<26} {dim}{res.message}{rst}")
        lines.append("")
    total_fail = sum(1 for rep in reports if not rep.passed)
    summary_color = g if total_fail == 0 else r
    lines.append(f"{summary_color}{b}Summary:{rst} {len(reports) - total_fail}/{len(reports)} trajectory pairs passed.")
    return "\n".join(lines)


def format_markdown(reports: list[PairReport]) -> str:
    lines = [
        "### `atif-meta` Metamorphic Test Report",
        "",
        "| Case | Relation | Status | Detail |",
        "|---|---|---|---|",
    ]
    for rep in reports:
        for res in rep.results:
            if res.passed:
                icon = "✅ PASS"
            elif res.severity == "warn":
                icon = "⚠️ WARN"
            else:
                icon = "❌ FAIL"
            msg = res.message.replace("|", "\\|")
            lines.append(f"| `{rep.name}` | `{res.relation}` | {icon} | {msg} |")
    total_fail = sum(1 for rep in reports if not rep.passed)
    lines.extend(["", f"**Summary:** {len(reports) - total_fail}/{len(reports)} trajectory pairs passed."])
    return "\n".join(lines)


def format_json(reports: list[PairReport]) -> str:
    payload = {
        "passed": all(rep.passed for rep in reports),
        "total_pairs": len(reports),
        "failed_pairs": sum(1 for rep in reports if not rep.passed),
        "reports": [rep.to_dict() for rep in reports],
    }
    return json.dumps(payload, indent=2)
