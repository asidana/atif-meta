# Contributing to `atif-meta`

Contributions are very welcome — especially **real-world anonymized `.atif.jsonl` / `ATIF-v1.8` trajectory fixtures** and **noise benchmarks** across Claude Code, Codex CLI, Harbor, and LangGraph!

## High-Impact Ways to Contribute
1. **Share real failure traces:** Anonymize an agent run where a prompt tweak caused a bug, duplicate tool call, or cache drop, and open a PR adding it under `tests/fixtures/` or `examples/`.
2. **Add a deterministic Metamorphic Relation:** Implement a pure check function in `src/atif_meta/relations.py`, register it in `ALL_CHECKS`, and add pass/fail unit tests in `tests/test_atif_meta.py`.
3. **Improve docs & framework recipes:** Add snippets showing how to export ATIF logs from your favorite agent harness.

## Local Setup & Tests
```bash
git clone https://github.com/asidana/atif-meta.git
cd atif-meta
python3 -m unittest discover -s tests -v
```
`atif-meta` has **zero runtime dependencies** — keep core code pure Python `>=3.9` standard library.
