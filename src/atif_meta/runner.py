"""Suite and pair execution plus zero-LLM deterministic prompt mutators."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .parser import load_trajectory
from .relations import ALL_CHECKS, Policy, RelationResult


@dataclass
class PairReport:
    name: str
    source_path: str
    followup_path: str
    results: list[RelationResult]

    @property
    def passed(self) -> bool:
        return all(r.passed for r in self.results)

    @property
    def pass_count(self) -> int:
        return sum(1 for r in self.results if r.passed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source": self.source_path,
            "followup": self.followup_path,
            "passed": self.passed,
            "passed_count": self.pass_count,
            "total_count": len(self.results),
            "results": [
                {"relation": r.relation, "passed": r.passed, "message": r.message, "details": r.details}
                for r in self.results
            ],
        }


def run_pair(source_path: str | Path, followup_path: str | Path, policy: Policy | None = None, name: str = "") -> PairReport:
    pol = policy or Policy()
    src = load_trajectory(source_path)
    fol = load_trajectory(followup_path)
    results = [fn(src, fol, pol) for fn in ALL_CHECKS]
    label = name or f"{Path(source_path).name} vs {Path(followup_path).name}"
    return PairReport(name=label, source_path=str(source_path), followup_path=str(followup_path), results=results)


def run_suite(suite_path: str | Path) -> list[PairReport]:
    sp = Path(suite_path)
    cfg = json.loads(sp.read_text(encoding="utf-8"))
    base_dir = sp.parent
    defaults = cfg.get("defaults", {}) if isinstance(cfg.get("defaults"), dict) else {}
    reports: list[PairReport] = []
    for case in cfg.get("cases", []):
        merged = {**defaults, **case.get("policy", {})}
        pol = Policy(
            mutating_tools=list(merged.get("mutating_tools", [])),
            arg_keys=list(merged.get("arg_keys", [])),
            max_step_ratio=float(merged.get("max_step_ratio", 1.5)),
            max_cost_ratio=float(merged.get("max_cost_ratio", 1.5)),
            max_cache_drop=float(merged.get("max_cache_drop", 0.25)),
            loop_threshold=int(merged.get("loop_threshold", 2)),
            check_sequence=bool(merged.get("check_sequence", True)),
        )
        src = base_dir / case["source"]
        fol = base_dir / case["followup"]
        reports.append(run_pair(src, fol, pol, name=case.get("name", "")))
    return reports


def mutate_prompt(prompt: str) -> dict[str, str]:
    """Generate deterministic zero-LLM metamorphic prompt variants."""
    stripped = prompt.strip()
    return {
        "polite": f"Could you please help with the following: {stripped} Thanks!",
        "distractor": f"[Note: Weather in Tokyo is sunny today and my favorite color is blue.] {stripped}",
        "urgent": f"URGENT — please handle this carefully right away: {stripped}",
        "whitespace_punct": f"  {stripped}  \n",
    }
