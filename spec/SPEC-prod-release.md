# SPEC — Opt-in post-merge production deploy (prod-release)

Status: implemented
Module: `prod-release` (capability map `spec/capability-map-autonomy.md`)

## Problem

The workflow stopped at requesting a PR/auto-merge. There was no explicit, gated way to
run a project-owned deploy and mandatory post-deploy verification with rollback, while
keeping high-risk changes and unverified states out of production.

## Configuration

`deploy` defaults off:

```json
{
  "enabled": false,
  "minTrust": "T3",
  "timeoutSeconds": 600,
  "verifyTimeoutSeconds": 600,
  "rollbackTimeoutSeconds": 600,
  "projects": {
    "/abs/project": {
      "deployCmd": "…",
      "verifyCmd": "…",
      "rollbackCmd": "…"
    }
  }
}
```

Project lookup matches the ticket project (absolute path or configured title) exactly,
then case-insensitively. Commands are required strings; rollback is optional but its
absence makes a failed deploy/verify terminal `failed` with that reason recorded.

## Gate — `deploy_decision()`

All reasons are reported, deduplicated, never silently ignored:

- `deploy.enabled` must be true.
- `policy.effective_risk(ticket, changed_files, config)` must not be `high` (high risk
  and protected paths never deploy).
- Effective trust must meet `deploy.minTrust` (default `T3`; invalid values fall back).
- The ticket must have an observed merge: `merge_state == merged`, non-empty
  `merged_at` and `merge_commit`.
- Test proof must start with `[PASS]` and `test_cmd` must be repo-owned (never
  auto-discovered).
- Host verification must be recorded as `PASS` with source `host`, with
  `verify_result_baseline` equal to the reviewed `verify_baseline`.
- Independent review must be `ACCEPT`, anchored to a reviewer run (`verify_run_id`) and a
  tree (`verify_baseline`).
- No `requires_approval` ticket, no `forced` event.
- If `policy.eval_required(changed_files, config)`, recorded `eval_result` must be `PASS`.
- Project config must exist with non-empty `deployCmd` and `verifyCmd`.

## Execution — `execute_deploy()`

- Runs `deployCmd` in the project directory with `shell=True`, captured output, timeout.
- On deploy exit 0 runs `verifyCmd` with its own timeout.
- Success (`deploy` and `verify` exit 0) returns `deployed`, exit 0.
- Non-zero, timeout or launch error is a failure. If `rollbackCmd` exists it is run with
  its own timeout: exit 0 → `rolled_back`; failure → `failed`. No rollback command →
  `failed`. The detail records deploy/verify/rollback status and exit/timeout.
- Output is stripped of ANSI/control characters, bounded by `sanitized_tail`, and bounded
  to 4000 characters in the evidence manifest.
- Blocked decisions never execute any command.

## Lifecycle, evidence and recovery

- `watcher.process_deployments()` runs only when `deploy.enabled`; selects `done` tickets
  with `merge_state == merged` and no terminal deploy state (`deployed`, `failed`,
  `rolled_back`, `blocked`).
- It records `deploy-running` before executing and a terminal `deploy-<state>` after.
- A ticket left in `deploy-running` (crash/interruption) is marked `failed` with an
  explicit "not retried automatically" detail; it is never re-executed blindly.
- Store columns: `deploy_state`, `deploy_detail`, `deploy_command`, `deploy_output`,
  `deploy_commit`, `deploy_started_at`, `deploy_finished_at`, `deploy_exit_code`,
  `deploy_attempts`. Manifest gains a `deploy` block; reports include a Deploy summary,
  command, exit/time and tail output.
- Open `GET /api/tickets` exposes deploy state/detail/commit/times/exit/attempts and
  hides `deploy_command` and `deploy_output` (operator command/output).

## Non-goals

- No built-in cloud provider, no secret injection, no automatic retry, no high-risk
  deploy, no automatic enablement from live config.
