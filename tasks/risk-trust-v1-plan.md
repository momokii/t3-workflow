# Implementation Plan: Risk tier × trust level + evidence + eval gate + PR/auto-merge (V1)

Spec: `spec/SPEC-risk-trust-v1.md`. Capability map: `spec/capability-map.md`.
Build in vertical slices; keep `release.autoMerge.enabled=false` by default until all gates exist.

## Architecture decisions

- `tickets/policy.py` owns risk, protected-path classification, trust comparison and the auto-merge
  decision; callers pass a ticket, files and config, so it is pure and testable.
- Ticket fields are additive: `risk_tier`, `trust_level`, `verify_result`, `verify_result_detail`,
  `eval_result`, `eval_report_path`, `evidence_path`, `pull_request_url`, `pull_request_number`,
  `auto_merge_status`, `auto_merge_detail`.
- Trust is config/project-owned (`trust.default`, `trust.projects`); the ticket stores a snapshot
  that can lower but never raise the project level. Promotion is a manual CLI/config action with a
  `trust` event in the ticket history.
- Verification PASS/FAIL/BLOCKED is separate from reviewer ACCEPT/REJECT. Auto-merge requires both
  PASS and ACCEPT, plus repo-owned `test_cmd` (`test_discovery != 2`).
- Evidence is a JSON manifest under `T3_EVIDENCE_DIR` (default state `evidence/`) with SHA-256 for
  files that exist; a missing file has an empty hash, never invented bytes.
- Eval harness is stdlib-only under `evals/`; gate rejects hard failures, missing cases, wrong
  verdicts, scores below 10/10, budget overruns and (when configured) a same-model judge.
- PR/auto-merge is a seam in `tickets/github.py`: production calls `gh`, tests use a fake. Release
  still pushes only `ticket/T-xxxx-*`; base is never pushed. Auto-merge calls `gh pr merge --auto`.
- Metrics are derived from store events and fields; no token/cost value is fabricated.

## Tasks

1. Policy + risk/trust fields (store migration, validation, CLI/API, tests).
2. Repo-owned verify command + verification result PASS/FAIL/BLOCKED + tests.
3. Evidence manifest/artifacts + report Evidence section + tests.
4. Eval harness/fixtures + `eval_gate` + ticket eval recording + tests.
5. PR/auto-merge adapter + policy gate + release integration + tests.
6. Metrics endpoint/event counters + reviewer evidence + docs/ADR + final verification.
