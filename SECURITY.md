# Security Policy

## Execution & Threat Model
- **Offline & read-only:** `atif-meta check`, `atif-meta suite`, `atif-meta noise`, `atif-meta mutate`, and `atif-meta convert gecx` make **zero network calls** (no `google-cloud-bigquery` or LLM SDK dependencies) and never execute shell commands or tools referenced inside trajectory files.
- **No silent overwrites:** `noise --write-policy` and `convert gecx --out/--out-dir` refuse to overwrite existing files unless `--force` is explicitly passed.
- **Keep customer data local:** For GECX / CX Agent Studio workflows, run tests against tool fakes rather than live refund/booking APIs, and keep real BigQuery exports inside your local/GCP environment (all fixtures shipped in `examples/gecx/` are synthetic).
- **Untrusted trajectories:** Treat `.atif.jsonl`, `.atif-e.jsonl`, and `.json` agent logs as untrusted input — they may contain secrets, PII, or prompt-injection strings inside `message`, `reasoning_content`, or `observation` fields.
  - `atif-meta` reports aggregate counts, tool names, step ratios, and metric deltas rather than dumping raw message or observation prose.
  - When `--arg-key` is used, only values for the explicitly specified argument keys are included on mismatch. Avoid passing secret-bearing keys (e.g. `api_key`, `token`) to `--arg-key`.
- **Supply chain:** Releases are built and published to PyPI exclusively via GitHub Actions **OIDC Trusted Publishing** (`pypa/gh-action-pypi-publish`).

## Reporting a Vulnerability
Please report security issues privately via [GitHub Security Advisories](https://github.com/asidana/atif-meta/security/advisories/new) or email `sidana.ashutosh@gmail.com`.
