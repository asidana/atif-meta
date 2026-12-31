"""Parser for ATIF v2.0 (.atif.jsonl / .atif-e.jsonl), ATIF v1.x, and wrapped JSON."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class TrajectoryParseError(ValueError):
    """Raised when an input file is missing, empty, invalid JSON, or not an ATIF trajectory."""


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
    final_prompt_tokens: int = 0
    final_completion_tokens: int = 0
    final_cached_tokens: int = 0
    final_cost: float = 0.0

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
        total = sum(s.prompt_tokens for s in self.steps)
        return total if total > 0 else self.final_prompt_tokens

    @property
    def total_completion_tokens(self) -> int:
        total = sum(s.completion_tokens for s in self.steps)
        return total if total > 0 else self.final_completion_tokens

    @property
    def total_cached_tokens(self) -> int:
        total = sum(s.cached_tokens for s in self.steps)
        return total if total > 0 else self.final_cached_tokens

    @property
    def total_cost(self) -> float:
        total = sum(s.cost for s in self.steps)
        return total if total > 0 else self.final_cost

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


def _metric_int(metrics: dict[str, Any], keys: tuple[str, ...]) -> int:
    for key in keys:
        val = metrics.get(key)
        if val is not None:
            return int(val or 0)
    return 0


def _metric_float(metrics: dict[str, Any], keys: tuple[str, ...]) -> float:
    for key in keys:
        val = metrics.get(key)
        if val is not None:
            return float(val or 0.0)
    return 0.0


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
        tool_result = extra.get("tool_result") if isinstance(extra.get("tool_result"), dict) else {}
        extra_meta = extra.get("metadata") if isinstance(extra.get("metadata"), dict) else {}
        status = str(item.get("status", extra.get("status", ""))).lower()
        otel_status = str(extra_meta.get("otel.status_code", "")).lower()
        is_err = bool(
            item.get("is_error")
            or extra.get("is_error")
            or tool_result.get("is_error")
            or status in {"error", "failed", "failure"}
            or otel_status == "error"
        )
        content = item.get("content", "")
        if is_err:
            errors.append(str(content)[:160] or status or otel_status or "tool_error")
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
    # Official ATIF v2.0 Trajectory.child_trajectory_ids
    traj_body = obj.get("trajectory") if isinstance(obj.get("trajectory"), dict) else obj
    child_ids = traj_body.get("child_trajectory_ids")
    if isinstance(child_ids, list):
        refs.extend(str(c) for c in child_ids if c)
    # Also inspect ATIF v1/v2 observation.results[].subagent_trajectory_ref
    obs = obj.get("observation")
    if isinstance(obs, dict) and isinstance(obs.get("results"), list):
        for r in obs["results"]:
            if isinstance(r, dict) and r.get("subagent_trajectory_ref"):
                refs.extend(_extract_subagent_refs(r))
    return refs


def _extract_content_text(obj: dict[str, Any]) -> str:
    msg = obj.get("message")
    if isinstance(msg, str) and msg:
        return msg
    parts = obj.get("content")
    if isinstance(parts, str):
        return parts
    if isinstance(parts, list):
        texts: list[str] = []
        for part in parts:
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                texts.append(part["text"])
            elif isinstance(part, str):
                texts.append(part)
        return "\n".join(texts)
    return ""


def _parse_actions_v2(raw_actions: Any, fallback_id: int, traj_id: str) -> tuple[list[ToolCall], list[str], list[str]]:
    """Parse ATIF v2.0 colocated Step.actions[] records."""
    tcs: list[ToolCall] = []
    errors: list[str] = []
    sub_refs: list[str] = []
    if not isinstance(raw_actions, list):
        return tcs, errors, sub_refs
    for idx, act in enumerate(raw_actions, start=1):
        if not isinstance(act, dict):
            continue
        call_id = str(act.get("action_id") or act.get("tool_call_id") or act.get("id") or f"act_{fallback_id}_{idx}")
        name = str(act.get("name") or act.get("function_name") or act.get("tool_name") or "unknown")
        canonical = ""
        can_obj = act.get("canonical")
        if isinstance(can_obj, dict):
            if can_obj.get("name"):
                canonical = str(can_obj["name"])
            else:
                ctype = str(can_obj.get("type") or "")
                # Keep real tool names when canonical is a generic wrapper like subagent/extension/mcp_tool
                if ctype and ctype not in {"subagent", "extension", "mcp_tool", "multi"}:
                    canonical = ctype
            sub_info = can_obj.get("subagent")
            if isinstance(sub_info, dict) and sub_info.get("trajectory_id"):
                sub_refs.append(str(sub_info["trajectory_id"]))
        elif isinstance(can_obj, str):
            canonical = can_obj
        args = _parse_args(
            act.get("arguments")
            or act.get("input")
            or (can_obj.get("arguments") if isinstance(can_obj, dict) else None)
        )
        status = str(act.get("status", "")).lower()
        err_obj = act.get("error")
        is_err = bool(act.get("errored") or act.get("is_error") or err_obj or status in {"error", "failed", "failure"})
        err_msg = ""
        if is_err:
            if isinstance(err_obj, dict):
                err_msg = str(err_obj.get("message") or err_obj.get("code") or err_obj.get("type") or "action_error")[:160]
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
    return tcs, errors, sub_refs


def _step_from_dict(obj: dict[str, Any], fallback_id: int, traj_id: str = "main") -> Step:
    effective_tid = str(obj.get("trajectory_id") or traj_id or "main")
    tcs: list[ToolCall] = []
    errors: list[str] = []
    sub_refs: list[str] = []

    # Prefer ATIF v2.0 colocated Step.actions[] when present
    if obj.get("actions"):
        tcs, errors, action_sub_refs = _parse_actions_v2(obj["actions"], fallback_id, effective_tid)
        sub_refs.extend(action_sub_refs)

    # Also support ATIF v1.x / hybrid Step.tool_calls[] + Step.observation.results[]
    raw_calls = obj.get("tool_calls") or []
    if isinstance(raw_calls, list):
        for idx, tc in enumerate(raw_calls, start=1):
            if not isinstance(tc, dict):
                continue
            name = str(tc.get("function_name") or tc.get("name") or "unknown")
            cid = str(tc.get("tool_call_id") or tc.get("id") or f"call_{fallback_id}_{idx}")
            tcs.append(ToolCall(call_id=cid, name=name, arguments=_parse_args(tc.get("arguments")), trajectory_id=effective_tid))

    # Official ATIF v2.0 Step.error
    step_err = obj.get("error")
    if isinstance(step_err, dict) and step_err:
        errors.append(str(step_err.get("message") or step_err.get("code") or "step_error")[:160])
    elif isinstance(step_err, str) and step_err:
        errors.append(step_err[:160])

    errors.extend(_extract_observation_errors(obj.get("observation")))
    sub_refs.extend(_extract_subagent_refs(obj))

    model_obj = obj.get("model")
    model_name = str(obj.get("model_name") or (model_obj.get("name") if isinstance(model_obj, dict) else "") or "")

    metrics = obj.get("metrics") if isinstance(obj.get("metrics"), dict) else {}
    return Step(
        step_id=int(obj.get("step_id", fallback_id)),
        source=str(obj.get("source", "agent")),
        trajectory_id=effective_tid,
        message=_extract_content_text(obj),
        model_name=model_name,
        tool_calls=tcs,
        errors=errors,
        subagent_refs=sub_refs,
        prompt_tokens=_metric_int(metrics, ("input_tokens", "prompt_tokens")),
        completion_tokens=_metric_int(metrics, ("output_tokens", "completion_tokens")),
        cached_tokens=_metric_int(
            metrics,
            ("cache_read_tokens", "cached_tokens", "cache_read_input_tokens", "cached_input_tokens"),
        ),
        cost=_metric_float(metrics, ("cost_usd", "cost")),
    )


def _inline_langgraph_subagent_map(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Index nested inline ``subagent_trajectories`` by trajectory_id."""
    found: dict[str, dict[str, Any]] = {}
    for sub in doc.get("subagent_trajectories") or []:
        if not isinstance(sub, dict):
            continue
        tid = sub.get("trajectory_id")
        if tid:
            found[str(tid)] = sub
        found.update(_inline_langgraph_subagent_map(sub))
    return found


def _is_framework_container_call(tc: dict[str, Any], obs_results: list[dict[str, Any]], inline_ids: set[str]) -> list[str]:
    """Return inline child trajectory IDs if ``tc`` is a LangGraph node wrapper span."""
    cid = str(tc.get("tool_call_id") or "")
    if not cid.startswith("subagent:"):
        return []
    extra = tc.get("extra") if isinstance(tc.get("extra"), dict) else {}
    meta = extra.get("metadata") if isinstance(extra.get("metadata"), dict) else {}
    ls_integration = str(meta.get("ls_integration") or "").lower()
    is_lg_frame = (
        ls_integration in {"langgraph", "langchain_create_agent"}
        or bool(meta.get("langgraph_node"))
        or bool(meta.get("langgraph_checkpoint_ns"))
    )
    if not is_lg_frame:
        return []
    child_ids: list[str] = []
    for res in obs_results:
        if str(res.get("source_call_id") or "") != cid:
            continue
        for ref in _extract_subagent_refs(res):
            if ref in inline_ids:
                child_ids.append(ref)
    return child_ids


def _collect_json_trajectory(
    doc: dict[str, Any],
    traj: Trajectory,
    inline_map: dict[str, dict[str, Any]],
    visited_inline: set[str],
    *,
    is_langgraph_node: bool = False,
) -> None:
    tid = str(doc.get("trajectory_id") or "main")
    if not is_langgraph_node and tid not in traj.trajectory_ids:
        traj.trajectory_ids.append(tid)
    traj.subagent_refs.extend(_extract_subagent_refs(doc))

    raw_steps = doc.get("steps") or []
    inline_ids = set(inline_map)
    expanded_here: list[str] = []
    for idx, s in enumerate(raw_steps, start=1):
        if not isinstance(s, dict):
            continue
        raw_calls = [tc for tc in (s.get("tool_calls") or []) if isinstance(tc, dict)]
        obs = s.get("observation") if isinstance(s.get("observation"), dict) else {}
        obs_results = [r for r in (obs.get("results") or []) if isinstance(r, dict)]

        wrapped_children: list[str] = []
        kept_calls: list[dict[str, Any]] = []
        for tc in raw_calls:
            cids = _is_framework_container_call(tc, obs_results, inline_ids)
            if cids:
                wrapped_children.extend(cids)
            else:
                kept_calls.append(tc)

        if wrapped_children and not kept_calls and not s.get("actions") and not s.get("message") and not s.get("metrics"):
            # Skip synthetic LangGraph container wrapper step and inline its child trajectory in order.
            for cid in wrapped_children:
                if cid not in visited_inline:
                    visited_inline.add(cid)
                    expanded_here.append(cid)
                    _collect_json_trajectory(inline_map[cid], traj, inline_map, visited_inline, is_langgraph_node=True)
            continue

        if wrapped_children:
            s_copy = dict(s)
            s_copy["tool_calls"] = kept_calls
            traj.steps.append(_step_from_dict(s_copy, len(traj.steps) + 1, tid))
            for cid in wrapped_children:
                if cid not in visited_inline:
                    visited_inline.add(cid)
                    expanded_here.append(cid)
                    _collect_json_trajectory(inline_map[cid], traj, inline_map, visited_inline, is_langgraph_node=True)
        else:
            step = _step_from_dict(s, len(traj.steps) + 1, tid)
            traj.steps.append(step)

    # Also walk any inline subagent_trajectories not already expanded via a LangGraph wrapper step.
    for sub in doc.get("subagent_trajectories") or []:
        if not isinstance(sub, dict):
            continue
        sub_tid = str(sub.get("trajectory_id") or "")
        if sub_tid and sub_tid in visited_inline:
            continue
        if sub_tid:
            visited_inline.add(sub_tid)
        _collect_json_trajectory(sub, traj, inline_map, visited_inline, is_langgraph_node=False)


def load_trajectory(path: str | Path) -> Trajectory:
    """Load an ATIF v2.0 .atif.jsonl / .atif-e.jsonl, ATIF v1.x, or wrapped JSON file.

    Raises ``TrajectoryParseError`` on missing files, empty input, invalid JSON,
    unrecognized schemas, or trajectories containing zero steps.
    """
    p = Path(path)
    if not p.exists():
        raise TrajectoryParseError(f"Trajectory file not found: {p}")
    try:
        text = p.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise TrajectoryParseError(f"Could not read trajectory file {p}: {exc}") from exc
    if not text:
        raise TrajectoryParseError(f"Trajectory file is empty: {p}")

    traj = Trajectory(path=str(p))

    # Handle single JSON object (e.g. ATIF v1.x monolithic JSON or {"steps": [...]})
    if text.startswith("{"):
        try:
            doc = json.loads(text)
        except json.JSONDecodeError:
            doc = None
        if isinstance(doc, dict):
            if isinstance(doc.get("steps"), list):
                traj.schema_version = str(doc.get("schema_version", "ATIF-wrapped"))
                inline_map = _inline_langgraph_subagent_map(doc)
                _collect_json_trajectory(doc, traj, inline_map, set())
                fm = doc.get("final_metrics") if isinstance(doc.get("final_metrics"), dict) else {}
                if fm:
                    traj.final_prompt_tokens = _metric_int(fm, ("total_prompt_tokens", "input_tokens", "prompt_tokens"))
                    traj.final_completion_tokens = _metric_int(fm, ("total_completion_tokens", "output_tokens", "completion_tokens"))
                    traj.final_cached_tokens = _metric_int(
                        fm,
                        ("total_cached_tokens", "cache_read_tokens", "cached_tokens", "cache_read_input_tokens", "cached_input_tokens"),
                    )
                    traj.final_cost = _metric_float(fm, ("total_cost_usd", "total_cost", "cost_usd", "cost"))
                if not traj.steps:
                    raise TrajectoryParseError(f"Trajectory {p} contains zero steps.")
                return traj
            # Single JSON object without "steps" — only continue if it looks like a single-line ATIF envelope record
            if doc.get("type") not in {"meta", "session", "trajectory", "step", "event", "tool_call"} and not any(
                k in doc for k in ("step_id", "actions", "tool_calls", "source")
            ):
                raise TrajectoryParseError(
                    f"Unrecognized JSON schema in {p}: expected ATIF JSON with 'steps' or ATIF v2.0 NDJSON records. "
                    f"Observed top-level keys: {sorted(doc)}."
                )

    # NDJSON (.atif.jsonl or .atif-e.jsonl AtifRecord envelope)
    step_idx = 0
    seen_tids: list[str] = []
    current_tid = "main"
    recognized_records = 0
    for line_no, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TrajectoryParseError(f"{p}:{line_no}: invalid JSON ({exc.msg}).") from exc
        if not isinstance(rec, dict):
            raise TrajectoryParseError(f"{p}:{line_no}: expected JSON object per line, got {type(rec).__name__}.")
        rtype = rec.get("type")
        if rtype == "meta":
            recognized_records += 1
            meta = rec.get("meta") if isinstance(rec.get("meta"), dict) else {}
            traj.schema_version = str(meta.get("schema_version", "ATIF-v2.0"))
        elif rtype == "session":
            recognized_records += 1
        elif rtype == "trajectory":
            recognized_records += 1
            tid = str(rec.get("trajectory_id") or (rec.get("trajectory") or {}).get("trajectory_id") or "main")
            current_tid = tid
            if tid not in seen_tids:
                seen_tids.append(tid)
            traj.subagent_refs.extend(_extract_subagent_refs(rec))
        elif rtype == "step":
            recognized_records += 1
            body = rec.get("step") if isinstance(rec.get("step"), dict) else rec
            tid = str(rec.get("trajectory_id") or body.get("trajectory_id") or current_tid)
            if tid not in seen_tids:
                seen_tids.append(tid)
            step_idx += 1
            traj.steps.append(_step_from_dict(body, step_idx, tid))
        elif rtype == "event" and isinstance(rec.get("event"), dict):
            recognized_records += 1
            # .atif-e.jsonl wrapped event record
            ev = rec["event"]
            ev_kind = str(ev.get("kind") or ev.get("event_type") or "")
            tid = str(rec.get("trajectory_id") or ev.get("trajectory_id") or current_tid)
            if ev_kind in {"tool_call", "action"}:
                step_idx += 1
                tcs, errs, sub_refs = _parse_actions_v2([ev], step_idx, tid)
                traj.steps.append(Step(step_id=step_idx, source="agent", trajectory_id=tid, tool_calls=tcs, errors=errs, subagent_refs=sub_refs))
            elif ev_kind == "model_call" and isinstance(ev.get("metrics"), dict):
                m = ev["metrics"]
                step_idx += 1
                traj.steps.append(
                    Step(
                        step_id=step_idx,
                        source="agent",
                        trajectory_id=tid,
                        prompt_tokens=_metric_int(m, ("input_tokens", "prompt_tokens")),
                        completion_tokens=_metric_int(m, ("output_tokens", "completion_tokens")),
                        cached_tokens=_metric_int(
                            m,
                            ("cache_read_tokens", "cached_tokens", "cache_read_input_tokens", "cached_input_tokens"),
                        ),
                        cost=_metric_float(m, ("cost_usd", "cost")),
                    )
                )
        elif rtype == "tool_call":
            recognized_records += 1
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
            recognized_records += 1
            step_idx += 1
            tid = str(rec.get("trajectory_id") or current_tid)
            if tid not in seen_tids:
                seen_tids.append(tid)
            traj.steps.append(_step_from_dict(rec, step_idx, tid))

    if recognized_records == 0:
        raise TrajectoryParseError(f"Unrecognized trajectory format in {p}: no ATIF records found.")
    if not traj.steps:
        raise TrajectoryParseError(f"Trajectory {p} contains zero steps.")

    traj.trajectory_ids = seen_tids
    return traj
