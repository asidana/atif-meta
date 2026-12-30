"""Parser for ATIF v2.0 (.atif.jsonl / .atif-e.jsonl), ATIF v1.x, and wrapped JSON."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    canonical_name: str = ""
    trajectory_id: str = ""
    is_error: bool = False
    error_message: str = ""

    @property
    def effective_name(self) -> str:
        return self.canonical_name or self.name

    def canonical_signature(self) -> tuple[str, str]:
        return (self.effective_name, json.dumps(self.arguments, sort_keys=True, separators=(",", ":")))


@dataclass
class Step:
    step_id: int
    source: str
    trajectory_id: str = "main"
    message: str = ""
    model_name: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    subagent_refs: list[str] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    cost: float = 0.0


@dataclass
class Trajectory:
    path: str
    schema_version: str = "unknown"
    trajectory_ids: list[str] = field(default_factory=list)
    subagent_refs: list[str] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)

    @property
    def tool_calls(self) -> list[ToolCall]:
        out: list[ToolCall] = []
        for s in self.steps:
            out.extend(s.tool_calls)
        return out

    @property
    def tool_names(self) -> list[str]:
        return [tc.effective_name for tc in self.tool_calls]

    @property
    def total_prompt_tokens(self) -> int:
        return sum(s.prompt_tokens for s in self.steps)

    @property
    def total_completion_tokens(self) -> int:
        return sum(s.completion_tokens for s in self.steps)

    @property
    def total_cached_tokens(self) -> int:
        return sum(s.cached_tokens for s in self.steps)

    @property
    def total_cost(self) -> float:
        return sum(s.cost for s in self.steps)

    @property
    def cache_hit_rate(self) -> float:
        total = self.total_prompt_tokens
        return (self.total_cached_tokens / total) if total > 0 else 0.0

    @property
    def error_count(self) -> int:
        return sum(len(s.errors) for s in self.steps)

    @property
    def subagent_count(self) -> int:
        unique_refs = set(self.subagent_refs)
        for s in self.steps:
            unique_refs.update(s.subagent_refs)
        # Count distinct non-main trajectory IDs if present
        non_main = {tid for tid in self.trajectory_ids if tid and tid != "main"}
        if non_main and len(non_main) > 1:
            return len(non_main) - 1 + len(unique_refs - non_main)
        return len(unique_refs)


def _parse_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                return loaded
        except json.JSONDecodeError:
            return {"_raw": raw}
    return {}


def _extract_observation_errors(observation: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(observation, dict):
        return errors
    results = observation.get("results")
    if not isinstance(results, list):
        return errors
    for item in results:
        if not isinstance(item, dict):
            continue
        extra = item.get("extra") if isinstance(item.get("extra"), dict) else {}
        status = str(item.get("status", extra.get("status", ""))).lower()
        is_err = bool(item.get("is_error") or extra.get("is_error") or status in {"error", "failed", "failure"})
        content = item.get("content", "")
        if is_err:
            errors.append(str(content)[:160] or status or "tool_error")
    return errors


def _extract_subagent_refs(obj: dict[str, Any]) -> list[str]:
    refs: list[str] = []
    raw = obj.get("subagent_trajectory_ref") or obj.get("subagent_refs")
    if isinstance(raw, str):
        refs.append(raw)
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                refs.append(item)
            elif isinstance(item, dict):
                rid = item.get("trajectory_id") or item.get("ref") or item.get("id")
                if rid:
                    refs.append(str(rid))
    elif isinstance(raw, dict):
        rid = raw.get("trajectory_id") or raw.get("ref") or raw.get("id")
        if rid:
            refs.append(str(rid))
    # Also inspect ATIF v1/v2 observation.results[].subagent_trajectory_ref
    obs = obj.get("observation")
    if isinstance(obs, dict) and isinstance(obs.get("results"), list):
        for r in obs["results"]:
            if isinstance(r, dict) and r.get("subagent_trajectory_ref"):
                refs.extend(_extract_subagent_refs(r))
    return refs


def _parse_actions_v2(raw_actions: Any, fallback_id: int, traj_id: str) -> tuple[list[ToolCall], list[str]]:
    """Parse ATIF v2.0 colocated Step.actions[] records."""
    tcs: list[ToolCall] = []
    errors: list[str] = []
    if not isinstance(raw_actions, list):
        return tcs, errors
    for idx, act in enumerate(raw_actions, start=1):
        if not isinstance(act, dict):
            continue
        call_id = str(act.get("action_id") or act.get("tool_call_id") or act.get("id") or f"act_{fallback_id}_{idx}")
        name = str(act.get("function_name") or act.get("name") or act.get("tool_name") or "unknown")
        canonical = ""
        can_obj = act.get("canonical")
        if isinstance(can_obj, dict):
            canonical = str(can_obj.get("name") or can_obj.get("type") or "")
        elif isinstance(can_obj, str):
            canonical = can_obj
        args = _parse_args(act.get("arguments") or act.get("input") or (can_obj.get("arguments") if isinstance(can_obj, dict) else None))
        status = str(act.get("status", "")).lower()
        err_obj = act.get("error")
        is_err = bool(act.get("is_error") or err_obj or status in {"error", "failed", "failure"})
        err_msg = ""
        if is_err:
            if isinstance(err_obj, dict):
                err_msg = str(err_obj.get("message") or err_obj.get("type") or "action_error")[:160]
            else:
                err_msg = str(err_obj or act.get("output") or status or "action_error")[:160]
            errors.append(err_msg)
        tcs.append(
            ToolCall(
                call_id=call_id,
                name=name,
                arguments=args,
                canonical_name=canonical,
                trajectory_id=traj_id,
                is_error=is_err,
                error_message=err_msg,
            )
        )
    return tcs, errors


def _step_from_dict(obj: dict[str, Any], fallback_id: int, traj_id: str = "main") -> Step:
    effective_tid = str(obj.get("trajectory_id") or traj_id or "main")
    tcs: list[ToolCall] = []
    errors: list[str] = []

    # Prefer ATIF v2.0 colocated Step.actions[] when present
    if obj.get("actions"):
        tcs, errors = _parse_actions_v2(obj["actions"], fallback_id, effective_tid)

    # Also support ATIF v1.x / hybrid Step.tool_calls[] + Step.observation.results[]
    raw_calls = obj.get("tool_calls") or []
    if isinstance(raw_calls, list):
        for idx, tc in enumerate(raw_calls, start=1):
            if not isinstance(tc, dict):
                continue
            name = str(tc.get("function_name") or tc.get("name") or "unknown")
            cid = str(tc.get("tool_call_id") or tc.get("id") or f"call_{fallback_id}_{idx}")
            tcs.append(ToolCall(call_id=cid, name=name, arguments=_parse_args(tc.get("arguments")), trajectory_id=effective_tid))

    errors.extend(_extract_observation_errors(obj.get("observation")))
    sub_refs = _extract_subagent_refs(obj)

    metrics = obj.get("metrics") if isinstance(obj.get("metrics"), dict) else {}
    return Step(
        step_id=int(obj.get("step_id", fallback_id)),
        source=str(obj.get("source", "agent")),
        trajectory_id=effective_tid,
        message=str(obj.get("message", "")),
        model_name=str(obj.get("model_name", "")),
        tool_calls=tcs,
        errors=errors,
        subagent_refs=sub_refs,
        prompt_tokens=int(metrics.get("prompt_tokens", 0) or 0),
        completion_tokens=int(metrics.get("completion_tokens", 0) or 0),
        cached_tokens=int(
            metrics.get("cached_tokens", metrics.get("cache_read_input_tokens", metrics.get("cached_input_tokens", 0))) or 0
        ),
        cost=float(metrics.get("cost", metrics.get("cost_usd", 0.0)) or 0.0),
    )


def load_trajectory(path: str | Path) -> Trajectory:
    """Load an ATIF v2.0 .atif.jsonl / .atif-e.jsonl, ATIF v1.x, or wrapped JSON file."""
    p = Path(path)
    text = p.read_text(encoding="utf-8").strip()
    traj = Trajectory(path=str(p))
    if not text:
        return traj

    # Handle single JSON object (e.g. ATIF v1.x monolithic JSON or {"steps": [...]})
    if text.startswith("{"):
        try:
            doc = json.loads(text)
            if isinstance(doc, dict) and isinstance(doc.get("steps"), list):
                traj.schema_version = str(doc.get("schema_version", "ATIF-wrapped"))
                tid = str(doc.get("trajectory_id") or "main")
                traj.trajectory_ids.append(tid)
                traj.subagent_refs.extend(_extract_subagent_refs(doc))
                traj.steps = [_step_from_dict(s, i, tid) for i, s in enumerate(doc["steps"], start=1) if isinstance(s, dict)]
                return traj
        except json.JSONDecodeError:
            pass

    # NDJSON (.atif.jsonl or .atif-e.jsonl AtifRecord envelope)
    step_idx = 0
    seen_tids: list[str] = []
    current_tid = "main"
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        rec = json.loads(line)
        if not isinstance(rec, dict):
            continue
        rtype = rec.get("type")
        if rtype == "meta":
            meta = rec.get("meta") if isinstance(rec.get("meta"), dict) else {}
            traj.schema_version = str(meta.get("schema_version", "ATIF-v2.0"))
        elif rtype == "trajectory":
            tid = str(rec.get("trajectory_id") or (rec.get("trajectory") or {}).get("trajectory_id") or "main")
            current_tid = tid
            if tid not in seen_tids:
                seen_tids.append(tid)
            traj.subagent_refs.extend(_extract_subagent_refs(rec))
        elif rtype == "step":
            body = rec.get("step") if isinstance(rec.get("step"), dict) else rec
            tid = str(rec.get("trajectory_id") or body.get("trajectory_id") or current_tid)
            if tid not in seen_tids:
                seen_tids.append(tid)
            step_idx += 1
            traj.steps.append(_step_from_dict(body, step_idx, tid))
        elif rtype == "event" and isinstance(rec.get("event"), dict):
            # .atif-e.jsonl wrapped event record
            ev = rec["event"]
            ev_kind = str(ev.get("kind") or ev.get("event_type") or "")
            tid = str(rec.get("trajectory_id") or ev.get("trajectory_id") or current_tid)
            if ev_kind in {"tool_call", "action"}:
                step_idx += 1
                tcs, errs = _parse_actions_v2([ev], step_idx, tid)
                traj.steps.append(Step(step_id=step_idx, source="agent", trajectory_id=tid, tool_calls=tcs, errors=errs))
            elif ev_kind == "model_call" and isinstance(ev.get("metrics"), dict):
                m = ev["metrics"]
                step_idx += 1
                traj.steps.append(
                    Step(
                        step_id=step_idx,
                        source="agent",
                        trajectory_id=tid,
                        prompt_tokens=int(m.get("prompt_tokens", 0) or 0),
                        completion_tokens=int(m.get("completion_tokens", 0) or 0),
                        cached_tokens=int(m.get("cached_tokens", m.get("cache_read_input_tokens", 0)) or 0),
                        cost=float(m.get("cost", m.get("cost_usd", 0.0)) or 0.0),
                    )
                )
        elif rtype == "tool_call":
            # Minimal flat .atif-e.jsonl event fallback
            step_idx += 1
            tc = ToolCall(
                call_id=str(rec.get("tool_call_id") or f"evt_{step_idx}"),
                name=str(rec.get("function_name") or rec.get("name") or "unknown"),
                arguments=_parse_args(rec.get("arguments")),
                trajectory_id=current_tid,
            )
            traj.steps.append(Step(step_id=step_idx, source="agent", trajectory_id=current_tid, tool_calls=[tc]))
        elif "step_id" in rec or "actions" in rec or "tool_calls" in rec or "source" in rec:
            step_idx += 1
            tid = str(rec.get("trajectory_id") or current_tid)
            if tid not in seen_tids:
                seen_tids.append(tid)
            traj.steps.append(_step_from_dict(rec, step_idx, tid))

    traj.trajectory_ids = seen_tids
    return traj
