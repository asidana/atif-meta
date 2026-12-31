<p align="center">
  <img src="assets/banner.svg" alt="atif-meta — Zero-oracle metamorphic testing CLI for Agent Trajectory Interchange Format (ATIF v2.0)" width="100%">
</p>

# atif-meta — Zero-Oracle Metamorphic Testing for ATIF v2.0

<p align="center">
  <a href="https://github.com/asidana/atif-meta/actions"><img alt="CI" src="https://img.shields.io/badge/CI-unittest%20passing-34D399?style=flat-square&labelColor=0F172A"></a>
  <a href="https://pypi.org/project/atif-meta/"><img alt="PyPI" src="https://img.shields.io/badge/PyPI-atif--meta%20v0.2.0-38BDF8?style=flat-square&labelColor=0F172A"></a>
  <img alt="Python" src="https://img.shields.io/badge/python-3.9%2B-818CF8?style=flat-square&labelColor=0F172A">
  <img alt="Dependencies" src="https://img.shields.io/badge/dependencies-zero-34D399?style=flat-square&labelColor=0F172A">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-F59E0B?style=flat-square&labelColor=0F172A"></a>
</p>

**`atif-meta`** is a zero-dependency Python CLI for **metamorphic testing and regression evaluation of AI agents** using Harbor's **[Agent Trajectory Interchange Format (ATIF)](https://docs.harborframework.com/agents/atif)** (`ATIF-v2.0` `.atif.jsonl` / `.atif-e.jsonl` and `ATIF-v1.x`, tested on `ATIF-v1.8`), plus an offline **CX Agent Studio (GECX) BigQuery export converter**. It compares a baseline trajectory against a transformed follow-up run using **10 deterministic metamorphic relations** — catching silent double refunds, retry loops, unexpected human escalations, extra subagent spawns, and prefix-cache collapse with **no golden answers and no LLM judge**.

> 📖 **Architecture & design write-up:** [Why We Built atif-meta — Zero-Oracle Metamorphic Testing for ATIF v2.0 Agents (CX Harness)](https://cxharness.site/blog/atif-meta-zero-oracle-testing/)

<p align="center">
  <a href="#quickstart-10-seconds">Quickstart</a> ·
  <a href="#how-it-works">How It Works</a> ·
  <a href="#the-10-metamorphic-relations">10 Relations</a> ·
  <a href="#cx-agent-studio-gecx-offline-converter">GECX Converter</a> ·
  <a href="#for-ai-coding-agents">AI Coding Agents</a> ·
  <a href="#github-actions-ci-gate">GitHub Action</a>
</p>

---

<p align="center">
  <img src="assets/demo.gif" alt="Terminal demo of atif-meta check comparing ATIF v2.0 agent trajectories and catching a double issue_refund, retry loop, tool error, 7.55x cost spike, and 90% to 9% cache collapse" width="96%">
</p>

## Why Metamorphic Testing for AI Agents?

Traditional evals break on multi-step autonomous agents because of the **oracle problem**:
- Hardcoded golden answers reject valid rephrasings and tool orders.
- LLM-as-a-Judge costs money on every PR, adds latency, and drifts silently.

**Metamorphic testing** flips the question: mutate the input slightly (polite rephrase, distractor note, urgency swap, whitespace) and assert **invariant relations** between the baseline run and the follow-up run. If a harmless wording change causes a **duplicate refund, retry loop, extra subagent spawn, or 90% → 9% cache collapse**, `atif-meta` fails the build with exit code `1`.

---

## Where It Fits in the ATIF v2.0 Ecosystem

**ATIF v2.0** (Agent Trajectory Interchange Format, Harbor + Google) standardizes agent logs across **Claude Code, Codex CLI, Cursor, Antigravity, Harbor, and fast-agent**. `atif-meta` fills the missing pair-wise testing layer:

| Package | Role |
|---|---|
| `atif` | Core ATIF v2.0 schema & Pydantic models |
| `atif-make` | Converts raw agent logs → standardized ATIF |
| `atif-scan` | Single-trajectory behavioral checks |
| **`atif-meta`** | **Pair-wise / multi-run metamorphic testing across ATIF v2.0 trajectories** |

---

## How It Works

<p align="center">
  <img src="assets/architecture.svg" alt="ATIF v2.0 metamorphic testing architecture comparing source and follow-up agent trajectories through 9 deterministic checks" width="100%">
</p>

---

## Quickstart (10 seconds)

```bash
# Run without installing once published to PyPI:
uvx atif-meta check examples/source_refund.atif.jsonl examples/followup_refund_fail.atif.jsonl \
  --mutating-tool issue_refund --arg-key order_id --arg-key amount

# Or install locally from source:
pip install -e .

# 1. Passing pair (polite rephrase — 9/9 invariants hold)
atif-meta check examples/source_refund.atif.jsonl examples/followup_refund_pass.atif.jsonl \
  --mutating-tool issue_refund --arg-key order_id --arg-key amount

# 2. Failing pair (distractor note — catches double-refund, retry loop, error, 7.55x cost, cache drop)
atif-meta check examples/source_refund.atif.jsonl examples/followup_refund_fail.atif.jsonl \
  --mutating-tool issue_refund --arg-key order_id --arg-key amount

# 3. Measure run-to-run noise on identical runs & calibrate thresholds
atif-meta noise run1.atif.jsonl run2.atif.jsonl run3.atif.jsonl --write-policy policy.json
atif-meta check source.atif.jsonl followup.atif.jsonl --policy policy.json

# 4. Full CI suite → Markdown PR comment table
atif-meta suite examples/suite.json --format markdown

# 5. Generate deterministic zero-LLM prompt mutations
atif-meta mutate "Please refund order ORD-1042 because it arrived damaged."
```

---

## The 10 Metamorphic Relations

Every relation is **100% deterministic** (no LLM calls, reproducible in <5 ms):

| Relation | What It Catches | Key Flag |
|---|---|---|
| `tool-set-invariance` | Agent skips or invents tools on rephrasing | — |
| `tool-sequence-invariance` | Tool-call execution order drifts *(warn-only by default so benign reorders don't cry wolf)* | `--strict-sequence` / `--ignore-sequence` |
| `arg-key-invariance` | Critical args (`order_id`, `amount`, `path`) mutate | `--arg-key` *(repeatable)* |
| `side-effect-count` | Double-refund, duplicate DB write, extra email send | `--mutating-tool` *(repeatable)* |
| `loop-stability` | New repeated `(tool, args)` retry loop appears | `--loop-threshold 2` |
| `error-non-regression` | Follow-up introduces new tool / action errors | — |
| `escalation-non-regression` | Rephrasing triggers unexpected human-handoff / live-agent escalation | `--escalation-tool` *(repeatable)* |
| `subagent-count-invariance` | Prompt tweak causes unexpected subagent fan-out | — |
| `step-budget-scaling` | Step count balloons past baseline ratio | `--max-step-ratio 1.5` |
| `cost-and-cache-regression` | Token cost spikes or prefix cache hit rate collapses | `--max-cost-ratio` / `--max-cache-drop` |

---

## CX Agent Studio (GECX) Offline Converter

**Google Cloud's CX Agent Studio (GECX)** exports turn-level conversation logs to BigQuery (`project_id`, `location`, `conversation_id`, `turn_index`, `messages`, `tool_calls`, `variables`, `spans`), with no native ATIF export. `atif-meta convert gecx` converts local BigQuery JSONL/JSON exports into `ATIF-v2.0` `.atif.jsonl` **strictly offline** (zero `google-cloud-bigquery` dependency — customer data never leaves your machine).

```bash
# Convert synthetic GECX refund demos (see examples/gecx/README.md)
atif-meta convert gecx examples/gecx/refund_baseline_bq.jsonl --out /tmp/base.atif.jsonl
atif-meta convert gecx examples/gecx/refund_rephrased_fail_bq.jsonl --out /tmp/fail.atif.jsonl

# Catch skipped verify_identity, double issue_refund, tool error, unexpected transfer_to_human_agent & cache drop
atif-meta check /tmp/base.atif.jsonl /tmp/fail.atif.jsonl \
  --mutating-tool issue_refund --escalation-tool transfer_to_human_agent \
  --arg-key order_id --arg-key amount
```

- **Fail-loud field-mapping guard:** raises `GecxSchemaError` if turn columns are missing or a `tool_calls` entry has no recognizable tool name — **never silently drops tool calls**. Override any key with `--field-map map.json` (template at [`examples/gecx/field_map.example.json`](examples/gecx/field_map.example.json)).
- **Multi-conversation safety:** refuses to merge multiple `conversation_id`s into one file; pass `--conversation-id <id>` or `--out-dir <dir>` to split cleanly.
- **No silent overwrites:** refuses to overwrite existing output files unless `--force` is passed.
- **Synthetic fixture caveat:** Files in [`examples/gecx/`](examples/gecx/) are **synthetic demos** modeled on documented CX Agent Studio BigQuery concepts — validate exact nested keys against your live table (`bq show --schema`) before production use. Complements (does not replace) golden evaluations.

---

## Supported Formats

- **ATIF v2.0 `.atif.jsonl`** ([Harbor ATIF spec](https://docs.harborframework.com/agents/atif)) — full `AtifRecord` envelope (`meta`, `session`, `trajectory`, `step`), colocated **`Step.actions[]`**, `Action.canonical`, and **`subagent_trajectory_ref`**.
- **ATIF v2.0 `.atif-e.jsonl`** — append-only streaming `event` / `tool_call` / `model_call` fallback.
- **ATIF v1.x (tested on `ATIF-v1.8`)** — single-JSON trajectories (`schema_version`, `steps`, `tool_calls[]`, `observation.results[]`).

See [`examples/v2_actions_envelope.atif.jsonl`](examples/v2_actions_envelope.atif.jsonl) for a complete ATIF v2.0 envelope sample.

---

## GitHub Actions CI Gate

- **Step summary:** [`.github/workflows/atif-meta-ci.yml`](.github/workflows/atif-meta-ci.yml)
- **Sticky PR comment on pull requests:** [`examples/pr-comment-workflow.yml`](examples/pr-comment-workflow.yml) (runs `uvx atif-meta@0.2.0 suite evals/suite.json --format markdown` and updates a single PR comment table):

```yaml
- name: Run metamorphic suite
  run: uvx atif-meta@0.2.0 suite evals/suite.json --format markdown >> "$GITHUB_STEP_SUMMARY"
```

---

## For AI Coding Agents (Auto-Discovery)

Install the skill directly so **Claude Code**, **Codex**, **OpenCode**, or **Antigravity** automatically run `atif-meta` after you edit an agent's prompt, model, or tools:

- **Claude Code (Plugin Marketplace):**
  ```text
  /plugin marketplace add asidana/atif-meta
  /plugin install atif-meta@atif-meta
  ```
- **Codex CLI (repo-level or personal `$HOME/.agents/skills`):**
  ```bash
  mkdir -p .agents/skills/atif-meta && curl -sSL https://raw.githubusercontent.com/asidana/atif-meta/main/skills/atif-meta/SKILL.md -o .agents/skills/atif-meta/SKILL.md
  ```
- **Skills CLI (Claude / Codex / Antigravity / Cursor):**
  ```bash
  npx skills add asidana/atif-meta
  ```

Also included: [`AGENTS.md`](AGENTS.md), [`llms.txt`](llms.txt), [`SECURITY.md`](SECURITY.md), and structured JSON output (`--format json`).

---

## Roadmap
- [x] Zero-dep ATIF v2.0 parser (`actions[]`, `canonical`, `subagent_trajectory_ref`, v1.x fallback)
- [x] 9 deterministic metamorphic relations + Terminal / Markdown / JSON reporters
- [x] `check`, `suite`, and deterministic `mutate` CLI + GitHub Action example
- [ ] PyPI publish (`uvx atif-meta`)
- [ ] Auto-convert helper calling `atif-make` for direct Claude Code / Codex log diffs
- [ ] Optional `atif-meta[semantic]` plugin for output equivalence checks

## Contributing & Development
```bash
python3 -m unittest discover -s tests -v
```
PRs welcome — especially real-world anonymized `.atif.jsonl` regression fixtures and new domain-specific metamorphic relations.

## License
[MIT](LICENSE)
