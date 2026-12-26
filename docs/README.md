# Documentation map

`t3-workflow` is the ticket queue, gate runner, release/merge observer and board for
[T3 Code](https://github.com/pingdotgg/t3code). Start with the [root README](../README.md) for the
public overview and setup map; this page is the complete index of repository docs, contracts and
point-in-time research notes.

Repository-level files: [README.md](../README.md), [AGENTS.md](../AGENTS.md),
[SECURITY.md](../SECURITY.md), [RESEARCH.md](../RESEARCH.md), [CHANGELOG.md](../CHANGELOG.md),
[LICENSE](../LICENSE) and [config.example.json](../config.example.json).

Links are grouped by what a reader needs. Current guides describe the code as it is today; research
notes record measurements and decisions at a date and should not be read as current guarantees.

## Start here

| Document | Use it for |
|---|---|
| [README.md](../README.md) | public overview: what this repo is, related parts, E2E flow, quick start, configuration and limitations |
| [installation.md](installation.md) | fresh-machine installation: T3 Code, config, token, board, systemd, optional Telegram, Second Brain, Docker and GitHub/auto-merge/deploy |
| [agent-setup.md](agent-setup.md) | agent-executable installation contract: input table, Phase 0–7 checkpoints, stop conditions and completion report |
| [usage.md](usage.md) | operator guide: choosing a workflow, board, cards, review, queue controls, risk/trust, Next step, merge/deploy and FAQ |
| [e2e-flow.md](e2e-flow.md) | canonical end-to-end flow, stage contract, gates, state/action matrix, deferred boundaries and verification commands |
| [architecture.md](architecture.md) | components, related services, data model, state machine, sequence diagrams and concurrency/failure behaviour |
| [autonomy.md](autonomy.md) | autonomous delivery contract: what is enforced, what is prompted, risk/trust/evidence/eval and out-of-scope items |

## Interfaces and operations

| Document | Use it for |
|---|---|
| [api.md](api.md) | board HTTP API routes, payloads, token rules, examples and error codes |
| [operations.md](operations.md) | runbook: services, restart/pause, token rotation, backups/restore, audit rotation, incidents, merge/deploy operations and metrics |
| [notifications.md](notifications.md) | Telegram bridge commands, approval notifications, report delivery, unit-failure alerts and Docker caveat |
| [security.md](security.md) | assets, trust boundaries, controls, shell-execution risks and residual risks |
| [report-structure.md](report-structure.md) | what the final report is, every tab and section, evidence manifest and access routes |
| [browser-smoke.md](browser-smoke.md) | optional Playwright/Chromium smoke and screenshot capture against a running board |
| [docker.md](docker.md) | Docker/Compose deployment: mounts, host networking, verification, backups/alerts and troubleshooting |
| [second-brain.md](second-brain.md) | optional `~/brain` + `brain` CLI (reference implementation `t3-brain`) read-only setup, contract and limits |
| [handoff-template.md](handoff-template.md) | template for handing a live ticket or installation to another human/agent without losing state |
| [public-release.md](public-release.md) | owner-gated public release record: license, history rewrite, tags and retained T3 checkpoint refs |

## Decisions, contracts and active plans

| Document | Use it for |
|---|---|
| [adr-001-risk-trust-v1.md](adr-001-risk-trust-v1.md) | V1 risk tier × trust level, evidence, eval and PR/auto-merge decision record |
| [adr-002-ticket-isolation-ui.md](adr-002-ticket-isolation-ui.md) | V2 workspace isolation, blocked reports, board flow and UI decisions |
| [production-readiness-research.md](production-readiness-research.md) | security/licensing/backups/metrics research and the executed history-rewrite record |
| [production-readiness-implementation-plan.md](production-readiness-implementation-plan.md) | task-by-task production-readiness plan and rulings on deferred items |
| [code-review-remediation-plan.md](code-review-remediation-plan.md) | review-remediation record: executed items and deferred browser/CI items |
| [security-hardening-plan.md](security-hardening-plan.md) | bounded hardening plan for nonce CSP, rate limits and attachment preview |
| [../spec/capability-map.md](../spec/capability-map.md) | V1 capability map |
| [../spec/capability-map-board-state.md](../spec/capability-map-board-state.md) | board-state capability map |
| [../spec/capability-map-ticket-flow.md](../spec/capability-map-ticket-flow.md) | ticket-flow capability map |
| [../spec/capability-map-autonomy.md](../spec/capability-map-autonomy.md) | autonomous delivery capability map and implementation status |
| [../spec/SPEC-risk-trust-v1.md](../spec/SPEC-risk-trust-v1.md) | V1 risk × trust, evidence, eval and PR/auto-merge contract |
| [../spec/SPEC-verify-gate.md](../spec/SPEC-verify-gate.md) | host verification gate (`verify-gate`) contract and as-built notes |
| [../spec/SPEC-agent-next-step.md](../spec/SPEC-agent-next-step.md) | owner-triggered Next step for done tickets |
| [../spec/SPEC-ticket-flow-e2e.md](../spec/SPEC-ticket-flow-e2e.md) | workspace isolation, clean-tree claim, blocked evidence and board flow |
| [../spec/SPEC-report-outcome.md](../spec/SPEC-report-outcome.md) | per-run report outcomes and deliverables |
| [../spec/SPEC-report-outcome-cleanup.md](../spec/SPEC-report-outcome-cleanup.md) | report/outcome cleanup decisions |
| [../spec/SPEC-board-focus.md](../spec/SPEC-board-focus.md) | Active-first board focus and layout |
| [../spec/SPEC-card-state-truth.md](../spec/SPEC-card-state-truth.md) | deterministic card/List state and action contract |
| [../spec/SPEC-state-gallery-e2e.md](../spec/SPEC-state-gallery-e2e.md) | canonical state/how-to gallery, diagrams, screenshots and freshness tests |
| [../spec/SPEC-github-merge.md](../spec/SPEC-github-merge.md) | GitHub merge observation, bounded polling and failed-check/conflict feedback |
| [../spec/SPEC-prod-release.md](../spec/SPEC-prod-release.md) | opt-in post-merge deploy gate, verify and rollback contract |
| [../spec/SPEC-ui-queue.md](../spec/SPEC-ui-queue.md) | queue scale controls: Done cap, sort/filter, archive and merge/deploy visibility |

Implementation plans and task checklists live under [`../tasks/`](../tasks); they are working
records for delivered changes, not user guides.

## Current readiness evidence

| Document | Use it for |
|---|---|
| [readiness-live-pilot-research.md](readiness-live-pilot-research.md) | live T-0023 pilot on the disposable repo: verify gate, PR, auto-merge, merge polling, deploy and measured gaps |
| [t0024-preflight-research.md](t0024-preflight-research.md) | read-only preflight for T-0024 moving alone to ready on `t3-workflow` |
| [documentation-e2e-audit-research.md](documentation-e2e-audit-research.md) | this documentation/E2E audit and the list of updated docs |
| [documentation-proper-audit-research.md](documentation-proper-audit-research.md) | second-pass documentation verification: Mermaid parser, link anchors, eval/deploy precision fixes |
| [t-0008-live-gh-evidence.md](t-0008-live-gh-evidence.md) | live PR/auto-merge evidence on the disposable pilot repo |
| [t-0009-live-ruleset.md](t-0009-live-ruleset.md) | live ruleset and required-check probe on `t3-workflow` |
| [live-verify-check-20261226.md](live-verify-check-20261226.md) | live verify-check pilot: host verification, required `check` workflow and merge observation |

## Research notes and measured studies (point-in-time)

These files are kept as decision history. Where an older note says a feature is missing or a flag is
off, check the current guides above and the live evidence first.

| Document | Topic |
|---|---|
| [backlink-ux-research.md](backlink-ux-research.md) | backlink filtering and safe attachment opening |
| [board-scale-and-prod-usage-research.md](board-scale-and-prod-usage-research.md) | measured board scale and production-usage findings |
| [board-state-flow-research.md](board-state-flow-research.md) | card-state audit before the state contract |
| [board-ux-research.md](board-ux-research.md) | Active-first board UX research |
| [cross-repo-validation-research.md](cross-repo-validation-research.md) | multi-repo pilot and validation design |
| [documentation-audit-research.md](documentation-audit-research.md) | earlier documentation audit of install, T3, notifications and Second Brain |
| [e2e-dashboard-gaps-research.md](e2e-dashboard-gaps-research.md) | autonomy capability gaps measurement |
| [e2e-setup-testing-research.md](e2e-setup-testing-research.md) | E2E setup testing notes |
| [independent-verification.md](independent-verification.md) | independent-verifier research proposal and T3 measurements |
| [next-actions-post-gh-research.md](next-actions-post-gh-research.md) | post-gh readiness matrix |
| [next-actions-t0013-t0014-research.md](next-actions-t0013-t0014-research.md) | BoxBox pilot audit follow-up |
| [preset-field-visibility-research.md](preset-field-visibility-research.md) | preset/manual harness-model field visibility contract |
| [readonly-verifier.md](readonly-verifier.md) | read-only verifier measurements and constraints |
| [remaining-autonomy-build-research.md](remaining-autonomy-build-research.md) | autonomy build gaps after verify-gate |
| [remaining-post-board-state-research.md](remaining-post-board-state-research.md) | remaining gaps after board state/gallery |
| [report-outcome-cleanup-research.md](report-outcome-cleanup-research.md) | report outcome cleanup audit |
| [report-outcome-research.md](report-outcome-research.md) | report outcome design research |
| [retry-evidence.md](retry-evidence.md) | retry classification evidence |
| [test-command-detection.md](test-command-detection.md) | test-command declarations and safety |
| [testing-solidity-research.md](testing-solidity-research.md) | test solidity research |
| [ticket-run-audit-research.md](ticket-run-audit-research.md) | BoxBox ticket run audit |
| [ticket-workflow-ui-research.md](ticket-workflow-ui-research.md) | ticket workflow UI research |
| [ui-live-status.md](ui-live-status.md) | live status, heartbeat and upload measurements |
| [ui-ratio-e2e-docs-research.md](ui-ratio-e2e-docs-research.md) | UI ratio, E2E and docs research |
| [ui-ticket-states.md](ui-ticket-states.md) | per-card live states, review state, tabs and List patterns |
| [verification-assumptions.md](verification-assumptions.md) | T3 CLI/verification assumptions and closed checks |

## Evidence artifacts

Live JSON/Markdown evidence for T-0008 and later live checks lives under
[`evidence/`](evidence/):

- [evidence/t-0008/T-0002.md](evidence/t-0008/T-0002.md) — T-0002 low/T2 auto-merge proof (disposable pilot)
- [evidence/t-0008/T-0003.md](evidence/t-0008/T-0003.md) — T-0003 protected-path auto-merge skip proof
- [evidence/t-0008/T-0004.md](evidence/t-0008/T-0004.md) — T-0004 pending auto-merge request proof

Reports and structured manifests for local tickets live in the state directory outside the repository
(`~/.local/state/t3-workflow/`), not in git.
