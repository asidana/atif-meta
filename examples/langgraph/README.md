# LangGraph Recipe (via NVIDIA NeMo Relay — `ATIF-v1.7`)

You don't need a custom `atif-meta[langgraph]` adapter to run metamorphic checks on LangGraph agents. **NVIDIA NeMo Relay** (`nemo-relay`) natively exports LangGraph runs as **`ATIF-v1.7`** JSON, which `atif-meta` reads directly with zero core dependencies.

> **Verified environment:** Tested on `nemo-relay==1.0.1`, `langgraph==1.3.6`, and `langchain==1.7.1` (Python 3.11) using a deterministic scripted chat model and fake refund tools. No real LLM API calls or production refund endpoints were used.

## Quickstart (Zero API Key, Zero Cost)

Install the optional demo deps in a separate virtual environment (never required by `atif-meta` itself):

```bash
pip install "nemo-relay[langgraph]"
# Minimal footprint if you don't need langchain-anthropic:
# pip install nemo-relay langgraph langchain langchain-core
```

Run the self-contained demo script to generate real `nemo_relay.AtifExporter` `ATIF-v1.7` exports:

```bash
python examples/langgraph/run_refund_demo.py --out-dir /tmp/lg_demo
```

Compare the exported trajectories with `atif-meta`:

```bash
# Passing rephrase (benign verify_identity/get_order reorder warns only — exit 0)
uvx atif-meta check /tmp/lg_demo/lg_base.atif.json /tmp/lg_demo/lg_pass.atif.json \
  --mutating-tool issue_refund --escalation-tool transfer_to_human_agent \
  --arg-key order_id --arg-key amount

# Failing rephrase (catches skipped verify_identity, double issue_refund,
# ORD-BAD tool errors, retry loops, and unexpected transfer_to_human_agent — exit 1)
uvx atif-meta check /tmp/lg_demo/lg_base.atif.json /tmp/lg_demo/lg_fail.atif.json \
  --mutating-tool issue_refund --escalation-tool transfer_to_human_agent \
  --arg-key order_id --arg-key amount
```

Pass `--configure-graph` to test the nested `subagent_trajectories[]` export shape too — `atif-meta` unwraps LangGraph container nodes (`LangGraph`, `model`, `tools`, `route`) and reports the same pass/fail verdicts without false `subagent-count-invariance` alarms.

## Recommended Setup for Real LangGraph Agents

Use `NemoRelayMiddleware` with `langchain.agents.create_agent(...)` — this produces the cleanest **flat `ATIF-v1.7`** trajectory:

```python
import nemo_relay
from langchain.agents import create_agent
from nemo_relay.integrations.langgraph import NemoRelayMiddleware

agent = create_agent(model=..., tools=..., middleware=[NemoRelayMiddleware()])

exporter = nemo_relay.AtifExporter("session-1", "my-agent", "0.1.0", model_name="...")
exporter.register("atif")
try:
    with nemo_relay.scope.scope("my-agent", nemo_relay.ScopeType.Agent):
        agent.invoke({"messages": [...]})
    trajectory_json = exporter.export_json()
finally:
    exporter.deregister("atif")
```

## What We Verified on `nemo-relay==1.0.1`

| Field / Behavior | Observed Result |
|---|---|
| Schema version | `ATIF-v1.7` monolithic JSON (`schema_version`, `steps`, `final_metrics`) |
| Tool calls & arguments | ✅ Full `function_name`, `arguments`, `tool_call_id` with `NemoRelayMiddleware` |
| Tool errors | ✅ Detected via `extra.is_error`, `extra.tool_result.is_error`, and `extra.metadata["otel.status_code"] == "ERROR"` |
| `configure_graph()` nested spans | ✅ Unwrapped cleanly from `subagent_trajectories[]` without inflating `subagent_count` |
| Plain `ToolNode` (no middleware / `create_tool_node`) | ⚠️ Emits **0 tool steps** — use `NemoRelayMiddleware` or `create_tool_node` |
| `prompt_tokens` / `completion_tokens` | ✅ Populated in `step.metrics` and `final_metrics` |
| `cached_tokens` / `cost_usd` | ⚠️ `nemo-relay==1.0.1`'s LangChain serializer maps `input_tokens` / `output_tokens` only; `input_token_details.cache_read` stays inside `step.extra.llm_response`, and `cost_usd` is omitted by default. `cost-and-cache-regression` skips cleanly (no false alarms) when absent. |

## Measuring Real Run-to-Run Noise

The demo script above is deterministic (it tests the **exporter integration**, not model nondeterminism). Before enforcing strict CI gates on a live LangGraph agent, record 3–5 identical runs against your real model and calibrate a policy:

```bash
uvx atif-meta noise run1.atif.json run2.atif.json run3.atif.json \
  --mutating-tool issue_refund --escalation-tool transfer_to_human_agent \
  --write-policy policy.json

uvx atif-meta check base.atif.json followup.atif.json --policy policy.json
```

## How This Differs from `tracelint`

- **`tracelint`** (with `tracelint[capture-langchain]` / `--format atif`) lints a **single trace** for structural bugs (ignored errors, schema violations, loops, duplicate side effects).
- **`atif-meta`** compares **paired runs** (same request worded two ways, or prompt/model/tool changes) to catch behavioral regressions between baseline and follow-up.

They complement each other cleanly in the same CI pipeline.

## When Would We Add `atif-meta[langgraph]`?

Only if users report that `nemo-relay[langgraph]`'s dependency footprint (e.g. pulling in `langchain-anthropic`) is a blocker. Keeping LangGraph out of `atif-meta` keeps the core CLI zero-dependency and maintainable.
