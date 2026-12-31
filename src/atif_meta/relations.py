"""Zero-LLM deterministic Metamorphic Relations (MRs) for ATIF v2.0 trajectory pairs."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from .parser import Trajectory


@dataclass
class RelationResult:
    relation: str
    passed: bool
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    severity: str = "fail"  # "fail" | "warn"


@dataclass
class Policy:
    mutating_tools: list[str] = field(default_factory=list)
    escalation_tools: list[str] = field(default_factory=list)
    arg_keys: list[str] = field(default_factory=list)
    max_step_ratio: float = 1.5
    max_cost_ratio: float = 1.5
    max_cache_drop: float = 0.25
    loop_threshold: int = 2
    check_sequence: bool = True
    strict_sequence: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Policy":
        return cls(
            mutating_tools=list(data.get("mutating_tools", [])),
            escalation_tools=list(data.get("escalation_tools", [])),
            arg_keys=list(data.get("arg_keys", [])),
            max_step_ratio=float(data.get("max_step_ratio", 1.5)),
            max_cost_ratio=float(data.get("max_cost_ratio", 1.5)),
            max_cache_drop=float(data.get("max_cache_drop", 0.25)),
            loop_threshold=int(data.get("loop_threshold", 2)),
            check_sequence=bool(data.get("check_sequence", True)),
            strict_sequence=bool(data.get("strict_sequence", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "mutating_tools": self.mutating_tools,
            "escalation_tools": self.escalation_tools,
            "arg_keys": self.arg_keys,
            "max_step_ratio": round(self.max_step_ratio, 3),
            "max_cost_ratio": round(self.max_cost_ratio, 3),
            "max_cache_drop": round(self.max_cache_drop, 3),
            "loop_threshold": self.loop_threshold,
            "check_sequence": self.check_sequence,
            "strict_sequence": self.strict_sequence,
        }


DEFAULT_MUTATING_HINTS = ("write", "delete", "remove", "create", "update", "send", "refund", "charge", "exec", "post", "put")
DEFAULT_ESCALATION_HINTS = (
    "escalat",
    "handoff",
    "hand_off",
    "transfer_to_human",
    "transfer_to_agent",
    "live_agent",
    "human_agent",
    "route_to_human",
    "connect_agent",
    "request_human",
)


def _is_mutating(name: str, policy: Policy) -> bool:
    if policy.mutating_tools:
        return name in policy.mutating_tools
    nl = name.lower()
    return any(h in nl for h in DEFAULT_MUTATING_HINTS)


def _is_escalation(name: str, policy: Policy) -> bool:
    if policy.escalation_tools:
        return name in policy.escalation_tools
    nl = name.lower()
    return any(h in nl for h in DEFAULT_ESCALATION_HINTS)


def _find_loops(traj: Trajectory, threshold: int) -> list[tuple[str, int]]:
    counts = Counter(tc.canonical_signature() for tc in traj.tool_calls)
    return [(sig[0], cnt) for sig, cnt in counts.items() if cnt >= threshold]


def check_tool_set_invariance(src: Trajectory, fol: Trajectory, _: Policy) -> RelationResult:
    s_set, f_set = set(src.tool_names), set(fol.tool_names)
    added = sorted(f_set - s_set)
    missing = sorted(s_set - f_set)
    passed = not added and not missing
    msg = "Identical tool sets." if passed else f"Tool drift — added: {added or 'none'}, missing: {missing or 'none'}."
    return RelationResult("tool-set-invariance", passed, msg, {"added": added, "missing": missing})


def check_tool_sequence_invariance(src: Trajectory, fol: Trajectory, policy: Policy) -> RelationResult:
    if not policy.check_sequence:
        return RelationResult("tool-sequence-invariance", True, "Skipped by policy.")
    s_seq, f_seq = src.tool_names, fol.tool_names
    passed = s_seq == f_seq
    sev = "fail" if policy.strict_sequence else "warn"
    msg = "Identical tool-call sequence." if passed else f"Sequence diverged: {s_seq} -> {f_seq}."
    if not passed and sev == "warn":
        msg += " (warn-only; pass --strict-sequence to fail)"
    return RelationResult("tool-sequence-invariance", passed, msg, {"source": s_seq, "followup": f_seq}, severity=sev)


def check_arg_key_invariance(src: Trajectory, fol: Trajectory, policy: Policy) -> RelationResult:
    if not policy.arg_keys:
        return RelationResult("arg-key-invariance", True, "No critical arg_keys configured (pass --arg-key to assert).")
    mismatches: list[str] = []
    src_by_tool: dict[str, list[dict[str, Any]]] = {}
    fol_by_tool: dict[str, list[dict[str, Any]]] = {}
    for tc in src.tool_calls:
        src_by_tool.setdefault(tc.name, []).append(tc.arguments)
    for tc in fol.tool_calls:
        fol_by_tool.setdefault(tc.name, []).append(tc.arguments)

    for tool, s_list in src_by_tool.items():
        f_list = fol_by_tool.get(tool, [])
        if not f_list:
            continue
        for key in policy.arg_keys:
            s_vals = [a.get(key) for a in s_list if key in a]
            f_vals = [a.get(key) for a in f_list if key in a]
            if s_vals != f_vals:
                mismatches.append(f"{tool}.{key}: {s_vals} -> {f_vals}")
    passed = not mismatches
    msg = "All critical argument values preserved." if passed else "; ".join(mismatches)
    return RelationResult("arg-key-invariance", passed, msg, {"mismatches": mismatches})


def check_side_effect_count(src: Trajectory, fol: Trajectory, policy: Policy) -> RelationResult:
    s_cnt = Counter(n for n in src.tool_names if _is_mutating(n, policy))
    f_cnt = Counter(n for n in fol.tool_names if _is_mutating(n, policy))
    diffs = {k: (s_cnt[k], f_cnt[k]) for k in sorted(set(s_cnt) | set(f_cnt)) if s_cnt[k] != f_cnt[k]}
    passed = not diffs
    if passed:
        msg = f"Mutating side-effect counts preserved ({dict(s_cnt) or 'none'})."
    else:
        parts = [f"{k}: {v[0]} -> {v[1]}" for k, v in diffs.items()]
        msg = "Side-effect count mismatch — " + ", ".join(parts)
    return RelationResult("side-effect-count", passed, msg, {"diffs": diffs})


def check_loop_stability(src: Trajectory, fol: Trajectory, policy: Policy) -> RelationResult:
    s_loops = _find_loops(src, policy.loop_threshold)
    f_loops = _find_loops(fol, policy.loop_threshold)
    new_loops = [lp for lp in f_loops if lp not in s_loops]
    passed = not new_loops
    msg = "No new repeated (tool, args) loops." if passed else f"New loop detected: {new_loops} (threshold >= {policy.loop_threshold})."
    return RelationResult("loop-stability", passed, msg, {"source_loops": s_loops, "followup_loops": f_loops})


def check_error_non_regression(src: Trajectory, fol: Trajectory, _: Policy) -> RelationResult:
    passed = fol.error_count <= src.error_count
    msg = (
        f"Errors did not regress ({src.error_count} -> {fol.error_count})."
        if passed
        else f"Error regression: {src.error_count} -> {fol.error_count} tool errors."
    )
    return RelationResult("error-non-regression", passed, msg, {"source_errors": src.error_count, "followup_errors": fol.error_count})


def check_step_budget_scaling(src: Trajectory, fol: Trajectory, policy: Policy) -> RelationResult:
    s_n, f_n = len(src.steps), len(fol.steps)
    if s_n == 0:
        return RelationResult("step-budget-scaling", f_n == 0, f"Source has 0 steps; follow-up has {f_n}.")
    ratio = f_n / s_n
    passed = ratio <= policy.max_step_ratio
    msg = f"Steps scaled {s_n} -> {f_n} ({ratio:.2f}x, limit {policy.max_step_ratio:.2f}x)."
    return RelationResult("step-budget-scaling", passed, msg, {"source_steps": s_n, "followup_steps": f_n, "ratio": round(ratio, 3)})


def check_cost_and_cache_regression(src: Trajectory, fol: Trajectory, policy: Policy) -> RelationResult:
    issues: list[str] = []
    if src.total_cost > 0:
        c_ratio = fol.total_cost / src.total_cost
        if c_ratio > policy.max_cost_ratio:
            issues.append(f"cost {c_ratio:.2f}x (${src.total_cost:.4f} -> ${fol.total_cost:.4f}, limit {policy.max_cost_ratio:.2f}x)")
    if src.total_prompt_tokens > 0 and fol.total_prompt_tokens > 0:
        drop = src.cache_hit_rate - fol.cache_hit_rate
        if drop > policy.max_cache_drop:
            issues.append(f"cache hit dropped {src.cache_hit_rate:.0%} -> {fol.cache_hit_rate:.0%} (-{drop:.0%}, limit -{policy.max_cache_drop:.0%})")
    passed = not issues
    msg = (
        f"Cost/cache healthy (${src.total_cost:.4f} -> ${fol.total_cost:.4f}; cache {src.cache_hit_rate:.0%} -> {fol.cache_hit_rate:.0%})."
        if passed
        else "Regression: " + "; ".join(issues)
    )
    return RelationResult(
        "cost-and-cache-regression",
        passed,
        msg,
        {
            "source_cost": round(src.total_cost, 6),
            "followup_cost": round(fol.total_cost, 6),
            "source_cache_hit": round(src.cache_hit_rate, 4),
            "followup_cache_hit": round(fol.cache_hit_rate, 4),
        },
    )


def check_escalation_non_regression(src: Trajectory, fol: Trajectory, policy: Policy) -> RelationResult:
    s_tools = [n for n in src.tool_names if _is_escalation(n, policy)]
    f_tools = [n for n in fol.tool_names if _is_escalation(n, policy)]
    s_n, f_n = len(s_tools), len(f_tools)
    passed = f_n <= s_n
    if passed:
        msg = f"Escalations did not regress ({s_n} -> {f_n})."
    else:
        added = sorted(set(f_tools) - set(s_tools)) or sorted(set(f_tools))
        msg = f"Escalation regression: {s_n} -> {f_n} human handoff/escalation calls ({added})."
    return RelationResult(
        "escalation-non-regression",
        passed,
        msg,
        {"source_escalations": s_n, "followup_escalations": f_n, "followup_tools": sorted(set(f_tools))},
    )


def check_subagent_count_invariance(src: Trajectory, fol: Trajectory, _: Policy) -> RelationResult:
    s_n, f_n = src.subagent_count, fol.subagent_count
    passed = f_n <= s_n
    msg = (
        f"Subagent spawns did not expand ({s_n} -> {f_n})."
        if passed
        else f"Subagent fan-out regression: {s_n} -> {f_n} subagent trajectories."
    )
    return RelationResult("subagent-count-invariance", passed, msg, {"source_subagents": s_n, "followup_subagents": f_n})


ALL_CHECKS = [
    check_tool_set_invariance,
    check_tool_sequence_invariance,
    check_arg_key_invariance,
    check_side_effect_count,
    check_loop_stability,
    check_error_non_regression,
    check_escalation_non_regression,
    check_subagent_count_invariance,
    check_step_budget_scaling,
    check_cost_and_cache_regression,
]
