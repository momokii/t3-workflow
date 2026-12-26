# Capability Map: Autonomous E2E delivery (V3)

Status: approved (2026-12-20)
Research: `docs/e2e-dashboard-gaps-research.md`

Measured baseline: live board has 14 tickets (6 Backlog, 8 Done, 0 active); all
8 Done tickets have reviewer `ACCEPT` but an empty `verify_result`; config is
release branch-only (PR/auto-merge off, risk `high`, trust `T0`); `gh` is absent;
ruleset/branch protection is unconfirmed; `make check` is 400 tests + 27 bridge
tests green; optional browser smoke is 12/12 at 16407c9. This map describes the
next capability set using the existing ticket/T3/GitHub data; it does not invent
sample tickets, projects or fake product data.

| Module id | Responsibility | Depends on |
|---|---|---|
| `verify-gate` | Automatically record an honest host verification verdict (`PASS|FAIL|BLOCKED`) distinct from reviewer `ACCEPT`, so auto-merge eligibility no longer depends on a manual CLI-only `verify_result`. | existing store/policy/watcher/verification |
| `github-merge` | Prove and observe the live GitHub path: authenticated `gh`, PR creation, ruleset/required-check enforcement, request + poll auto-merge, conflict/failed-check feedback into the dev loop, recorded merge commit/check conclusion and explicit merged outcome. | `verify-gate` |
| `prod-release` | Define and implement the production boundary: either an explicit stop-at-merge contract or deploy-after-merge with environment/secrets, deploy verification, canary/rollback and no high-risk auto-deploy. | `github-merge` |
| `agent-next-step` | Owner-triggered, ticket-scoped **Next step / Continue via agent** fallback when auto-merge is off, ineligible or skipped: preview the computed next action (for example merge a clean completed branch, reapply stacked work on a clean base, or continue after a human decision), confirm it, run a bounded T3 agent thread through existing store/watcher/workspace primitives, and record outcome/events/report/evidence without force-push or bypassing gates. | existing store/workspace/watcher/T3; complements `github-merge` auto path |
| `durable-worker` | Persistent execution beyond the single polling loop: durable lease/claim, crash-recovery tests, safe restart/resume, and only if required multi-project concurrency/per-ticket worktrees. | existing store/watcher |
| `evidence-observability` | Keep evidence manifests in backup/restore/retention and expose trustworthy operational signals: merge/check/deploy metrics, stage durations, failure classes, SLOs and alert rules. | existing event store (backup portion can ship immediately; merge/deploy metrics follow those modules) |
| `ui-queue` | Add minimal Backlog/Done triage using current ticket data: Done cap/Show all, sort (`newest|priority|risk|project`) and filters (search/project/risk/priority), URL-first state, archive/unarchive and merge/deploy ship line while keeping the Active board contract. | existing board/API |
| `ui-e2e` | Extend real-browser coverage for write/auth/accessibility/CSP flows and an optional CI job, without fake product data or weakening the hermetic `make check` contract. | `ui-queue` for queue-filter coverage; existing UI otherwise |

Build order: `verify-gate` → `github-merge` → `prod-release`; in parallel:
`agent-next-step`, `durable-worker`, `ui-queue` → `ui-e2e`; `evidence-observability` starts
with its backup portion immediately and adds merge/deploy signals as those modules land.

## Existing backlog mapping (not new module names)

- `T-0008`, `T-0009`, `T-0010`, `T-0012`: operational evidence for `github-merge`
  (real `gh`, ruleset/check, flags/trust promotion, external pilot). `T-0010` stays
  last; never enable production auto-merge before the ruleset and pilot pass.
- `T-0011`: backup portion of `evidence-observability`.
- `T-0013`: unrelated BoxBox DATA-01; not in this initiative.
- New tickets/specs will be needed for `verify-gate`, merge observation/post-merge
  verification, `agent-next-step`, `prod-release`, `durable-worker`, metrics/SLO,
  `ui-queue`, and `ui-e2e`.


## Implementation status (2026-12-26)

| Module | Built | Remaining external/owner step |
|---|---|---|
| `verify-gate` | `tickets/verify_gate.py`, watcher host gate, dedicated retry budget, evidence/report fields | live controlled ticket exercise |
| `github-merge` | PR view polling (`tickets/github_merge.py`, `GhAdapter.view_pull_request`), bounded attempts/errors, merged/closed/conflict/checks_failed/blocked states, dev feedback, merge commit/timestamps in evidence/report | ruleset provisioning/required check for a new repo; pilot + flag enablement |
| `prod-release` | `tickets/prod_release.py` opt-in gate/executor, verify + rollback, interrupted-run fail-closed, deploy evidence/report/API boundary | owner supplies real deploy/verify/rollback commands and trust; disabled by default |
| `agent-next-step` | implemented (`tickets/next_step.py`, `next_steps` table, watcher, dialog/API) | none |
| `durable-worker` | not started | leases/crash recovery/multi-worker |
| `evidence-observability` | backup/restore includes five families; merge/deploy evidence in manifest/report | merge/check/deploy metrics, SLOs, alerts |
| `ui-queue` | Done cap 6 + Show all, sort/risk/priority filters, URL state, archive/unarchive, merge/deploy ship line | optional server-side pagination if scale grows further |
| `ui-e2e` | optional browser smoke/capture harness | write/auth/CSP/a11y CI browser suite |

New contracts: `spec/SPEC-github-merge.md`, `spec/SPEC-prod-release.md`,
`spec/SPEC-ui-queue.md`; plan/todo: `tasks/merge-deploy-ui-{plan,todo}.md`.
