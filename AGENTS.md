# AGENTS.md — `atif-meta`

Use `atif-meta` whenever you need to verify that an AI agent behaves consistently across rephrased, noisy, or perturbed prompts **without writing golden answers or calling an LLM judge**.

## Quick Commands
- Compare baseline vs follow-up trajectory:
  ```bash
  atif-meta check source.atif.jsonl followup.atif.jsonl --arg-key order_id --format json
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
- `0` — all 9 metamorphic relations passed.
- `1` — one or more relations regressed (inspect `results[].message` and `details` in `--format json`).

## Supported Formats
- ATIF v2.0 `.atif.jsonl` (`AtifRecord` envelope: `meta`, `session`, `trajectory`, `step`, `actions[]`, `canonical`, `subagent_trajectory_ref`)
- ATIF v2.0 `.atif-e.jsonl` (streaming `event` / `tool_call` fallback)
- ATIF v1.x `tool_calls[]` + `observation.results[]` and wrapped `{"steps": [...]}` JSON

## Development
- Zero runtime dependencies; Python `>=3.9`.
- Run tests: `python3 -m unittest discover -s tests -v`.
