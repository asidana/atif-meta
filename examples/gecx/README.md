# Synthetic GECX (CX Agent Studio) Refund-Agent Demo

> **Important:** All `.jsonl` files in this folder are **SYNTHETIC** demo fixtures modeled on the documented turn-level BigQuery export concepts of Google Cloud's CX Agent Studio (`project_id`, `location`, `conversation_id`, `turn_index`, `messages`, `tool_calls`, `variables`, `spans`). They are **not** captured from a live production export or real customer data.
>
> Exact nested field names can differ across CX Agent Studio API versions. Before running against a real export, inspect your table schema first:
> ```bash
> bq show --schema --format=prettyjson YOUR_PROJECT:YOUR_DATASET.YOUR_TABLE
> ```
> If your column or nested keys differ, copy [`field_map.example.json`](field_map.example.json) and pass `--field-map my_map.json`. `atif-meta convert gecx` fails loudly instead of silently dropping tool calls.

## Try It Offline (Zero GCP Dependencies, Zero Data Leaves Your Machine)

```bash
# 1. Convert synthetic baseline, passing rephrase, and failing rephrase to ATIF v2.0
atif-meta convert gecx examples/gecx/refund_baseline_bq.jsonl \
  --out /tmp/gecx_base.atif.jsonl

atif-meta convert gecx examples/gecx/refund_rephrased_pass_bq.jsonl \
  --out /tmp/gecx_pass.atif.jsonl

atif-meta convert gecx examples/gecx/refund_rephrased_fail_bq.jsonl \
  --out /tmp/gecx_fail.atif.jsonl

# 2. Check passing rephrase (expected: PASS 10/10, exit 0)
atif-meta check /tmp/gecx_base.atif.jsonl /tmp/gecx_pass.atif.jsonl \
  --mutating-tool issue_refund --escalation-tool transfer_to_human_agent \
  --arg-key order_id --arg-key amount

# 3. Check failing rephrase (expected: FAIL, exit 1 — catches skipped verify_identity,
#    double issue_refund, tool error, unexpected transfer_to_human_agent, loop & cache drop)
atif-meta check /tmp/gecx_base.atif.jsonl /tmp/gecx_fail.atif.jsonl \
  --mutating-tool issue_refund --escalation-tool transfer_to_human_agent \
  --arg-key order_id --arg-key amount

# 4. Split a multi-conversation BigQuery export into one .atif.jsonl per conversation
atif-meta convert gecx examples/gecx/multi_conversation_bq.jsonl \
  --out-dir /tmp/gecx_split
```

## Safety Note for Real Exports
- Always test against **tool fakes** (never live refund/booking/ticket APIs).
- Keep real BigQuery exports inside your local/GCP environment; commit only synthetic conversations to public repositories.
