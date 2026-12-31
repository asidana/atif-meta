# Security Policy

## Execution & Threat Model
- **Offline & read-only:** `atif-meta check`, `atif-meta suite`, and `atif-meta mutate` make **zero network calls** and never execute shell commands or tools referenced inside trajectory files.
- **Untrusted trajectories:** Treat `.atif.jsonl`, `.atif-e.jsonl`, and `.json` agent logs as untrusted input — they may contain secrets, PII, or prompt-injection strings inside `message`, `reasoning_content`, or `observation` fields.
  - `atif-meta` reports aggregate counts, tool names, step ratios, and metric deltas rather than dumping raw message or observation prose.
  - When `--arg-key` is used, only values for the explicitly specified argument keys are included on mismatch. Avoid passing secret-bearing keys (e.g. `api_key`, `token`) to `--arg-key`.
- **Supply chain:** Releases are built and published to PyPI exclusively via GitHub Actions **OIDC Trusted Publishing** (`pypa/gh-action-pypi-publish`).

## Reporting a Vulnerability
Please report security issues privately via [GitHub Security Advisories](https://github.com/asidana/atif-meta/security/advisories/new) or email `sidana.ashutosh@gmail.com`.
