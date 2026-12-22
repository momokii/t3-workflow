# Next actions after gh research (read-only)

Measured 2026-12-21 on `main` `f14f4ef`; no secrets reproduced. Citations inline.

Post-research updates (2026-12-22): T-0011 evidence backup landed, live T-0008/T-0009 proofs are recorded in `docs/t-0008-live-gh-evidence.md` and `docs/t-0009-live-ruleset.md`; the matrix below remains the 2026-12-21 measurement.

## 1. Readiness matrix vs previous recommendations

| Recommendation / item | Status | Evidence | Still missing |
|---|---|---|---|
| Agent Next step V1 (candidate engine, `next_steps`, watcher executor, token-gated API/UI) | **Done/verified** | Commits `720c3e8`, `12780cf`; `spec/SPEC-agent-next-step.md:3,326-333`; `tickets/next_step.py:123-260`; `watcher.py:1281-1642`; live `next_steps` row `T-0019`→`T-0020`; live `T-0020` `next_step_reason` explains no path | Nothing for V1; unavailable clean-branch integration needs PR/auto-merge or `directBasePush` (`tickets/next_step.py:170-183`) |
| Board shelf-band layout + flow rail + unavailable reason | **Done/verified** | Commit `12780cf`; `docs/e2e-flow.md:108-111`; `docs/ui-ratio-e2e-docs-research.md:120-129`; live smoke 20/20 at 390/768/1280/1366/1440; `T-0020` reason present | No `ui-queue` sort/filter (`spec/capability-map-autonomy.md:22`) |
| E2E docs, diagrams, screenshots, doc tests | **Done** | Commit `1e609f7`; `docs/e2e-flow.md`; 4 SVGs + shots; `tests/test_docs.py:345-379` | Stale sentences: `docs/e2e-flow.md:161` says “`gh` absent”; `spec/SPEC-agent-next-step.md:49-52` describes pre-feature UI |
| `gh` installed, authenticated, on service PATH | **Done/verified** | `gh` 2.108.0 at `~/.local/bin/gh`; auth `momokii`, scopes `gist,read:org,repo`; live units `t3-board.service:9`, `t3-watcher.service:13` include `~/.local/bin`; fix `f14f4ef` | Repo `allow_auto_merge` still `false` on `t3-workflow` and `boxbox-replay` (live `gh api`) |
| T-0018 merged into BoxBox | **Done** | `boxbox-replay` `main` = `a421c3f`; `T-0018` evidence `evidence/T-0018.json` | — |
| T-0020 result | **Done, NOT merged** | Branch `ticket/t-0020-...` = `0455d82`, one commit ahead of `main` `a421c3f`; report `reports/T-0020.md:78-80,173-181` shows `./scripts/test.sh` PASS (106 pytest + 109 vitest), ruff clean, reviewer `ACCEPT`; `verify_result` empty; no PR; BoxBox `main` unchanged | Owner merge of `0455d82`; no auto-merge/PR path on BoxBox |
| Hermetic tests + browser smoke | **Done** | `make check`: 417 tests OK (2 skipped) + 27 bridge tests OK; live smoke: 20 checks passed | Smoke remains optional and not in CI (`docs/browser-smoke.md:7-9`) |
| T-0008 live PR/auto-merge proof | **Not done** | `gh` ready; ticket `backlog`; no disposable repo/pilot evidence | Owner approval to create disposable repo and run pilot |
| T-0009 ruleset/required check on `main` | **Not done** | `gh api repos/momokii/t3-workflow/rulesets` → `[]` (0); branch protection → 404 “Branch not protected”; `rules/branches/main` → `[]` | Ruleset requiring PR + `check`, no bypass; probe PR stays unmerged while check pending/failing |
| T-0010 flags/trust promotion | **Not done** | Live config has no `release.pullRequest`, `release.autoMerge`, `risk`, `trust`, `nextStep` keys → policy defaults off/high/T0 (`tickets/policy.py:88-104,249-285`); `trust_audit` empty; `verify_result` empty on all 9 done tickets | Enable flags, set repo `allow_auto_merge=true`, promote trust, run acceptance ticket |
| T-0011 evidence in backups | **Not done** | `tickets/backup.py:34-38` families are only db/reports/attachments/audit; docs say evidence excluded (`docs/operations.md:125-137`); latest snapshot `tickets-20261220-202451.sqlite`; `/healthz` backup age 72164s | Add evidence family, restore, retention, tests |
| T-0012 external pilot | **Not done** | Ticket `backlog`; body asks to run P1–P4/E1 without umbrella-only wording; `docs/cross-repo-validation-research.md:33-37,79-88` requires disposable repo and rewording | Owner-run umbrella checklist; real P1–P4/E1 tickets in disposable project |
| T-0013 BoxBox DATA-01 | **Backlog, unrelated** | `T-0013` backlog, `verify_verdict=FAILED`; `spec/capability-map-autonomy.md:35` says not in initiative | Separate owner decision |
| `verify-gate` automation | **Missing/new ticket** | `verify-result` is CLI-only (`tickets/cli.py:217,321-322`; only non-test writer); watcher never writes PASS (`docs/e2e-flow.md:82-87`); all 9 done tickets empty | New ticket/spec; cannot auto-merge without honest PASS |
| Merge polling/post-merge, prod deploy/rollback, durable worker, observability/SLO, `ui-queue`, `ui-e2e` | **Missing/deferred** | `docs/e2e-flow.md:56-58,185-192`; `spec/capability-map-autonomy.md:16-27`; `docs/e2e-dashboard-gaps-research.md:193-199` | New specs/tickets; no deploy code |

**Answer to “is everything set up as recommended?” — No, not fully.** Implementation is verified: Next step, shelf-band UI, E2E docs/diagrams/screenshots, `gh` install/auth/PATH, T-0018 merge, T-0020 clean reapply, and tests. Live configuration/operational proof are not: `allow_auto_merge=false`, rulesets 0, flags off, trust T0, `verify_result` empty, T-0020 unmerged, no pilot. Those are owner-gated external actions, not code gaps.

## 2. Current real state evidence

- **Repo:** `main` `f14f4ef` clean; `origin/main` same (`git ls-remote origin refs/heads/main`). Recent: `f14f4ef` PATH, `1e609f7` docs, `12780cf` UI, `720c3e8` Next step.
- **Live services:** `GET /healthz` → `status=ok`, 15 tickets (6 backlog/9 done), heartbeat 8s, pending approvals 0, backup age 72164s; `t3-board.service`, `t3-watcher.service`, `t3-backup.timer` active.
- **Config (safe fields only):** `release={enabled:true,remote:"origin",mode:"branch"}`; no `pullRequest`/`autoMerge`/`nextStep`/`risk`/`trust`; `watcher={enabled:true,intervalSeconds:120,maxConcurrent:1}`; `verification={enabled:true,maxAttempts:2,timeoutMinutes:20,maxDiffBytes:60000}`; `retry={maxThreadAttempts:3,maxTestAttempts:3,maxQuotaAttempts:3,quotaBackoffMinutes:60}`. Defaults: `tickets/policy.py:88-104`, `config.example.json:19-28,50-53`.
- **Tickets:** 15 rows: 6 backlog (`T-0008`–`T-0013`), 9 done (`T-0001`, `T-0002`, `T-0014`–`T-0020`). All 9 done have `verify_result=""`; no `verify-result` event exists. `T-0019` next-step row: `state=done`, base `a421c3f`, source `a0c7e05`, follow-up `T-0020`, report/evidence `T-0019.next-step-1.*`. `T-0020`: `done`, risk low/T0, start `a421c3f`, commit `0455d82`, branch pushed, reviewer `ACCEPT`, `verify_result=""`, `next_step_reason="clean branch is ready to integrate, but PR/auto-merge is not configured and nextStep.directBasePush is false"`.
- **GitHub (read-only):** `momokii/t3-workflow` → default `main`, public/admin, `allow_auto_merge:false`, `delete_branch_on_merge:false`; rulesets `[]`; branch protection 404; `rules/branches/main` `[]`; `gh pr list --state all` → `[]`. BoxBox: `main` `a421c3f`, `allow_auto_merge:false`, rulesets `[]`, PRs `[]`; T-0020 branch `0455d82` is clean and one commit ahead.
- **Docs/backup:** `tickets/backup.py:34-38` has four families; `docs/operations.md:134-137` says evidence manifests are not copied; `evidence/` has `T-0014..T-0020.json` plus `T-0019.next-step-1.json`, none in snapshots. `docs/e2e-flow.md:161` is stale on `gh`; `spec/SPEC-agent-next-step.md:49-52` is stale on pre-feature behavior.

## 3. Prioritized next actions (owner/approval gates + commands)

1. **P0 — Merge T-0020 (owner, external BoxBox repo; no code).** `0455d82` is a clean single commit on `a421c3f`, tests PASS, reviewer ACCEPT; BoxBox has no PR/ruleset/auto-merge. Suggested owner commands:
   ```bash
   git -C .../boxbox-replay log --oneline main..ticket/t-0020-reapply-t-0019-boxbox-avoid-repeated-ups
   gh pr create -R momokii/boxbox-replay --base main \
     --head ticket/t-0020-reapply-t-0019-boxbox-avoid-repeated-ups \
     --title "T-0020: reapply T-0019" --body-file ~/.local/state/t3-workflow/reports/T-0020.pr.md
   gh pr merge -R momokii/boxbox-replay <PR-number> --merge
   git -C .../boxbox-replay ls-remote origin refs/heads/main
   ```
   Approval required for PR/merge (mutating GitHub). Done means pushed branch, not merged (`docs/e2e-flow.md:56-58`).
2. **P0 — T-0008 disposable pilot can proceed now, but creating the repo is an external action needing owner approval.** `gh` is authenticated with `repo` scope. Use a public synthetic repo, enable auto-merge, add ruleset requiring PR + check `check`, register with `t3 project add`, and use isolated config/state (`docs/cross-repo-validation-research.md:33-37,72-80`; `docs/e2e-setup-testing-research.md:21`). Sketch:
   ```bash
   gh repo create <owner>/<disposable> --public --add-readme
   gh api -X PATCH repos/<owner>/<disposable> -f allow_auto_merge=true
   t3 project add /abs/path --title <disposable>
   T3_WORKFLOW_CONFIG=/tmp/pilot/config.json T3_TICKETS_DB=/tmp/pilot/tickets.sqlite \
   T3_REPORTS_DIR=/tmp/pilot/reports T3_EVIDENCE_DIR=/tmp/pilot/evidence \
   python3 watcher.py --config /tmp/pilot/config.json --db /tmp/pilot/tickets.sqlite --loop
   ```
   Run P1 twice, P2 protected/high, P3 failing test, P4 BLOCKED, E1 eval; record PR URL, `auto_merge_status=requested`, `gh pr view --json mergedAt,mergeCommit,statusCheckRollup`, manifests, ruleset ID, eval report (`docs/testing-solidity-research.md:19-26,37-40`). Keep production config/state untouched; fix T-0012 wording to owner-run umbrella (`docs/cross-repo-validation-research.md:82-88`).
3. **P0 — T-0009 ruleset on `t3-workflow` `main` (owner/admin, mutating GitHub).** Add ruleset requiring PR + required status check `check`, block force-push/deletion, no bypass; `.github/workflows/check.yml` already defines job `check`. Also set `allow_auto_merge=true` before T-0010:
   ```bash
   gh api -X PATCH repos/momokii/t3-workflow -f allow_auto_merge=true
   gh api -X POST repos/momokii/t3-workflow/rulesets --input ruleset.json
   gh api repos/momokii/t3-workflow/rulesets
   gh pr list -R momokii/t3-workflow --state all
   ```
   Acceptance: probe branch/PR cannot merge while `check` is pending/failing; record ruleset ID/URL (`docs/testing-solidity-research.md:38`).
4. **P0 — New ticket/spec for `verify-gate` (owner approves policy/spec; touches AGENTS invariant 16).** Automate honest `PASS|FAIL|BLOCKED` distinct from reviewer `ACCEPT`; do not let watcher manufacture PASS (`docs/e2e-flow.md:82-87`; `spec/capability-map-autonomy.md:16,36-38`).
5. **P1 — T-0011 evidence backup (code, can ship now; no external approval).** Add `evidence` family to `tickets/backup.py:34-38`, source/restore/retention, hermetic tests; close only when snapshot contains `evidence/T-*.json` and `*.next-step-N.json`, restore copies them, retention bounded (`docs/testing-solidity-research.md:36`; `docs/operations.md:134-137`).
6. **P1 — T-0010 last (owner, after T-0009/T-0011/T-0012/E1 and `allow_auto_merge=true`).** Enable `release.pullRequest.enabled` and `release.autoMerge.enabled`; promote trust via `python3 tickets/cli.py trust --project <project> --level T2 --reason "..."`; run one low-risk acceptance ticket; observe check + `mergedAt`; never high risk (`tickets/policy.py:249-285`; `docs/usage.md:524-528`; `docs/testing-solidity-research.md:39-40`).
7. **P1 — New specs/tickets:** merge polling/conflict/failed-check handling + post-merge verification; `prod-release` (explicit stop-at-merge ADR vs deploy/rollback); `durable-worker`; observability/SLO; `ui-queue`; `ui-e2e` (`spec/capability-map-autonomy.md:16-27`; `docs/e2e-dashboard-gaps-research.md:193-199`).
8. **P2 — T-0013** unrelated BoxBox DATA-01 stays backlog/separate decision (`spec/capability-map-autonomy.md:35`). Minor doc cleanup for `docs/e2e-flow.md:161` and `spec/SPEC-agent-next-step.md:49-52`.

## 4. Verification commands now and evidence per next step

- **Ran now:** `make check` → 417 tests OK (2 skipped) + 27 bridge OK. **Browser smoke ran now:** `T3_BASE_URL=http://100.124.184.116:8787 T3_REPORT_TICKET=T-0020 T3_CHROME=... NODE_PATH=... node tests/browser/smoke.js` → 20 checks passed at 390/768/1280/1366/1440. Proves hermetic code/docs/tests and current UI/Next step preview, not live merge proof.
- **Live GitHub now:** `command -v gh && gh auth status`; `gh repo view momokii/t3-workflow --json defaultBranchRef`; `gh api repos/momokii/t3-workflow --jq '{default_branch,allow_auto_merge}'`; `gh api repos/momokii/t3-workflow/rulesets`; `gh api repos/momokii/t3-workflow/branches/main/protection`; `gh pr list -R momokii/t3-workflow --state all`. Currently: `allow_auto_merge=false`, rulesets `[]`, protection 404, PRs `[]`. After T-0009/T-0010 expect `allow_auto_merge=true` and an active ruleset.
- **Live board now:** `curl -sS http://100.124.184.116:8787/healthz`; `curl -sS .../api/tickets`; `python3 tickets/cli.py trust --project <project> --show`. Currently 15 tickets (6 backlog/9 done), all 9 done `verify_result=""`, trust audit empty; after T-0010 expect a trust audit row and a real acceptance ticket.
- **T-0020 merge:** `git -C .../boxbox-replay log --oneline main..ticket/t-0020-...` (one commit) and `git ls-remote origin refs/heads/main` (new SHA after merge).
- **T-0008 evidence:** report + `evidence/T-xxxx.json` with PR URL/number, `auto_merge.status=requested`, P2 `skipped`, P3 blocked, P4 BLOCKED; `gh pr view <n> -R <disposable> --json mergedAt,mergeCommit,statusCheckRollup` shows merge only after `check` passes; E1 eval JSON + negative report.
- **T-0009 evidence:** ruleset JSON/URL, required check `check`, no bypass; probe PR unmerged while check pending/failing.
- **T-0010 evidence:** config diff, `trust_audit` row, report/manifest, PR URL, `/metrics` delta, observed `mergedAt`; never high-risk auto-merge.
- **T-0011 evidence:** `python3 -m unittest tests.test_backup -v`; snapshot includes `evidence/`; restore drill copies manifests.
- **verify-gate evidence:** tests for PASS/FAIL/BLOCKED and watcher recording; `python3 -m unittest tests.test_gate_store tests.test_cli_gate tests.test_release -v`; `make check` (`docs/e2e-dashboard-gaps-research.md:192`).
