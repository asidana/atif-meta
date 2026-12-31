"""Offline converter: OpenInference / OTLP JSON span exports -> ATIF v2.0 (.atif.jsonl).

Reads local OpenInference span exports (flat JSON array, Phoenix ``{"data": [...]}``
or ``{"spans": [...]}``, OTLP ``{"resourceSpans": [...]}``, or NDJSON/JSONL) with
zero external dependencies so trace data never leaves your machine.

Works across any OpenInference-instrumented framework (LangGraph, CrewAI,
smolagents, AutoGen, LlamaIndex, Arize Phoenix, tracelint captures) with zero
framework version coupling.

IMPORTANT: Raises ``OpenInferenceSchemaError`` loudly if the input contains no
recognized spans, no ``openinference.span.kind`` attributes, a ``TOOL`` span
without a tool name, or multiple ``trace_id`` values without ``--trace-id`` or
``--out-dir``.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import __version__

_VALID_SPAN_KINDS = {
    "LLM",
    "TOOL",
    "AGENT",
    "CHAIN",
    "RETRIEVER",
    "RERANKER",
    "EMBEDDING",
    "GUARDRAIL",
    "EVALUATOR",
    "PROMPT",
    "DECISION",
    "UNKNOWN",
}
_TOOL_CALL_ID_KEYS = (
    "tool.call_id",
    "tool_call.id",
    "llm.tool_call.id",
    "gen_ai.tool.call.id",
)
_LLM_TOOL_RE = re.compile(
    r"^llm\.output_messages\.(\d+)\.message\.tool_calls\.(\d+)\.tool_call\.(id|function\.name|function\.arguments)$"
)
_LLM_OUTPUT_CONTENT_RE = re.compile(r"^llm\.output_messages\.(\d+)\.message\.content$")
_LLM_INPUT_CONTENT_RE = re.compile(r"^llm\.input_messages\.(\d+)\.message\.(role|content)$")


class OpenInferenceSchemaError(ValueError):
    """Raised when an OpenInference export cannot be converted safely."""


@dataclass
class OpenInferenceSummary:
    input_path: str
    traces: dict[str, Path] = field(default_factory=dict)
    spans_seen: int = 0
    steps_written: int = 0
    actions_extracted: int = 0
    subagents_detected: int = 0
    llm_spans_with_metrics: int = 0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "input": self.input_path,
            "traces": {tid: str(p) for tid, p in self.traces.items()},
            "spans_seen": self.spans_seen,
            "steps_written": self.steps_written,
            "actions_extracted": self.actions_extracted,
            "subagents_detected": self.subagents_detected,
            "llm_spans_with_metrics": self.llm_spans_with_metrics,
            "warnings": self.warnings,
        }


@dataclass
class _NormSpan:
    index: int
    trace_id: str
    span_id: str
    parent_id: str
    name: str
    span_kind: str
    start_ns: int
    timestamp: str
    attrs: dict[str, Any]
    is_error: bool
    error_message: str


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._-")
    return cleaned[:96] or "trace"


def _decode_otlp_value(val: Any) -> Any:
    if not isinstance(val, dict):
        return val
    if "stringValue" in val:
        return val["stringValue"]
    if "intValue" in val:
        try:
            return int(val["intValue"])
        except (TypeError, ValueError):
            return val["intValue"]
    if "doubleValue" in val:
        try:
            return float(val["doubleValue"])
        except (TypeError, ValueError):
            return val["doubleValue"]
    if "boolValue" in val:
        return bool(val["boolValue"])
    if "arrayValue" in val and isinstance(val["arrayValue"], dict):
        return [_decode_otlp_value(x) for x in (val["arrayValue"].get("values") or [])]
    if "kvlistValue" in val and isinstance(val["kvlistValue"], dict):
        out: dict[str, Any] = {}
        for kv in val["kvlistValue"].get("values") or []:
            if isinstance(kv, dict) and "key" in kv:
                out[str(kv["key"])] = _decode_otlp_value(kv.get("value"))
        return out
    return val


def _flatten_dict(obj: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in obj.items():
        key = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict) and key not in {"tool.parameters", "llm.invocation_parameters"}:
            out.update(_flatten_dict(v, key))
        else:
            out[key] = v
    return out


def _normalize_attrs(raw: Any) -> dict[str, Any]:
    if isinstance(raw, list):
        decoded: dict[str, Any] = {}
        for item in raw:
            if isinstance(item, dict) and "key" in item:
                decoded[str(item["key"])] = _decode_otlp_value(item.get("value"))
        return _flatten_dict(decoded)
    if isinstance(raw, dict):
        return _flatten_dict(raw)
    return {}


def _parse_json_obj(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return {}
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed
            return {"value": parsed}
        except json.JSONDecodeError:
            return {"_raw": stripped}
    return {}


def _parse_time(span: dict[str, Any], fallback_idx: int) -> tuple[int, str]:
    for key in ("start_time_unix_nano", "startTimeUnixNano", "start_time_ns"):
        raw = span.get(key)
        if raw is not None and raw != "":
            try:
                ns = int(raw)
                ts = datetime.fromtimestamp(ns / 1_000_000_000, tz=timezone.utc).isoformat()
                return ns, ts
            except (TypeError, ValueError, OSError):
                pass
    for key in ("start_time", "startTime", "timestamp"):
        raw = span.get(key)
        if isinstance(raw, str) and raw.strip():
            s = raw.strip()
            try:
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return int(dt.timestamp() * 1_000_000_000), dt.isoformat()
            except ValueError:
                return fallback_idx, s
    return fallback_idx, ""


def _extract_error(span: dict[str, Any], attrs: dict[str, Any]) -> tuple[bool, str]:
    status = span.get("status")
    status_code = ""
    status_msg = ""
    if isinstance(status, dict):
        raw_code = status.get("code", "")
        status_code = str(raw_code).upper()
        status_msg = str(status.get("message") or "")
    elif isinstance(status, (str, int)):
        status_code = str(status).upper()
    if not status_code:
        status_code = str(span.get("status_code") or "").upper()
    if not status_msg:
        status_msg = str(span.get("status_message") or "")

    exc_msg = str(attrs.get("exception.message") or "")
    events = span.get("events") or []
    if not exc_msg and isinstance(events, list):
        for ev in events:
            if not isinstance(ev, dict):
                continue
            ev_attrs = _normalize_attrs(ev.get("attributes"))
            if ev_attrs.get("exception.message"):
                exc_msg = str(ev_attrs["exception.message"])
                break
            if str(ev.get("name") or "").lower() == "exception" and not status_msg:
                status_msg = str(ev_attrs.get("exception.type") or "exception")

    is_err = status_code in {"ERROR", "STATUS_CODE_ERROR", "2"} or bool(exc_msg)
    msg = (exc_msg or status_msg or "span_error")[:200] if is_err else ""
    return is_err, msg


def _extract_raw_spans(doc: Any) -> list[dict[str, Any]]:
    if isinstance(doc, list):
        return [s for s in doc if isinstance(s, dict)]
    if not isinstance(doc, dict):
        return []

    # OTLP ExportTraceServiceRequest JSON (camelCase or snake_case)
    resource_spans = doc.get("resourceSpans") or doc.get("resource_spans")
    if isinstance(resource_spans, list):
        spans: list[dict[str, Any]] = []
        for rs in resource_spans:
            if not isinstance(rs, dict):
                continue
            scope_spans = rs.get("scopeSpans") or rs.get("scope_spans") or rs.get("instrumentationLibrarySpans") or []
            for ss in scope_spans:
                if not isinstance(ss, dict):
                    continue
                for sp in ss.get("spans") or []:
                    if isinstance(sp, dict):
                        spans.append(sp)
        return spans

    for key in ("spans", "data"):
        if isinstance(doc.get(key), list):
            return [s for s in doc[key] if isinstance(s, dict)]

    # Single span object fallback
    if any(k in doc for k in ("attributes", "span_id", "spanId", "trace_id", "traceId")):
        return [doc]
    return []


def _load_spans(src: Path) -> list[_NormSpan]:
    text = src.read_text(encoding="utf-8").strip()
    if not text:
        raise OpenInferenceSchemaError(f"Input file {src} is empty.")

    raw_spans: list[dict[str, Any]] = []
    if text[0] in "[{":
        try:
            doc = json.loads(text)
            raw_spans = _extract_raw_spans(doc)
        except json.JSONDecodeError:
            # Fall back to NDJSON below
            raw_spans = []
    if not raw_spans:
        for line_no, line in enumerate(text.splitlines(), start=1):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                raise OpenInferenceSchemaError(f"Line {line_no}: invalid JSON ({exc}).") from exc
            extracted = _extract_raw_spans(rec)
            if not extracted:
                raise OpenInferenceSchemaError(
                    f"Line {line_no}: not a recognized OpenInference/OTLP span record."
                )
            raw_spans.extend(extracted)

    if not raw_spans:
        raise OpenInferenceSchemaError(
            f"No OpenInference/OTLP spans found in {src}. Expected a span list, "
            '{"spans": [...]}, {"data": [...]}, {"resourceSpans": [...]}, or NDJSON spans.'
        )

    norm: list[_NormSpan] = []
    recognized_kinds = 0
    for idx, sp in enumerate(raw_spans, start=1):
        ctx = sp.get("context") if isinstance(sp.get("context"), dict) else {}
        trace_id = str(
            sp.get("trace_id")
            or sp.get("traceId")
            or ctx.get("trace_id")
            or ctx.get("traceId")
            or ""
        ).strip()
        if not trace_id:
            raise OpenInferenceSchemaError(
                f"Span #{idx} ({sp.get('name')!r}): missing trace_id / traceId / context.trace_id."
            )
        span_id = str(
            sp.get("span_id")
            or sp.get("spanId")
            or ctx.get("span_id")
            or ctx.get("spanId")
            or f"span_{idx}"
        ).strip()
        parent_id = str(
            sp.get("parent_id")
            or sp.get("parentId")
            or sp.get("parent_span_id")
            or sp.get("parentSpanId")
            or ""
        ).strip()
        attrs = _normalize_attrs(sp.get("attributes"))
        raw_kind = str(attrs.get("openinference.span.kind") or sp.get("span_kind") or "").strip().upper()
        if raw_kind in _VALID_SPAN_KINDS:
            recognized_kinds += 1
        elif raw_kind:
            raw_kind = "UNKNOWN"
        else:
            raw_kind = "UNKNOWN"

        start_ns, timestamp = _parse_time(sp, idx)
        is_error, error_msg = _extract_error(sp, attrs)
        norm.append(
            _NormSpan(
                index=idx,
                trace_id=trace_id,
                span_id=span_id,
                parent_id=parent_id,
                name=str(sp.get("name") or "").strip(),
                span_kind=raw_kind,
                start_ns=start_ns,
                timestamp=timestamp,
                attrs=attrs,
                is_error=is_error,
                error_message=error_msg,
            )
        )

    if recognized_kinds == 0:
        raise OpenInferenceSchemaError(
            f"Found {len(norm)} span(s) in {src}, but none carry a valid "
            "'openinference.span.kind' attribute (e.g. LLM, TOOL, AGENT, CHAIN)."
        )
    return norm


def _metric_int(attrs: dict[str, Any], keys: tuple[str, ...]) -> int | None:
    for key in keys:
        val = attrs.get(key)
        if val is not None and val != "":
            try:
                return int(val)
            except (TypeError, ValueError):
                continue
    return None


def _metric_float(attrs: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    for key in keys:
        val = attrs.get(key)
        if val is not None and val != "":
            try:
                return float(val)
            except (TypeError, ValueError):
                continue
    return None


def _extract_llm_tool_calls(attrs: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract tool calls proposed on an LLM span (indexed flat keys or list format)."""
    calls_by_key: dict[tuple[int, int], dict[str, Any]] = {}
    for k, v in attrs.items():
        m = _LLM_TOOL_RE.match(k)
        if not m:
            continue
        mi, ti, field_name = int(m.group(1)), int(m.group(2)), m.group(3)
        entry = calls_by_key.setdefault((mi, ti), {})
        if field_name == "id":
            entry["id"] = str(v)
        elif field_name == "function.name":
            entry["name"] = str(v)
        elif field_name == "function.arguments":
            entry["arguments"] = _parse_json_obj(v)

    if calls_by_key:
        out: list[dict[str, Any]] = []
        for _, entry in sorted(calls_by_key.items()):
            if entry.get("name"):
                out.append(entry)
        return out

    # List-of-dicts format (some exporters keep llm.output_messages unflattened)
    raw_msgs = attrs.get("llm.output_messages")
    if isinstance(raw_msgs, list):
        out = []
        for msg in raw_msgs:
            if not isinstance(msg, dict):
                continue
            body = msg.get("message") if isinstance(msg.get("message"), dict) else msg
            for tc in body.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                tc_inner = tc.get("tool_call") if isinstance(tc.get("tool_call"), dict) else tc
                fn = tc_inner.get("function") if isinstance(tc_inner.get("function"), dict) else {}
                name = str(fn.get("name") or tc_inner.get("name") or "").strip()
                if not name:
                    continue
                out.append(
                    {
                        "id": str(tc_inner.get("id") or ""),
                        "name": name,
                        "arguments": _parse_json_obj(fn.get("arguments") or tc_inner.get("arguments")),
                    }
                )
        return out
    return []


def _extract_llm_text(attrs: dict[str, Any]) -> str:
    out_val = attrs.get("output.value")
    if isinstance(out_val, str) and out_val.strip():
        return out_val.strip()
    contents: list[tuple[int, str]] = []
    for k, v in attrs.items():
        m = _LLM_OUTPUT_CONTENT_RE.match(k)
        if m and isinstance(v, str) and v.strip():
            contents.append((int(m.group(1)), v.strip()))
    if contents:
        contents.sort()
        return "\n".join(text for _, text in contents)
    return ""


def _extract_user_prompt(spans: list[_NormSpan]) -> str:
    # Prefer root AGENT/CHAIN input.value, then first LLM input message with role=user
    for sp in spans:
        if sp.span_kind in {"AGENT", "CHAIN"} and not sp.parent_id:
            val = sp.attrs.get("input.value")
            if isinstance(val, str) and val.strip():
                return val.strip()
    for sp in spans:
        if sp.span_kind != "LLM":
            continue
        msgs: dict[int, dict[str, str]] = {}
        for k, v in sp.attrs.items():
            m = _LLM_INPUT_CONTENT_RE.match(k)
            if m and isinstance(v, str):
                msgs.setdefault(int(m.group(1)), {})[m.group(2)] = v
        for _, entry in sorted(msgs.items()):
            if entry.get("role", "").lower() == "user" and entry.get("content", "").strip():
                return entry["content"].strip()
        val = sp.attrs.get("input.value")
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _extract_model_name(attrs: dict[str, Any]) -> str:
    if attrs.get("llm.model_name"):
        return str(attrs["llm.model_name"])
    inv = _parse_json_obj(attrs.get("llm.invocation_parameters"))
    for key in ("model_name", "model"):
        if inv.get(key):
            return str(inv[key])
    return ""


def _has_agent_ancestor(span: _NormSpan, by_id: dict[str, _NormSpan]) -> bool:
    seen: set[str] = {span.span_id}
    pid = span.parent_id
    while pid and pid not in seen:
        seen.add(pid)
        parent = by_id.get(pid)
        if parent is None:
            break
        if parent.span_kind == "AGENT":
            return True
        pid = parent.parent_id
    return False


def _convert_trace(
    trace_id: str,
    spans: list[_NormSpan],
) -> tuple[list[dict[str, Any]], int, int, int, list[str]]:
    ordered = sorted(spans, key=lambda s: (s.start_ns, s.index))
    by_id = {s.span_id: s for s in ordered}
    warnings: list[str] = []

    # Index executed TOOL spans by tool_call_id so we avoid double-counting LLM-proposed calls
    # while never collapsing legitimate duplicate calls that carry distinct call IDs.
    executed_tool_ids: dict[str, _NormSpan] = {}
    tool_spans_by_id: dict[str, dict[str, Any]] = {}
    for sp in ordered:
        if sp.span_kind != "TOOL":
            continue
        tname = str(sp.attrs.get("tool.name") or sp.name or "").strip()
        if not tname:
            raise OpenInferenceSchemaError(
                f"Trace {trace_id}, span {sp.span_id}: TOOL span missing both 'tool.name' and span 'name'."
            )
        call_id = ""
        for k in _TOOL_CALL_ID_KEYS:
            if sp.attrs.get(k):
                call_id = str(sp.attrs[k])
                break
        if call_id:
            executed_tool_ids[call_id] = sp
        raw_params = sp.attrs.get("tool.parameters")
        if raw_params is None:
            raw_params = sp.attrs.get("input.value")
        tool_spans_by_id[sp.span_id] = {
            "action_id": call_id or sp.span_id,
            "name": tname,
            "arguments": _parse_json_obj(raw_params),
        }

    # Backfill missing TOOL span arguments from matching LLM-proposed tool_call_id entries
    for sp in ordered:
        if sp.span_kind != "LLM":
            continue
        for tc in _extract_llm_tool_calls(sp.attrs):
            cid = str(tc.get("id") or "")
            if cid and cid in executed_tool_ids:
                tsp = executed_tool_ids[cid]
                if not tool_spans_by_id[tsp.span_id]["arguments"] and tc.get("arguments"):
                    tool_spans_by_id[tsp.span_id]["arguments"] = tc["arguments"]

    session_id = trace_id
    for sp in ordered:
        if sp.attrs.get("session.id"):
            session_id = str(sp.attrs["session.id"])
            break

    root_agent_name = "openinference-agent"
    for sp in ordered:
        if sp.span_kind == "AGENT" and not _has_agent_ancestor(sp, by_id) and sp.name:
            root_agent_name = sp.name
            break

    child_traj_ids = [
        f"subagent:{sp.span_id}"
        for sp in ordered
        if sp.span_kind == "AGENT" and _has_agent_ancestor(sp, by_id)
    ]
    create_time = ordered[0].timestamp if ordered and ordered[0].timestamp else ""
    traj_body: dict[str, Any] = {
        "agent": {"name": root_agent_name},
        "extensions": {"ai.openinference": {"trace_id": trace_id}},
    }
    if child_traj_ids:
        traj_body["child_trajectory_ids"] = child_traj_ids
    if create_time:
        traj_body["start_time"] = create_time

    records: list[dict[str, Any]] = [
        {
            "type": "meta",
            "meta": {
                "schema_version": "ATIF-v2.0",
                "document_type": "trajectories",
                **({"create_time": create_time} if create_time else {}),
                "extensions": {
                    "io.github.asidana.atif-meta": {
                        "source_format": "openinference",
                        "converter": f"atif-meta/{__version__}",
                    }
                },
            },
        },
        {
            "type": "session",
            "session_id": session_id,
            "session": {
                **({"start_time": create_time} if create_time else {}),
                "extensions": {"ai.openinference": {"trace_id": trace_id}},
            },
        },
        {
            "type": "trajectory",
            "session_id": session_id,
            "trajectory_id": "traj-main",
            "trajectory": traj_body,
        },
    ]

    step_id = 0
    actions_extracted = 0
    subagents_detected = 0
    llm_with_metrics = 0

    user_prompt = _extract_user_prompt(ordered)
    if user_prompt:
        step_id += 1
        user_step: dict[str, Any] = {
            "step_id": step_id,
            "source": "user",
            "content": [{"type": "text", "text": user_prompt}],
        }
        if ordered[0].timestamp:
            user_step["start_time"] = ordered[0].timestamp
        records.append({"type": "step", "session_id": session_id, "trajectory_id": "traj-main", "step": user_step})

    for sp in ordered:
        if sp.span_kind == "AGENT" and _has_agent_ancestor(sp, by_id):
            subagents_detected += 1
            step_id += 1
            sub_action: dict[str, Any] = {
                "action_id": sp.span_id,
                "type": "tool",
                "executor": "external",
                "name": sp.name or "subagent",
                "errored": sp.is_error,
                "canonical": {
                    "type": "subagent",
                    "subagent": {
                        "trajectory_id": f"subagent:{sp.span_id}",
                        "agent_name": sp.name or "subagent",
                    },
                },
            }
            if sp.is_error:
                sub_action["error"] = {"message": sp.error_message}
            sub_step: dict[str, Any] = {
                "step_id": step_id,
                "source": "agent",
                "content": [{"type": "text", "text": sp.name or "subagent"}],
                "actions": [sub_action],
                "extensions": {"ai.openinference": {"span_id": sp.span_id, "span_kind": "AGENT"}},
            }
            if sp.timestamp:
                sub_step["start_time"] = sp.timestamp
            records.append({"type": "step", "session_id": session_id, "trajectory_id": "traj-main", "step": sub_step})
            continue

        if sp.span_kind == "TOOL":
            info = tool_spans_by_id[sp.span_id]
            action: dict[str, Any] = {
                "action_id": info["action_id"],
                "type": "tool",
                "executor": "external",
                "name": info["name"],
                "arguments": info["arguments"],
                "errored": sp.is_error,
            }
            if sp.is_error:
                action["error"] = {"message": sp.error_message}
            out_val = sp.attrs.get("output.value")
            if out_val is not None:
                action["output"] = [{"type": "text", "text": str(out_val)}]
            step_id += 1
            actions_extracted += 1
            t_step: dict[str, Any] = {
                "step_id": step_id,
                "source": "agent",
                "actions": [action],
                "extensions": {"ai.openinference": {"span_id": sp.span_id, "span_kind": "TOOL"}},
            }
            if sp.timestamp:
                t_step["start_time"] = sp.timestamp
            records.append({"type": "step", "session_id": session_id, "trajectory_id": "traj-main", "step": t_step})
            continue

        if sp.span_kind == "LLM":
            unexecuted_calls: list[dict[str, Any]] = []
            for idx_tc, tc in enumerate(_extract_llm_tool_calls(sp.attrs), start=1):
                cid = str(tc.get("id") or "")
                if cid and cid in executed_tool_ids:
                    continue
                unexecuted_calls.append(
                    {
                        "action_id": cid or f"{sp.span_id}_tc_{idx_tc}",
                        "type": "tool",
                        "executor": "external",
                        "name": tc["name"],
                        "arguments": tc.get("arguments") or {},
                        "errored": sp.is_error,
                        **({"error": {"message": sp.error_message}} if sp.is_error else {}),
                    }
                )
                actions_extracted += 1

            metrics: dict[str, Any] = {}
            p_tok = _metric_int(sp.attrs, ("llm.token_count.prompt",))
            c_tok = _metric_int(sp.attrs, ("llm.token_count.completion",))
            cached_tok = _metric_int(
                sp.attrs,
                (
                    "llm.token_count.prompt_details.cache_read",
                    "llm.token_count.cached",
                ),
            )
            cost_total = _metric_float(sp.attrs, ("llm.cost.total",))
            if cost_total is None:
                cost_p = _metric_float(sp.attrs, ("llm.cost.prompt",))
                cost_c = _metric_float(sp.attrs, ("llm.cost.completion",))
                if cost_p is not None or cost_c is not None:
                    cost_total = (cost_p or 0.0) + (cost_c or 0.0)
            if p_tok is not None:
                metrics["input_tokens"] = p_tok
            if c_tok is not None:
                metrics["output_tokens"] = c_tok
            if cached_tok is not None:
                metrics["cache_read_tokens"] = cached_tok
            if cost_total is not None:
                metrics["cost_usd"] = round(cost_total, 8)
            if metrics:
                llm_with_metrics += 1

            msg_text = _extract_llm_text(sp.attrs)
            model_name = _extract_model_name(sp.attrs)
            step_id += 1
            l_step: dict[str, Any] = {
                "step_id": step_id,
                "source": "agent",
                "extensions": {"ai.openinference": {"span_id": sp.span_id, "span_kind": "LLM"}},
            }
            if msg_text:
                l_step["content"] = [{"type": "text", "text": msg_text}]
            if sp.timestamp:
                l_step["start_time"] = sp.timestamp
            if model_name:
                l_step["model"] = {"name": model_name}
            if unexecuted_calls:
                l_step["actions"] = unexecuted_calls
            elif sp.is_error:
                l_step["error"] = {"message": sp.error_message}
            if metrics:
                l_step["metrics"] = metrics
            records.append({"type": "step", "session_id": session_id, "trajectory_id": "traj-main", "step": l_step})

    if actions_extracted == 0:
        warnings.append(f"Trace {trace_id}: no TOOL spans or tool calls found.")
    if llm_with_metrics == 0:
        warnings.append(f"Trace {trace_id}: no LLM token/cost metrics found.")

    return records, actions_extracted, subagents_detected, llm_with_metrics, warnings


def convert_openinference_file(
    input_path: str | Path,
    *,
    out_path: str | Path | None = None,
    out_dir: str | Path | None = None,
    trace_id: str | None = None,
    force: bool = False,
) -> OpenInferenceSummary:
    """Convert a local OpenInference / OTLP JSON export into ATIF v2.0 `.atif.jsonl`.

    Raises ``OpenInferenceSchemaError`` loudly on missing/invalid span schemas
    and ``FileExistsError`` when refusing to overwrite existing output files
    without ``force=True``.
    """
    src = Path(input_path)
    spans = _load_spans(src)

    grouped: dict[str, list[_NormSpan]] = {}
    for sp in spans:
        grouped.setdefault(sp.trace_id, []).append(sp)

    if trace_id is not None:
        if trace_id not in grouped:
            raise OpenInferenceSchemaError(
                f"trace_id {trace_id!r} not found in {src}. Available: {sorted(grouped)}."
            )
        grouped = {trace_id: grouped[trace_id]}

    if len(grouped) > 1 and out_path is not None and out_dir is None:
        raise OpenInferenceSchemaError(
            f"Input contains {len(grouped)} traces ({sorted(grouped)}). "
            "Pass --trace-id <id> to select one or --out-dir <dir> to write one file per trace."
        )

    if out_path is None and out_dir is None:
        raise ValueError("Specify --out <file.atif.jsonl> or --out-dir <directory>.")

    # Pre-convert every trace atomically before writing any output files
    rendered: list[tuple[str, Path, str, int, int, int, int, list[str]]] = []
    seen_targets: set[Path] = set()
    for tid, trace_spans in grouped.items():
        records, n_actions, n_sub, n_metrics, warns = _convert_trace(tid, trace_spans)
        if out_dir is not None:
            dest = Path(out_dir) / f"{_sanitize_filename(tid)}.atif.jsonl"
        else:
            dest = Path(out_path)  # type: ignore[arg-type]
        if dest in seen_targets:
            raise OpenInferenceSchemaError(f"Sanitized output filename collision at {dest}.")
        seen_targets.add(dest)
        if dest.exists() and not force:
            raise FileExistsError(f"{dest} already exists (pass --force to overwrite).")
        content = "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n"
        rendered.append((tid, dest, content, len(records) - 2, n_actions, n_sub, n_metrics, warns))

    summary = OpenInferenceSummary(input_path=str(src), spans_seen=len(spans))
    for tid, dest, content, n_steps, n_actions, n_sub, n_metrics, warns in rendered:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        summary.traces[tid] = dest
        summary.steps_written += n_steps
        summary.actions_extracted += n_actions
        summary.subagents_detected += n_sub
        summary.llm_spans_with_metrics += n_metrics
        summary.warnings.extend(warns)

    return summary
