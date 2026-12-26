# Spec: Risk tier × trust level, evidence, eval gate and PR/auto-merge — V1

Status: implemented (2026-12-15; tests and CLI evidence green; no deploy code)
Delta: `spec/SPEC-verify-gate.md` (implemented 2026-12-24) automates the host verification gate
(`PASS|FAIL|BLOCKED` with source `host` and reviewed-tree baseline); manual CLI stays source `manual`.
Source research: `sdlc-superintelligence-2026-12-15.md`,
`sdlc-trust-curve-gabungan-2026-12-15.md` (both 2026-12-15).

## Objective

Let low/medium reversible ticket changes reach automated verification and auto-merge when the
ticket's risk tier and a repo/flow trust level earned from evidence permit it. High-risk,
irreversible, security/legal and ambiguous changes stay human-gated. Auto-deploy is out of scope.

V1 is a control/evidence plane: it records decisions, produces a structured evidence bundle and
asks GitHub to create/auto-merge a PR. It never pushes the base branch, never deploys, and never
claims zero bugs.

## Capability Map

| Module id | Responsibility | Depends on |
|---|---|---|
| `policy` | risk tier, protected paths, trust level, auto-merge decision | store/config |
| `verify` | repo-owned verify command; PASS/FAIL/BLOCKED verification result | policy/store |
| `evidence` | structured manifest, artifact hashes, report Evidence | store/verify |
| `eval` | minimal eval harness and eval gate for `AGENTS.md`/`.agents/**`, `skills/**`, `prompts/**`, `docs/features/**`, `evals/**` (or configured `evals.requiredPaths`) changes | store/config |
| `pr` | GitHub PR creation and auto-merge adapter (`gh`, fake in tests) | policy/evidence |
| `metrics` | event-derived wall-clock/attempt/block/retry/eval/reviewer evidence | store/server |
| `docs` | README, AGENTS, autonomy, usage, report structure, config, ADR | all |

Build order: `policy` → `verify` → `evidence` → `eval` → `pr` → `metrics` → `docs`.

## Commands

```bash
make check
python3 tickets/cli.py risk T-0001 low
python3 tickets/cli.py verify-result T-0001 PASS --details "fixture + build match"
python3 tickets/cli.py artifact T-0001 --type screenshot --path ./shot.png --produced-by browser
python3 tickets/cli.py eval-result T-0001 --file eval.json
python3 tickets/cli.py trust --project t3-workflow --level T2 --reason "manual promotion"
python3 evals/run_eval.py --report eval.json
```

## Project Structure

- `tickets/policy.py` — risk/trust/eval matrix and pure policy helpers.
- `tickets/evidence.py` — manifest writer/reader, SHA-256 artifact hashing, report projection.
- `tickets/eval_gate.py` — validates an eval report against rubric/budget/holdout rules.
- `tickets/github.py` — PR/auto-merge adapter seam; production `gh` adapter and test fake.
- `evals/` — fixture cases, rubric, holdout key and runner.
- `tickets/store.py` — additive schema/fields, events, report sections.
- `watcher.py` — release integration, verification result gate, PR/auto-merge request.
- `tests/` — pure policy, eval, evidence, fake adapter integration.

## Code Style

Follow existing stdlib Python 3.12 style: typed pure helpers, narrow seams, no third-party imports.
Example:

```python
def auto_merge_decision(ticket: dict, files: list[dict], config: dict) -> PolicyDecision:
    tier = effective_risk(ticket, files, config)
    if tier.tier == "high":
        return PolicyDecision(False, ["high risk never auto-merges"], tier, ...)
```

## Testing Strategy

- Pure tests for risk tier validation, protected paths, trust matrix, repo-owned verify command,
  verification PASS/FAIL/BLOCKED and auto-merge off-by-default.
- Eval tests: broken must FAIL, working PASS, missing BLOCKED, holdout outside worker, rubric
  hard failures, budget/rounds/workers/judge checks.
- Evidence tests: manifest has four families, deterministic SHA-256, missing artifact is empty
  hash (not fabricated), report separates Evidence from Result.
- PR tests use a fake adapter; assert branch/base, no base push, auto-merge only via adapter, and
  high-risk/medium-T2/low-T1/autoMerge-disabled all refuse.
- `make check` remains the gate; browser smoke remains optional.

## Boundaries

- Always: `make check` before commits; tests hermetic; never write to T3's DB; never push base.
- Ask first: schema-breaking changes, new dependency, changing existing security invariants.
- Never: auto-deploy, auto-merge high-risk, let auto-discovery be auto-merge proof, invent token/cost
  data, claim a different-model reviewer is a guarantee, or modify fixtures to pass.

## Success Criteria

1. `risk_tier` (`low|medium|high`) and `trust_level` (`T0..T4`) are validated on ticket creation/edit,
   default conservatively (`high`, configured trust default `T0`), and exposed in API/report.
2. Protected paths force effective high risk; auto-merge decision refuses high, low below T2,
   medium below T3, unknown/uncaptured change sets, auto-discovery proofs, missing reviewer
   ACCEPT/PASS verification, or missing required eval; `release.autoMerge.enabled` defaults false.
3. Auto mode requires a repo-owned `test_cmd` (non-empty, not agent-discovered); auto-discovery is
   only a manual fallback.
4. Verification result supports `PASS|FAIL|BLOCKED`; BLOCKED never advances to release/auto-merge.
5. Evidence manifest is written under the state evidence directory with commit SHA, changed files,
   verify command/result, reviewer verdict/model/tree, verification result, eval result and artifact
   paths/hashes; report has a structured Evidence section separate from Result.
6. `evals/` has broken/working/missing fixtures, holdout key, rubric 0–2, hard-failure rejection,
   bounded rounds/workers/minutes, optional different-model judge; eval required for skill/rule/
   prompt/feature-map changes.
7. PR creation uses `gh` behind an adapter; auto-merge uses GitHub auto-merge (`gh pr merge --auto`),
   never direct push to base; default off. No deploy code exists.
8. Metrics expose event-derived wall-clock/attempt/blocked/retry/eval/auto-merge counts; absent
   token/cost data is shown as unavailable, never invented.
9. README, AGENTS.md, autonomy, usage, report structure, config example and ADR document the
   contract and limitations.

## Out of Scope (Deferred)

- Auto-deploy production, canary/rollback platform and deployment pipelines.
- Reading T3 token/cost fields not exposed by T3 CLI.
- GitHub ruleset creation/branch-protection provisioning (operator must configure it).
- Read-only sandbox or worktree isolation for reviewers.
- Claiming zero bugs or certifying 10/10 eval as production quality.

## Open Questions

- Resolved conservatively: trust is config/project-owned and stored as a ticket snapshot; a ticket
  can lower but never raise the project level. Promotion is a manual CLI/config action with an
  append-only `trust` event.
- Resolved conservatively: auto-merge requires `verify_result == PASS` and reviewer
  `VERDICT: ACCEPT`; no verification result means no auto-merge.
