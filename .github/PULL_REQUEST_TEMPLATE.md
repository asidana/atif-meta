## Summary

Describe the change and the regression class, parser format, or developer workflow it improves.

## Checklist

- [ ] `python3 -m unittest discover -s tests -v` passes
- [ ] Core package stays **zero-dependency** (Python 3.9+ stdlib only)
- [ ] Core `check` / `suite` / `noise` remain offline, read-only, and deterministic (no LLM calls)
- [ ] Any new fixtures or examples are **synthetic and anonymized** (no PII, secrets, or real customer logs)
- [ ] Docs updated (`README.md`, `SKILL.md` / `skills/atif-meta/SKILL.md` if CLI flags changed)
