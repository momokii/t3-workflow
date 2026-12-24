# ADR-001: Risk tier × trust level, evidence, eval gate and PR/auto-merge (V1)

Status: accepted (2026-12-15). Spec: `spec/SPEC-risk-trust-v1.md`.

## Context

The 2026-12-15 research (`sdlc-superintelligence-2026-12-15.md`,
`sdlc-trust-curve-gabungan-2026-12-15.md`) found that the loop already proves test exit codes
and anchors review verdicts, but has no risk/trust gate, no structured evidence bundle, no eval
harness and no PR/merge step. The owner approved a V1 that stays a control/evidence plane and
does not deploy.

## Decisions

1. **Risk tier** is `low|medium|high`; unknown or omitted defaults to `high`. Protected paths
   (`.github/**`, `Dockerfile`, `docker-compose.yml`, `deploy/**`, `migrations/**`, `auth/**`,
   `payment/**`, `**/.env*`, config/cloudbuild) raise an effective ticket tier to high. High is
   never auto-merged.
2. **Trust level** is `T0..T4` per project/flow in config (`trust.default`, `trust.projects`).
   A ticket stores a snapshot and may lower, never raise, the project level. Promotion is a
   manual `tickets/cli.py trust --project … --level … --reason …` action with a `trust_audit`
   row; there is no automatic promotion from PR/agent counts.
3. **Auto-merge matrix**: low needs T2+, medium needs T3+; `release.autoMerge.enabled` and
   `release.pullRequest.enabled` both default false. Auto-merge requires a repo-owned
   `test_cmd` (not agent-discovered), `[PASS]` proof, a recorded commit/change set, verification
   result `PASS`, reviewer `VERDICT: ACCEPT` anchored to a run/tree, no forced move/approval, and a
   passing eval when skill/rule/prompt/feature-map paths changed.
4. **Verification result** is separate from reviewer verdict: `PASS|FAIL|BLOCKED` is recorded by
   `tickets/cli.py verify-result` (source `manual`) and, since the `SPEC-verify-gate.md` delta, by
   the watcher host gate after reviewer `ACCEPT` (source `host`, anchored to the reviewed tree).
   `BLOCKED` is never treated as PASS; release refuses `FAIL`/`BLOCKED` results.
5. **Evidence manifest** (`tickets/evidence.py`) is written at release to
   `T3_EVIDENCE_DIR/T-xxxx.json` (or the reports sibling in tests), with commit/branch/files,
   verify command/result, test proof, verification/reviewer facts, eval result, artifacts and
   SHA-256 hashes. Missing artifacts get an empty hash, never invented bytes. The report keeps
   Result (agent prose) separate from Evidence (host/CI/artifact record).
6. **Eval gate** (`evals/`, `tickets/eval_gate.py`): broken must FAIL, working PASS, missing
   BLOCKED, holdout checked against a frozen key outside the worker workspace; rubric 0–2 with
   10/10 required; hard failures
   never waived; 3 rounds/2 workers/30 minutes default; different-model judge by default.
   A 10/10 result is evidence for those cases, not certification.
7. **PR/auto-merge adapter** (`tickets/github.py`): production calls `gh`; tests use a fake.
   Release still pushes only `ticket/T-xxxx-*`; it never pushes base. Auto-merge requests
   GitHub's own `gh pr merge --auto`, not a direct push or local merge. No deploy code exists.
8. **Metrics** in `/metrics` are event/ticket aggregates: event kinds, blocked count, attempts,
   wall-clock recorded at release, eval/auto-merge status, and manual false-accept evidence.
   Token/cost is not available from the current provider path and is not invented.

## Consequences and limitations

- Existing tickets default to risk `high` and trust from config; they do not auto-merge until a
  human sets a lower risk / repo trust and records verification/eval evidence.
- Auto-merge is an asynchronous request to GitHub; this repository does not poll merge state or
  create rulesets/branch protection.
- Reviewer still runs in the project folder without a read-only sandbox; tree fingerprint and
  run anchor remain the guards. Different-model reviewing is configured via
  `verification.profile` and is not a guarantee against blind spots.
- Auto-deploy, canary/rollback and token/cost accounting remain out of scope.
