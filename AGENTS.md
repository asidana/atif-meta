# AGENTS.md — `atif-meta`

Use `atif-meta` whenever you need to verify that an AI agent behaves consistently across rephrased, noisy, or perturbed prompts **without writing golden answers or calling an LLM judge**.

## Quick Commands
- Convert an offline CX Agent Studio (GECX) BigQuery export to ATIF v2.0:
  ```bash
  atif-meta convert gecx export.jsonl --out trajectory.atif.jsonl
  ```
- Compare baseline vs follow-up trajectory:
  ```bash
  atif-meta check source.atif.jsonl followup.atif.jsonl --mutating-tool issue_refund --escalation-tool transfer_to_human_agent --arg-key order_id --format json
  ```
- Measure run-to-run noise on identical runs:
  ```bash
  atif-meta noise run1.atif.jsonl run2.atif.jsonl --write-policy policy.json
  ```
- Run a CI regression suite:
  ```bash
  atif-meta suite examples/suite.json --format markdown
  ```
- Generate deterministic prompt mutations (zero LLM cost):
  ```bash
  atif-meta mutate "Your task prompt here" --json
  ```

## Exit Codes
- `0` — all 10 metamorphic relations passed (`tool-sequence-invariance` is `WARN`-only unless `--strict-sequence` is passed).
- `1` — one or more hard relations regressed (inspect `results[].message`, `severity`, and `details` in `--format json`).
- `2` — invalid input, GECX schema mismatch (`GecxSchemaError`), or refused overwrite.

## Supported Formats
- ATIF v2.0 `.atif.jsonl` (`AtifRecord` envelope: `meta`, `session`, `trajectory`, `step`, `actions[]`, `canonical`, `subagent_trajectory_ref`)
- ATIF v2.0 `.atif-e.jsonl` (streaming `event` / `tool_call` fallback)
- ATIF v1.x `tool_calls[]` + `observation.results[]` and wrapped `{"steps": [...]}` JSON

## Development
- Zero runtime dependencies; Python `>=3.9`.
- Run tests: `python3 -m unittest discover -s tests -v`.
