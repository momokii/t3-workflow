# Plan: ticket report outcome and deliverables

Spec: `spec/SPEC-report-outcome.md`. Execute in this order; run focused tests after each step.

1. **Outcome store** — add `dev_outcomes` child table, `record_dev_outcomes`, `dev_outcomes` reader,
   and a pure `tickets/outcomes.py` parser that keeps the final assistant text of every dev run.
2. **Capture at sync** — `watcher.sync_threads()` reads messages, records per-run outcomes, and never
   overwrites an earlier run with a later one.
3. **Release change set** — record commit SHA, changed-file list and diffstat; handle a clean tree
   (no release commit) explicitly.
4. **Report contract** — Summary branch/compare/count; Result (per-run agent prose); Deliverables
   (branch/link/commit/files/stat); keep proof and review separate; Markdown and HTML carry the same facts and section concepts.
5. **Backfill** — add an explicit CLI command that captures outcomes and release changes for existing
   done tickets and writes the canonical Markdown + HTML reports; use it for T-0001/T-0002.
6. **Docs and E2E** — update `docs/report-structure.md`/`docs/usage.md`; verify board tabs, full page,
   T-0001/T-0002 content, browser smoke, and `make check`. Then code review.
