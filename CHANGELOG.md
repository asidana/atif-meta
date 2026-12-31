# Changelog

All notable changes to `atif-meta` are documented here. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [0.4.0] - 2026-12-31

### Fixed
- **Bad-input false passes (P0):** `load_trajectory()` now raises `TrajectoryParseError` on missing files, empty/whitespace input, invalid JSON, unrelated JSON objects (e.g., `{"hello": 1}`), and trajectories with zero steps. `check`, `noise`, and `suite` print a clear stderr error and exit `2` with no traceback; exit `1` is reserved strictly for real metamorphic regressions.
- **ATIF v2.0 spec conformance (P0):** Regenerated all bundled `examples/*.atif.jsonl` samples and updated `convert openinference` and `convert gecx` to emit valid `ATIF-v2.0` records (`type` discriminator, `trajectory.agent`, `step.content[]`, `step.model`, `step.start_time`, `action.name`, `action.type`, `action.executor`, `action.errored`, `action.output[]`, `metrics.input_tokens` / `output_tokens` / `cache_read_tokens` / `cost_usd`, and reverse-DNS `extensions` namespaces). Verified 100% passing against the official `harbor-framework/atif` `2.0.0` validator.
- **ATIF v2.0 reader fidelity:** `parser.py` now reads official v2.0 fields (`input_tokens`, `output_tokens`, `cache_read_tokens`, `action.name`, `action.errored`, `step.content[]`, `step.model.name`, `step.error`, `trajectory.child_trajectory_ids`, and `canonical.subagent.trajectory_id`) alongside legacy ATIF v1.x fields.
- **`measure_noise()` policy preservation:** preserves `escalation_tools` in the calibrated policy.

### Added
- Dev-only `validate-atif-v2` CI job running `atif validate` (`atif[cli]==2.0.0` on Python 3.12) across all bundled examples and converter outputs while keeping the runtime package zero-dependency.
- `CODE_OF_CONDUCT.md`, `.github/ISSUE_TEMPLATE/`, `.github/PULL_REQUEST_TEMPLATE.md`, `CHANGELOG.md`, and `CITATION.cff`.

### Changed
- Replaced static README CI/PyPI badges with live workflow and PyPI version badges.
- Updated ATIF v2.0 spec links to `https://atif.harborframework.com`, fixed the quickstart (`git clone` step, removed stale pre-publish comment), and softened the ATIF v2.0 adoption wording.

## [0.3.0] - 2026-12-31
### Added
- Offline, zero-dependency `atif-meta convert openinference` command supporting flat span arrays, `{"spans": [...]}`, Arize Phoenix `{"data": [...]}`, OTLP `{"resourceSpans": [...]}`, and NDJSON/JSONL.
- Synthetic OpenInference examples under `examples/openinference/` and converter regression tests.

## [0.2.1] - 2026-12-31
### Added
- Runnable LangGraph via NVIDIA NeMo Relay (`ATIF-v1.7`) recipe under `examples/langgraph/`.
- Recursive inline `subagent_trajectories[]` parsing that unwraps LangGraph container nodes without false `subagent-count-invariance` alarms.
- Support for `extra.tool_result.is_error`, `otel.status_code == "ERROR"`, `cache_read_tokens`, and `final_metrics` fallback.
- Ecosystem comparison with `tracelint`, `(experimental)` label on `convert gecx`, and updated SEO metadata.

## [0.2.0] - 2026-12-30
### Added
- Offline, experimental `atif-meta convert gecx` converter for Google Cloud CX Agent Studio (GECX) BigQuery exports.
- 10th deterministic relation: `escalation-non-regression` (avoids matching bare `"transfer"`).
- `atif-meta noise` calibration command; made `tool-sequence-invariance` warn-only by default (`--strict-sequence` to fail).

## [0.1.1] - 2026-12-30
### Added
- Claude Code plugin manifest (`.claude-plugin/`), `skills/atif-meta/SKILL.md`, `SECURITY.md`, `CONTRIBUTING.md`, and sticky PR comment workflow example.

## [0.1.0] - 2026-12-30
### Added
- Initial zero-dependency CLI release on PyPI (`uvx atif-meta`) with 9 deterministic metamorphic relations, `check`, `suite`, and `mutate` commands, and Terminal / Markdown / JSON reporters.
