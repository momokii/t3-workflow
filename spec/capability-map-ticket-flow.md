# Capability Map: Ticket isolation, blocked reports and board flow (V2)

| Module id | Responsibility | Depends on |
|---|---|---|
| `isolation` | clean-tree claim gate, start SHA, base branch, explicit staging, ticket-owned change set | — |
| `blocked-report` | blocked report/evidence, reviewer infra detail + bounded retry | `isolation` |
| `report-truth` | effective risk + reasons, diff attribution, ANSI-free proof, verification state | `isolation`, `blocked-report` |
| `board-flow` | visible test gate, project prefill, honest labels/copy, accessible controls | `report-truth` |
| `docs` | owner docs and ADR updates | all |

Build order: `isolation` → `blocked-report` → `report-truth` → `board-flow` → `docs`.
Spec: `spec/SPEC-ticket-flow-e2e.md`.
