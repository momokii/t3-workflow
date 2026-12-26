# Autonomous loop — decisions, limits and evidence

The destination: **a ticket typed by the owner is acknowledged, planned, executed, reviewed by an
independent thread, fixed and re-reviewed until it is right, then finished with a report that reaches
Telegram — without the owner watching.** This page records the decisions that make that true, what is
enforced rather than promised, and what is deliberately out of scope.

## The loop

| Step | Implementation | Evidence on the ticket |
|---|---|---|
| Acknowledge | the watcher claims the ticket and starts/continues the thread; the bridge announces `in-progress` | `claimed` event, Telegram message |
| Plan + execute | one T3 thread with the ticket body as the contract; `thread start` or `thread send` when adopted | `thread` / `continued` events |
| Prove | the host runs `test_cmd` after the thread finishes | `proof` = `[PASS]/[FAIL]` + output tail |
| Independent review | a second thread, fresh context, same harness/model by default | `verify-started`, `verify-accept`/`verify-reject` |
| Repair | findings go into the dev thread, the ticket returns to `in-progress`; testing waits for the next run | `retry`, `continued` |
| Finish | release pushes `ticket/T-xxxx-…`, writes the report | `branch`, `report`, `done` |
| Report | the bridge uploads the markdown report as a Telegram document | `report_path` |
| Next step | owner confirms a real reapply/integrate from a `done` card; watcher drains `next_steps` | `next-step-*` events, follow-up/ticket artifacts, next-step evidence |

## Decisions

1. **Same model for the reviewer by default.** The owner chose "everything the same" for now: a fresh
   context, not a different model. `verification.profile` names another preset when that changes.
2. **The reviewer runs in the project folder**, not a worktree, so it sees the uncommitted work the
   release will commit. The tree fingerprint (`verify_baseline`) is the guard: a verdict that no longer
   matches the tree is refused.
3. **No read-only sandbox exists** in T3 0.1.9 (`docs/readonly-verifier.md`), so enforcement is evidence,
   not permissions: run anchoring, fingerprint, bounded attempts.
4. **Workspace isolation and evidence are enforced.** A ticket claims only a clean git workspace,
   records `start_sha`, and releases only from that base with the ticket's own change set; dirty
   workspaces are refused, never auto-reset. Blocked tickets persist a report/evidence manifest;
   reviewer transport failures retry within `verification.maxInfraAttempts` and keep their cause.
   Retries are bounded and classified (`docs/retry-evidence.md`, `docs/usage.md`): the failure
   class is read from T3's `error` turn item. Transient failures (timeout, connection drop, 429, 5xx,
   DNS) retry with a counter; a usage limit, a context overflow, a missing model and a provider version
   mismatch block at once, because a retry would loop for days. Configuration errors and review
   rejections never retry blindly, and an unselectable ticket or an impossible release blocks instead
   of starving the queue.
5. **The verdict is anchored to a run**: only the last assistant message of `verify_run_id` counts, and
   `runCount > 1` blocks (`docs/verification-assumptions.md`).
6. **Reports are markdown.** Telegram receives the file itself; a PDF renderer is a dependency without
   a need.
7. **PR/auto-merge and post-merge deploy are separate opt-ins.** Release still pushes only the ticket
   branch. With `release.pullRequest.enabled` and an authenticated `gh`, it creates a PR. With
   `release.autoMerge.enabled` it requests GitHub auto-merge only when the V1 risk × trust gate
   passes; both settings default off. After a ticket is `done` with a PR URL, `release.mergePoll`
   observes GitHub and records `pending|merged|closed|conflict|checks_failed|blocked`, sending
   bounded conflict/failed-check feedback to the dev thread without moving the ticket out of `done`.
   An explicit opt-in deploy (`deploy.enabled=false` by default, `minTrust=T3`) runs project-owned
   `deployCmd` then mandatory `verifyCmd`, with optional `rollbackCmd`; high-risk/protected paths
   never deploy, interrupted deploys are not retried automatically, and no production target or
   secret manager is built in. A separate owner-triggered **Next step** action can reapply a done
   ticket as a linked ready follow-up or integrate a clean single commit through a temp
   worktree/test/review; direct base push is opt-in (`nextStep.directBasePush`, default false) and
   requires typed confirmation.

## What is enforced vs. promised

Enforced in code and tests: the state machine, the atomic claim, the exit-code test gate, the verdict
parse and its run anchor, the fingerprint guard, the host verification gate (source/baseline/exit),
the bounded counters, merge polling/classification, the deploy gate/verify/rollback rules, and the
report/evidence files.

Prompted, not enforced: the quality of the dev agent's plan, the reviewer's judgement, and the model's
willingness to keep the verdict on its own line (tolerated decorations are listed in
`docs/verification-assumptions.md`).

## Evidence: one real end-to-end run

`T-0004` ("Add greet() with a unittest") ran on a throwaway T3 project with a local bare remote:

| Step | Observed |
|---|---|
| ack | ticket claimed, thread `mcp:33273dcf…` created |
| execute | the thread wrote `greet.py` and `tests/test_greet.py` and finished |
| proof | `python3 -m unittest discover -s tests -q` → `[PASS]`, 2 tests |
| review | reviewer `mcp:6f1d96ab…`, same model, verdict `ACCEPT` on attempt 1, findings cite `greet.py:1-2` |
| finish | branch `ticket/t-0004-add-greet-with-a-unittest` pushed to the bare origin, `done` |
| report | `reports/T-0004.md` with the review section; delivered to Telegram as a document |

The run caught a real bug that no hermetic test could: the service calls `sync_threads()` without a
runner, and that `None` reached `thread_show()`, crashing the watcher. Fixed, with a regression test.
That is the argument for running the loop on real work before trusting it.

Later live pilot `T-0023` on the disposable repo exercised the newer gates end to end: host
verification PASS (`source=host`, exit 0, matching baseline), PR #5 created and auto-merged, merge
polling recorded the real merge commit/time, and the opt-in deploy stage ran its synthetic
project-owned deploy/verify commands successfully. Details and remaining production gaps are in
[readiness-live-pilot-research.md](readiness-live-pilot-research.md).

## Report delivery (the "PDF" question)

The report is written twice on `done`: `T-xxxx.md` (canonical) and `T-xxxx.html` (a standalone page with
the same facts, verdict and history), and Telegram receives the HTML page. That is the lightweight,
proper report; a PDF would need a renderer this repository does not carry. Reports written before the
page existed are still readable — the board falls back to the markdown. An optional external
Playwright/Chromium smoke test runs the board UI at 390/768/1280/1366/1440 (`docs/browser-smoke.md`);
it is not in `make check` and never mutates live tickets. Deleting a ticket cannot delete a T3 thread:
only `t3 project remove --force` deletes threads, which is why that action is project-wide and
typed-confirmation only.

## Risk × trust + evidence + eval + PR/auto-merge (V1)

The V1 contract is in `spec/SPEC-risk-trust-v1.md` and the decision record is
`docs/adr-001-risk-trust-v1.md`.

- **Risk tier** `low|medium|high` defaults to `high`; protected paths force high. High never
  auto-merges.
- **Trust level** `T0..T4` is owned by config per project/flow (`trust.projects`) and stored as a
  ticket snapshot that may lower, never raise, the project level. Promotion is manual:
  `tickets/cli.py trust --project <name> --level <T> --reason "..."` updates config and writes a
  `trust_audit` row. No automatic promotion from PR/agent counts. Promotion applies to newly
  created tickets; existing tickets keep their snapshot until edited (`--trust-level`) because a
  ticket can lower but never raise the project level.
- **Matrix**: low auto-merges at T2+, medium at T3+; auto-merge is default off and requires a PR.
  It also requires a repo-owned `test_cmd` (auto-discovery never counts), `[PASS]` proof,
  host-sourced verification result `PASS` anchored to the reviewed tree (`verify_result_source=host`,
  `verify_result_baseline == verify_baseline`), reviewer `VERDICT: ACCEPT` anchored to run/tree, no
  approval/forced move, and eval PASS for `AGENTS.md`, `.agents/**`, `skills/**`, `prompts/**`,
  `docs/features/**` or `evals/**` (or configured `evals.requiredPaths`).
- **Verification gate** (`tickets/verify_gate.py`): after reviewer `ACCEPT` and before release the
  watcher runs the repo-owned `test_cmd` once on the reviewed tree and records `PASS|FAIL|BLOCKED`
  with source `host`, command, exit code, duration, baseline, timestamp and sanitized output.
  `PASS` requires exit 0 and unchanged before/after fingerprints; `FAIL` bounces to dev within
  `retry.maxTestAttempts` then blocks; `BLOCKED` (missing/auto-discovered command, missing anchor,
  changed tree, timeout or launch error) blocks and is never PASS. Manual
  `tickets/cli.py verify-result` records source `manual` and is retained for legacy/inspection but is
  never enough for auto-merge. Reviewer `ACCEPT|REJECT` stays separate; rework clears stale state.
- **Evidence** is a structured manifest in `T3_EVIDENCE_DIR` with commit/files, proof,
  verification, reviewer model/thread/tree, eval and artifact paths/hashes. Missing artifacts have
  no hash; agent prose stays in Result.
- **Eval** is required for `AGENTS.md`, `.agents/**`, `skills/**`, `prompts/**`, `docs/features/**`
  or `evals/**` changes (or configured `evals.requiredPaths`): `evals/` has broken/working/
  missing fixtures and a frozen holdout key outside the worker workspace; `tickets/eval_gate.py` rejects wrong verdicts, hard
  failures, incomplete rubric, over-budget runs and (by default) a same-model judge. 10/10 is not
  certification.
- **PR/auto-merge** uses `tickets/github.py` (production `gh`, tests fake). It calls
  `gh pr merge --auto`; never pushes base and never merges locally. GitHub rulesets/required checks
  remain the operator's responsibility. Metrics are event/ticket aggregates; token/cost is not
  invented.

## Out of scope for this effort

Per-ticket git worktrees registered as separate T3 projects (clean-tree + start SHA is the V2
guard; transient Next step integration worktrees are implemented), automatic cleanup of dirty
workspaces, built-in production targets/environments/secrets/canary/automatic rollout platform,
deploy pipelines beyond the generic opt-in project-owned commands, automated trust promotion,
GitHub ruleset provisioning, automatic conflict resolution/PR branch update, read-only sandbox,
token/cost accounting (T3 exposes cumulative counters only), per-ticket model options (no CLI flag),
image attachments (`thread send` is text), and a required browser test in CI (the optional smoke is
documented in `docs/browser-smoke.md`).
