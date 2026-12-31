# OpenInference / OTLP Offline Converter

`atif-meta convert openinference` converts local **OpenInference / OpenTelemetry JSON** span exports into **`ATIF-v2.0` `.atif.jsonl`** with **zero external dependencies** — unlocking **LangGraph, CrewAI, smolagents, AutoGen, LlamaIndex, Arize Phoenix, and `tracelint` captures** with no framework version coupling.

> **Important:** All `.json` files in this folder are **SYNTHETIC** demo fixtures modeled on the official [OpenInference Semantic Conventions](https://github.com/Arize-ai/openinference). They are not captured from production customer traces.

## Supported Input Formats (Auto-Detected Offline)
- Flat span array: `[ { ... }, ... ]`
- Wrapped JSON: `{"spans": [...]}` or `{"data": [...]}` (Arize Phoenix export shape)
- OTLP JSON: `{"resourceSpans": [{"scopeSpans": [{"spans": [...]}]}]}` (typed `stringValue` / `intValue` / `doubleValue` attributes)
- NDJSON / JSONL: one span record per line

## Quickstart

```bash
# 1. Convert synthetic baseline, passing rephrase, and failing rephrase
atif-meta convert openinference examples/openinference/refund_baseline.json \
  --out /tmp/oi_base.atif.jsonl

atif-meta convert openinference examples/openinference/refund_rephrased_pass.json \
  --out /tmp/oi_pass.atif.jsonl

atif-meta convert openinference examples/openinference/refund_rephrased_fail.json \
  --out /tmp/oi_fail.atif.jsonl

# 2. Check passing rephrase (expected: PASS 9/10, 1 warn, exit 0)
atif-meta check /tmp/oi_base.atif.jsonl /tmp/oi_pass.atif.jsonl \
  --mutating-tool issue_refund --escalation-tool transfer_to_human_agent \
  --arg-key order_id --arg-key amount

# 3. Check failing rephrase (expected: FAIL, exit 1 — catches skipped verify_identity,
#    double issue_refund, ORD-BAD tool errors, retry loop, nested subagent fan-out,
#    unexpected transfer_to_human_agent, cost spike & cache collapse)
atif-meta check /tmp/oi_base.atif.jsonl /tmp/oi_fail.atif.jsonl \
  --mutating-tool issue_refund --escalation-tool transfer_to_human_agent \
  --arg-key order_id --arg-key amount

# 4. Split a multi-trace OTLP JSON export into one .atif.jsonl per trace_id
atif-meta convert openinference examples/openinference/otlp_multi_trace.json \
  --out-dir /tmp/oi_split
```

## Key Mapping & Safety Rules
- **No double-counting & no swallowed duplicates:** executed `TOOL` spans are kept as canonical actions; `LLM` span `tool_calls` are deduplicated **strictly by matching `tool_call_id`** (never by `(name, args)`), so duplicate side effects like two `issue_refund` calls are always preserved.
- **Subagent fan-out:** outermost `AGENT` span is the main agent; nested child `AGENT` spans emit `subagent_trajectory_ref` so `subagent-count-invariance` catches unexpected delegation.
- **Tokens, cache & cost:** maps `llm.token_count.prompt`, `llm.token_count.completion`, `llm.token_count.prompt_details.cache_read`, and `llm.cost.total` (or `prompt + completion` cost).
- **Errors:** detects `STATUS_CODE_ERROR`, `ERROR`, numeric OTLP status `2`, `exception.message`, and exception span events.
- **Fail-loud guards:** raises `OpenInferenceSchemaError` on empty/invalid JSON, missing `trace_id`, zero `openinference.span.kind` attributes, `TOOL` spans with no name, or multi-trace inputs passed to `--out` instead of `--out-dir` / `--trace-id`. Never overwrites existing files without `--force`.
