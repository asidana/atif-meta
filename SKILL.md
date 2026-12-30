---
name: atif-meta
description: Run zero-oracle metamorphic testing across ATIF v2.0 AI agent trajectories (.atif.jsonl / .atif-e.jsonl) to catch duplicate side effects, retry loops, tool drift, subagent fan-out, and cost/cache regressions in CI or local development without an LLM judge.
---

# `atif-meta` Skill

Use this skill when testing, comparing, or gating AI agent behavior changes across two ATIF trajectories (baseline vs prompt-mutated / upgraded model / changed harness).

## Workflow
1. Generate deterministic prompt variants (no API calls):
   ```bash
   atif-meta mutate "<original user prompt>" --json
   ```
2. Run your agent on the baseline prompt and the mutated prompt, saving ATIF v2.0 logs (`.atif.jsonl`, or convert via `atif-make`).
3. Verify all 9 deterministic metamorphic relations:
   ```bash
   atif-meta check baseline.atif.jsonl followup.atif.jsonl \
     --mutating-tool <tool_name> \
     --arg-key <critical_arg> \
     --format json
   ```
4. For pull requests, run a manifest suite and post markdown output to `$GITHUB_STEP_SUMMARY`:
   ```bash
   atif-meta suite suite.json --format markdown
   ```

## Interpreting Failures
- `side-effect-count` — mutating tool executed more or fewer times (e.g., double refund / duplicate DB write).
- `loop-stability` — repeated identical `(tool, args)` call introduced in follow-up.
- `arg-key-invariance` — critical argument value changed across runs.
- `subagent-count-invariance` — follow-up spawned unexpected extra subagent trajectories.
- `cost-and-cache-regression` — token cost spiked or prefix cache hit rate dropped sharply.
