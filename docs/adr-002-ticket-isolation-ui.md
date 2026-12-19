# ADR-002: Ticket isolation, blocked evidence and board test gate

Status: accepted (2026-12-19). Spec: `spec/SPEC-ticket-flow-e2e.md`.

## Context

The T-0013/T-0014 incident showed that a shared dirty checkout plus `git add -A` and a branch based
on current HEAD could commit one blocked ticket's work into the next ticket, while `base...HEAD`
attributed earlier branch commits to the new report. T-0013's reviewer transport failure also left
no persisted report/evidence and hid the actual `provider_error` cause. The test-command input was
hidden behind a checkbox and silently defaulted to agent discovery, which made tickets ineligible
for repo-owned-proof auto-merge without saying so.

## Decisions

1. **Clean claim gate, no automatic reset.** A git workspace with uncommitted changes blocks the
   ticket before claim with a readable note. Something else or a human must clean/preserve it; the
   watcher never discards dirty work.
2. **`start_sha` and ticket-owned diff.** Claim records HEAD. Release requires HEAD to still equal
   `start_sha`, creates the branch there, stages the workspace paths reported by `git status -z`,
   and computes the report/PR change set from `start_sha`. Legacy tickets without `start_sha` keep
   the previous base fallback; compare URLs still use the release base branch.
3. **Blocked reports/evidence and reviewer infra retry.** `blocked` moves write the canonical report
   and evidence manifest. Reviewer transport failures preserve sanitized failure detail and retry
   within `verification.maxInfraAttempts` (default 2) before blocking; missing/contradictory verdicts
   and `REJECT` remain non-PASS and separate.
4. **Report truth.** Summary shows effective risk and protected-path reasons (declared tier is kept
   when it differs), verification result and start SHA; test proof is ANSI-free; review findings
   headings are demoted; report markdown/HTML use the same facts.
5. **Visible test gate.** The board always shows the test gate, prefills a safe project default or
   detection, blocks an empty custom command inline, and explicitly labels automatic discovery as
   non-repo-owned and ineligible for auto-merge proof. The server API still treats omitted test_cmd
   as discovery; the board sends the chosen command explicitly.
6. Blocked/in-flight reports are labeled current, not final; done reports are final.

## Consequences

- A stale dirty checkout now blocks progress until cleaned/preserved; this is deliberate safety over
  convenience.
- Per-ticket worktrees registered as T3 projects remain deferred; clean-tree + start SHA is the V2
  equivalent.
- Trust/auto-merge defaults stay T0/off; no production config change is made by this ADR.
