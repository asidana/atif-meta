"""Offline converter: CX Agent Studio (GECX) BigQuery export -> ATIF v2.0 (.atif.jsonl).

Reads local NDJSON or JSON exported from BigQuery with zero cloud dependencies
so customer conversation data never leaves your machine.

IMPORTANT: Exact nested field names inside ``messages``, ``tool_calls``,
``variables``, and trace spans can differ across CX Agent Studio API versions.
This converter maps documented turn-level fields and fails loudly with
``GecxSchemaError`` if required structure or tool-call names cannot be
extracted (never silently dropping tool calls). Use ``field_map`` /
``--field-map`` to override any top-level or nested key.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import __version__

DEFAULT_GECX_FIELD_MAP: dict[str, str] = {
    # Top-level turn row fields
    "conversation_id": "conversation_id",
    "turn_index": "turn_index",
    "timestamp": "timestamp",
    "project_id": "project_id",
    "location": "location",
    "messages": "messages",
    "tool_calls": "tool_calls",
    "variables": "variables",
    "spans": "spans",
    # Nested tool_call fields (empty string = auto-check standard candidates)
    "tool_name": "",
    "tool_args": "",
    "tool_output": "",
    "tool_id": "",
    "tool_status": "",
    "tool_error": "",
    # Nested message fields (empty string = auto-check standard candidates)
    "message_role": "",
    "message_text": "",
}

_TOOL_NAME_CANDIDATES = ("function_name", "name", "tool_name", "tool", "action")
_TOOL_ARGS_CANDIDATES = ("arguments", "args", "input", "parameters", "request")
_TOOL_OUTPUT_CANDIDATES = ("output", "result", "response", "content")
_TOOL_ID_CANDIDATES = ("action_id", "tool_call_id", "call_id", "id")
_TOOL_STATUS_CANDIDATES = ("status", "state")
_TOOL_ERROR_CANDIDATES = ("error", "error_message", "failure")
_MSG_ROLE_CANDIDATES = ("role", "author", "speaker", "source")
_MSG_TEXT_CANDIDATES = ("text", "content", "message", "body")
_SPAN_FIELD_FALLBACKS = ("trace_spans", "telemetry")


class GecxSchemaError(ValueError):
    """Raised when a GECX export cannot be mapped safely without dropping data."""


@dataclass
class ConversionSummary:
    input_path: str
    conversations: dict[str, Path] = field(default_factory=dict)
    turns_converted: int = 0
    steps_written: int = 0
    actions_extracted: int = 0
    spans_seen: int = 0
    turns_with_metrics: int = 0
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "input": self.input_path,
            "conversations": {cid: str(p) for cid, p in self.conversations.items()},
            "turns_converted": self.turns_converted,
            "steps_written": self.steps_written,
            "actions_extracted": self.actions_extracted,
            "spans_seen": self.spans_seen,
            "turns_with_metrics": self.turns_with_metrics,
            "warnings": self.warnings,
        }


def _sanitize_filename(cid: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", cid).strip("._-")
    return cleaned[:96] or "conversation"


def _merge_field_map(overrides: dict[str, Any] | None) -> dict[str, str]:
    merged = dict(DEFAULT_GECX_FIELD_MAP)
    if not overrides:
        return merged
    for k, v in overrides.items():
        if k not in merged:
            raise GecxSchemaError(
                f"Unknown field_map key {k!r}. Valid keys: {sorted(merged)}."
            )
        if not isinstance(v, str):
            raise GecxSchemaError(f"field_map[{k!r}] must be a string, got {type(v).__name__}.")
        merged[k] = v.strip()
    return merged


def _pick(obj: dict[str, Any], explicit_key: str, candidates: tuple[str, ...]) -> Any:
    if explicit_key:
        return obj.get(explicit_key)
    for key in candidates:
        if key in obj and obj[key] is not None:
            return obj[key]
    return None


def _parse_json_if_str(value: Any, field_name: str, row_idx: int) -> Any:
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if not stripped:
        return None
    if stripped[0] in "[{":
        try:
            return json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise GecxSchemaError(
                f"Row {row_idx}: field {field_name!r} contains malformed JSON string ({exc})."
            ) from exc
    return value


def _load_raw_rows(path: Path, fmap: dict[str, str]) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise GecxSchemaError(f"Input file {path} is empty.")

    # Single JSON object (grouped conversation) or JSON array
    if text[0] in "[{":
        try:
            doc = json.loads(text)
            if isinstance(doc, list):
                if not all(isinstance(r, dict) for r in doc):
                    raise GecxSchemaError("JSON array export must contain objects (one per turn).")
                return doc
            if isinstance(doc, dict):
                if isinstance(doc.get("turns"), list):
                    cid = doc.get(fmap["conversation_id"]) or doc.get("conversation_id")
                    rows: list[dict[str, Any]] = []
                    for i, turn in enumerate(doc["turns"]):
                        if not isinstance(turn, dict):
                            raise GecxSchemaError(f"turns[{i}] must be a JSON object.")
                        row = dict(turn)
                        if fmap["conversation_id"] not in row and cid is not None:
                            row[fmap["conversation_id"]] = cid
                        if fmap["turn_index"] not in row:
                            row[fmap["turn_index"]] = i
                        for tk in ("project_id", "location"):
                            fk = fmap[tk]
                            if fk not in row and fk in doc:
                                row[fk] = doc[fk]
                        rows.append(row)
                    return rows
                # Single-turn JSON object
                return [doc]
        except json.JSONDecodeError:
            pass  # Fall through to NDJSON parsing

    rows = []
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            raise GecxSchemaError(f"Invalid JSON on line {lineno}: {exc}.") from exc
        if not isinstance(rec, dict):
            raise GecxSchemaError(f"Line {lineno}: expected JSON object per turn, got {type(rec).__name__}.")
        rows.append(rec)
    return rows


def _extract_tool_args(raw: Any, row_idx: int) -> dict[str, Any]:
    parsed = _parse_json_if_str(raw, "tool_calls.arguments", row_idx)
    if parsed is None:
        return {}
    if isinstance(parsed, dict):
        return parsed
    return {"_raw": parsed}


def _extract_actions(raw_calls: Any, fmap: dict[str, str], row_idx: int, turn_idx: int) -> list[dict[str, Any]]:
    parsed = _parse_json_if_str(raw_calls, fmap["tool_calls"], row_idx)
    if parsed is None:
        return []
    if not isinstance(parsed, list):
        raise GecxSchemaError(
            f"Row {row_idx}: field {fmap['tool_calls']!r} must be a list of tool calls (or JSON array string), "
            f"got {type(parsed).__name__}."
        )
    actions: list[dict[str, Any]] = []
    for idx, tc in enumerate(parsed, start=1):
        if not isinstance(tc, dict):
            raise GecxSchemaError(
                f"Row {row_idx}: {fmap['tool_calls']}[{idx - 1}] must be an object, got {type(tc).__name__}."
            )
        name = _pick(tc, fmap["tool_name"], _TOOL_NAME_CANDIDATES)
        if not name or not isinstance(name, str):
            hint = f"configured tool_name={fmap['tool_name']!r}" if fmap["tool_name"] else f"candidates={_TOOL_NAME_CANDIDATES}"
            raise GecxSchemaError(
                f"Row {row_idx}: cannot extract tool name from {fmap['tool_calls']}[{idx - 1}] "
                f"({hint}). Observed keys: {sorted(tc)}. Pass --field-map to map your schema without losing tool calls."
            )
        raw_args = _pick(tc, fmap["tool_args"], _TOOL_ARGS_CANDIDATES)
        output = _pick(tc, fmap["tool_output"], _TOOL_OUTPUT_CANDIDATES)
        call_id = _pick(tc, fmap["tool_id"], _TOOL_ID_CANDIDATES) or f"gecx_t{turn_idx}_a{idx}"
        status_raw = _pick(tc, fmap["tool_status"], _TOOL_STATUS_CANDIDATES)
        error_raw = _pick(tc, fmap["tool_error"], _TOOL_ERROR_CANDIDATES)
        status = str(status_raw).lower() if status_raw is not None else ("error" if error_raw else "ok")
        is_err = bool(error_raw or tc.get("is_error") or status in {"error", "failed", "failure"})
        action: dict[str, Any] = {
            "action_id": str(call_id),
            "type": "tool",
            "executor": "external",
            "name": name,
            "arguments": _extract_tool_args(raw_args, row_idx),
            "errored": is_err,
        }
        if output is not None:
            out_text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False)
            action["output"] = [{"type": "text", "text": out_text}]
        if is_err:
            if isinstance(error_raw, dict):
                err_msg = str(error_raw.get("message") or error_raw.get("code") or json.dumps(error_raw, ensure_ascii=False))
                err_obj: dict[str, Any] = {"message": err_msg[:500]}
                if error_raw.get("code") is not None:
                    err_obj["code"] = str(error_raw["code"])
                action["error"] = err_obj
            elif error_raw is not None:
                action["error"] = {"message": str(error_raw)[:500]}
            else:
                action["error"] = {"message": str(output or status)[:500]}
        actions.append(action)
    return actions


def _extract_messages(raw_msgs: Any, fmap: dict[str, str], row_idx: int) -> list[tuple[str, str]]:
    parsed = _parse_json_if_str(raw_msgs, fmap["messages"], row_idx)
    if parsed is None:
        return []
    if isinstance(parsed, str):
        return [("user", parsed)]
    if not isinstance(parsed, list):
        raise GecxSchemaError(
            f"Row {row_idx}: field {fmap['messages']!r} must be a list or string, got {type(parsed).__name__}."
        )
    out: list[tuple[str, str]] = []
    for idx, item in enumerate(parsed):
        if isinstance(item, str):
            out.append(("user" if idx == 0 else "agent", item))
            continue
        if not isinstance(item, dict):
            raise GecxSchemaError(
                f"Row {row_idx}: {fmap['messages']}[{idx}] must be an object or string, got {type(item).__name__}."
            )
        role_raw = str(_pick(item, fmap["message_role"], _MSG_ROLE_CANDIDATES) or "").lower()
        source = "user" if role_raw in {"user", "human", "customer", "caller", "end_user"} else "agent"
        text_raw = _pick(item, fmap["message_text"], _MSG_TEXT_CANDIDATES)
        if isinstance(text_raw, list):
            # Support content-part lists like [{"text": "..."}]
            parts = [str(p.get("text", "")) for p in text_raw if isinstance(p, dict) and p.get("text") is not None]
            text = " ".join(parts)
        elif text_raw is None:
            text = ""
        else:
            text = str(text_raw)
        out.append((source, text))
    return out


def _extract_spans_and_metrics(row: dict[str, Any], fmap: dict[str, str], row_idx: int) -> tuple[int, dict[str, Any]]:
    raw_spans = row.get(fmap["spans"])
    spans_key = fmap["spans"]
    if raw_spans is None and fmap["spans"] == DEFAULT_GECX_FIELD_MAP["spans"]:
        for fb in _SPAN_FIELD_FALLBACKS:
            if row.get(fb) is not None:
                raw_spans = row.get(fb)
                spans_key = fb
                break
    parsed = _parse_json_if_str(raw_spans, spans_key, row_idx)
    items: list[dict[str, Any]] = []
    if isinstance(parsed, list):
        items = [x for x in parsed if isinstance(x, dict)]
    elif isinstance(parsed, dict):
        items = [parsed]

    prompt_tokens = 0
    completion_tokens = 0
    cached_tokens = 0
    cost_usd = 0.0
    saw_metric = False

    def _accumulate(d: dict[str, Any]) -> None:
        nonlocal prompt_tokens, completion_tokens, cached_tokens, cost_usd, saw_metric
        pt = d.get("prompt_tokens", d.get("input_tokens"))
        ct = d.get("completion_tokens", d.get("output_tokens"))
        cc = d.get("cached_tokens", d.get("cache_read_input_tokens", d.get("cached_input_tokens")))
        co = d.get("cost_usd", d.get("cost"))
        if any(x is not None for x in (pt, ct, cc, co)):
            saw_metric = True
        if pt is not None:
            prompt_tokens += int(pt)
        if ct is not None:
            completion_tokens += int(ct)
        if cc is not None:
            cached_tokens += int(cc)
        if co is not None:
            cost_usd += float(co)

    for sp in items:
        _accumulate(sp)
        for nested_key in ("metrics", "usage", "token_usage"):
            if isinstance(sp.get(nested_key), dict):
                _accumulate(sp[nested_key])

    # Also support turn-level metrics dict if explicitly present
    if isinstance(row.get("metrics"), dict):
        _accumulate(row["metrics"])

    metrics: dict[str, Any] = {}
    if saw_metric:
        metrics = {
            "input_tokens": prompt_tokens,
            "output_tokens": completion_tokens,
            "cache_read_tokens": cached_tokens,
            "cost_usd": round(cost_usd, 6),
        }
    return len(items), metrics


def _has_any_turn_payload(row: dict[str, Any], fmap: dict[str, str]) -> bool:
    for key in (fmap["messages"], fmap["tool_calls"], fmap["variables"], fmap["spans"], "metrics"):
        if key in row and row[key] is not None:
            return True
    if fmap["spans"] == DEFAULT_GECX_FIELD_MAP["spans"]:
        for fb in _SPAN_FIELD_FALLBACKS:
            if fb in row and row[fb] is not None:
                return True
    return False


def _convert_group(
    cid: str,
    group_rows: list[tuple[int, dict[str, Any]]],
    fmap: dict[str, str],
) -> tuple[list[dict[str, Any]], int, int, int]:
    """Convert one conversation's turn rows into ATIF v2.0 AtifRecord dicts."""
    # Sort deterministically by turn_index
    sorted_rows: list[tuple[int, int, dict[str, Any]]] = []
    for row_idx, row in group_rows:
        ti_raw = row.get(fmap["turn_index"])
        if ti_raw is None:
            raise GecxSchemaError(
                f"Row {row_idx} (conversation {cid!r}): missing required turn index field "
                f"{fmap['turn_index']!r}. Observed keys: {sorted(row)}. Pass --field-map to override."
            )
        try:
            ti = int(ti_raw)
        except (TypeError, ValueError) as exc:
            raise GecxSchemaError(
                f"Row {row_idx}: {fmap['turn_index']!r} must be an integer, got {ti_raw!r}."
            ) from exc
        sorted_rows.append((ti, row_idx, row))
    sorted_rows.sort(key=lambda x: (x[0], x[1]))

    first = sorted_rows[0][2]
    create_time = str(first.get(fmap["timestamp"]) or "")
    session_meta: dict[str, Any] = {}
    session_ext: dict[str, Any] = {}
    if first.get(fmap["project_id"]):
        session_ext["project_id"] = str(first[fmap["project_id"]])
    if first.get(fmap["location"]):
        session_ext["location"] = str(first[fmap["location"]])
    if create_time:
        session_meta["start_time"] = create_time
    if session_ext:
        session_meta["extensions"] = {"com.google.cloud.cx-agent-studio": session_ext}

    records: list[dict[str, Any]] = [
        {
            "type": "meta",
            "meta": {
                "schema_version": "ATIF-v2.0",
                "document_type": "trajectories",
                **({"create_time": create_time} if create_time else {}),
                "extensions": {
                    "io.github.asidana.atif-meta": {
                        "source_format": "gecx-bq-export",
                        "converter": f"atif-meta/{__version__}",
                    }
                },
            },
        },
        {
            "type": "session",
            "session_id": cid,
            "session": session_meta,
        },
        {
            "type": "trajectory",
            "session_id": cid,
            "trajectory_id": "traj-main",
            "trajectory": {
                "agent": {"name": "gecx-agent"},
                "extensions": {"com.google.cloud.cx-agent-studio": {"source": "cx-agent-studio-bq-export"}},
            },
        },
    ]

    step_id = 0
    total_actions = 0
    total_spans = 0
    turns_with_metrics = 0

    for turn_idx, row_idx, row in sorted_rows:
        ts = row.get(fmap["timestamp"])
        msgs = _extract_messages(row.get(fmap["messages"]), fmap, row_idx)
        actions = _extract_actions(row.get(fmap["tool_calls"]), fmap, row_idx, turn_idx)
        variables = _parse_json_if_str(row.get(fmap["variables"]), fmap["variables"], row_idx)
        spans_count, metrics = _extract_spans_and_metrics(row, fmap, row_idx)

        total_actions += len(actions)
        total_spans += spans_count
        if metrics:
            turns_with_metrics += 1

        user_msgs = [t for role, t in msgs if role == "user"]
        agent_msgs = [t for role, t in msgs if role == "agent"]

        ext: dict[str, Any] = {"com.google.cloud.cx-agent-studio": {"turn_index": turn_idx}}
        if variables is not None:
            ext["com.google.cloud.cx-agent-studio"]["variables"] = variables
        if spans_count:
            ext["com.google.cloud.cx-agent-studio"]["spans_count"] = spans_count

        # Emit user message step(s) first, then agent step carrying actions/metrics
        for u_text in user_msgs:
            step_id += 1
            step_obj: dict[str, Any] = {
                "step_id": step_id,
                "source": "user",
                "content": [{"type": "text", "text": u_text}],
                "extensions": {"com.google.cloud.cx-agent-studio": {"turn_index": turn_idx}},
            }
            if ts:
                step_obj["start_time"] = str(ts)
            records.append({"type": "step", "session_id": cid, "trajectory_id": "traj-main", "step": step_obj})

        if agent_msgs or actions or metrics or (not user_msgs and variables is not None):
            step_id += 1
            agent_step: dict[str, Any] = {
                "step_id": step_id,
                "source": "agent",
                "extensions": ext,
            }
            if agent_msgs:
                agent_step["content"] = [{"type": "text", "text": "\n".join(agent_msgs)}]
            if ts:
                agent_step["start_time"] = str(ts)
            if actions:
                agent_step["actions"] = actions
            if metrics:
                agent_step["metrics"] = metrics
            records.append({"type": "step", "session_id": cid, "trajectory_id": "traj-main", "step": agent_step})
        elif not user_msgs:
            # Empty payload turn with timestamp/spans only — keep trace continuity
            step_id += 1
            records.append({
                "type": "step",
                "session_id": cid,
                "trajectory_id": "traj-main",
                "step": {
                    "step_id": step_id,
                    "source": "agent",
                    "extensions": ext,
                    **({"start_time": str(ts)} if ts else {}),
                },
            })

    return records, total_actions, total_spans, turns_with_metrics


def convert_gecx_file(
    input_path: str | Path,
    *,
    out_path: str | Path | None = None,
    out_dir: str | Path | None = None,
    conversation_id: str | None = None,
    field_map_path: str | Path | None = None,
    field_map_overrides: dict[str, Any] | None = None,
    force: bool = False,
) -> ConversionSummary:
    """Convert a local GECX / CX Agent Studio BigQuery export into ATIF v2.0 `.atif.jsonl`.

    Raises ``GecxSchemaError`` loudly when expected columns or nested tool-call
    names are missing, and ``FileExistsError`` when refusing to overwrite an
    existing output file without ``force=True``.
    """
    src = Path(input_path)
    overrides: dict[str, Any] = {}
    if field_map_path:
        loaded = json.loads(Path(field_map_path).read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise GecxSchemaError("--field-map file must contain a JSON object.")
        overrides.update(loaded)
    if field_map_overrides:
        overrides.update(field_map_overrides)
    fmap = _merge_field_map(overrides)

    rows = _load_raw_rows(src, fmap)
    if not rows:
        raise GecxSchemaError(f"No turn rows found in {src}.")

    # Fail loudly if none of the rows carry any recognized turn payload columns
    if not any(_has_any_turn_payload(r, fmap) for r in rows):
        observed = sorted({k for r in rows for k in r.keys()})
        raise GecxSchemaError(
            f"No recognized GECX turn fields found ({fmap['messages']!r}, {fmap['tool_calls']!r}, "
            f"{fmap['variables']!r}, {fmap['spans']!r}). Observed columns: {observed}. "
            "Pass --field-map to match your BigQuery export schema."
        )

    grouped: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for idx, row in enumerate(rows, start=1):
        cid_raw = row.get(fmap["conversation_id"])
        if not cid_raw:
            raise GecxSchemaError(
                f"Row {idx}: missing required field {fmap['conversation_id']!r}. "
                f"Observed keys: {sorted(row)}. Pass --field-map to override."
            )
        grouped.setdefault(str(cid_raw), []).append((idx, row))

    if conversation_id is not None:
        if conversation_id not in grouped:
            raise GecxSchemaError(
                f"Conversation {conversation_id!r} not found. Available: {sorted(grouped)}."
            )
        grouped = {conversation_id: grouped[conversation_id]}

    if len(grouped) > 1 and not out_dir:
        raise GecxSchemaError(
            f"Input contains {len(grouped)} conversations ({sorted(grouped)}). "
            "Specify --conversation-id <id> with --out, or use --out-dir to write one .atif.jsonl per conversation."
        )

    if out_path and out_dir:
        raise ValueError("Specify either --out or --out-dir, not both.")
    if not out_path and not out_dir:
        raise ValueError("Specify --out <file.atif.jsonl> or --out-dir <dir>.")

    # Pre-convert all groups BEFORE writing any file so errors fail atomically
    converted: dict[str, tuple[list[dict[str, Any]], int, int, int, int]] = {}
    for cid, g_rows in grouped.items():
        recs, n_act, n_sp, n_met = _convert_group(cid, g_rows, fmap)
        converted[cid] = (recs, len(g_rows), n_act, n_sp, n_met)

    # Determine destination paths and enforce no-overwrite guard
    targets: dict[str, Path] = {}
    if out_path:
        cid = next(iter(converted))
        dest = Path(out_path)
        targets[cid] = dest
    else:
        assert out_dir is not None
        ddir = Path(out_dir)
        seen_names: set[str] = set()
        for cid in sorted(converted):
            stem = _sanitize_filename(cid)
            fname = f"{stem}.atif.jsonl"
            suffix = 2
            while fname in seen_names:
                fname = f"{stem}_{suffix}.atif.jsonl"
                suffix += 1
            seen_names.add(fname)
            targets[cid] = ddir / fname

    for dest in targets.values():
        if dest.exists() and not force:
            raise FileExistsError(f"{dest} already exists (pass --force to overwrite).")

    # Write outputs
    summary = ConversionSummary(input_path=str(src))
    for cid, dest in targets.items():
        recs, n_turns, n_act, n_sp, n_met = converted[cid]
        dest.parent.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in recs) + "\n"
        dest.write_text(payload, encoding="utf-8")
        summary.conversations[cid] = dest
        summary.turns_converted += n_turns
        summary.steps_written += sum(1 for r in recs if r.get("type") == "step")
        summary.actions_extracted += n_act
        summary.spans_seen += n_sp
        summary.turns_with_metrics += n_met

    if summary.turns_with_metrics == 0:
        summary.warnings.append(
            "No token/cost metrics found in spans/telemetry; cost-and-cache-regression checks will be skipped until mapped."
        )
    if summary.actions_extracted == 0:
        summary.warnings.append(
            "Zero tool calls extracted — confirm your BigQuery export includes tool_calls or pass --field-map."
        )
    return summary
