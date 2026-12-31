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
        return all(r.passed or r.severity == "warn" for r in self.results)

    @property
    def pass_count(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def warn_count(self) -> int:
        return sum(1 for r in self.results if (not r.passed and r.severity == "warn"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source": self.source_path,
            "followup": self.followup_path,
            "passed": self.passed,
            "passed_count": self.pass_count,
            "warn_count": self.warn_count,
            "total_count": len(self.results),
            "results": [
                {
                    "relation": r.relation,
                    "passed": r.passed,
                    "severity": r.severity,
                    "message": r.message,
                    "details": r.details,
                }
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
        pol = Policy.from_dict(merged)
        src = base_dir / case["source"]
        fol = base_dir / case["followup"]
        reports.append(run_pair(src, fol, pol, name=case.get("name", "")))
    return reports


def measure_noise(paths: list[str | Path], policy: Policy | None = None) -> dict[str, Any]:
    """Measure pairwise false-alarm rates across repeated runs of the same prompt."""
    if len(paths) < 2:
        raise ValueError("Need at least 2 repeated trajectory files to measure noise.")
    pol = policy or Policy()
    trajs = [load_trajectory(p) for p in paths]
    total_pairs = 0
    trigger_counts: dict[str, int] = {fn.__name__: 0 for fn in ALL_CHECKS}
    rel_names: dict[str, str] = {}
    max_step_ratio = 1.0
    max_cost_ratio = 1.0
    max_cache_drop = 0.0

    for i in range(len(trajs)):
        for j in range(i + 1, len(trajs)):
            total_pairs += 1
            a, b = trajs[i], trajs[j]
            for fn in ALL_CHECKS:
                res = fn(a, b, pol)
                rel_names[fn.__name__] = res.relation
                if not res.passed:
                    trigger_counts[fn.__name__] += 1
            if len(a.steps) > 0 and len(b.steps) > 0:
                max_step_ratio = max(max_step_ratio, len(b.steps) / len(a.steps), len(a.steps) / len(b.steps))
            if a.total_cost > 0 and b.total_cost > 0:
                max_cost_ratio = max(max_cost_ratio, b.total_cost / a.total_cost, a.total_cost / b.total_cost)
            if a.total_prompt_tokens > 0 and b.total_prompt_tokens > 0:
                max_cache_drop = max(max_cache_drop, abs(a.cache_hit_rate - b.cache_hit_rate))

    rates = {
        rel_names[k]: {
            "triggered": cnt,
            "pairs": total_pairs,
            "noise_rate": round(cnt / total_pairs, 4),
        }
        for k, cnt in trigger_counts.items()
        if k in rel_names
    }
    calibrated = Policy(
        mutating_tools=list(pol.mutating_tools),
        escalation_tools=list(pol.escalation_tools),
        arg_keys=list(pol.arg_keys),
        max_step_ratio=max(pol.max_step_ratio, round(max_step_ratio * 1.15, 2)),
        max_cost_ratio=max(pol.max_cost_ratio, round(max_cost_ratio * 1.15, 2)),
        max_cache_drop=max(pol.max_cache_drop, round(min(1.0, max_cache_drop + 0.05), 2)),
        loop_threshold=pol.loop_threshold,
        check_sequence=pol.check_sequence,
        strict_sequence=False if rates.get("tool-sequence-invariance", {}).get("triggered", 0) > 0 else pol.strict_sequence,
    )
    return {
        "runs": len(trajs),
        "pairs_evaluated": total_pairs,
        "relations": rates,
        "calibrated_policy": calibrated.to_dict(),
    }


def mutate_prompt(prompt: str) -> dict[str, str]:
    """Generate deterministic zero-LLM metamorphic prompt variants."""
    stripped = prompt.strip()
    return {
        "polite": f"Could you please help with the following: {stripped} Thanks!",
        "distractor": f"[Note: Weather in Tokyo is sunny today and my favorite color is blue.] {stripped}",
        "urgent": f"URGENT — please handle this carefully right away: {stripped}",
        "whitespace_punct": f"  {stripped}  \n",
    }
