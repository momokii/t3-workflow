# Next actions: T-0013 / T-0014 (read-only research)

Sources: `~/.local/state/t3-workflow/tickets.sqlite` (`mode=ro`), `~/.config/t3-workflow/config.json`, board read-only GET, `boxbox-replay` git, `t3-workflow` source. Audit baseline: `docs/ticket-run-audit-research.md:7-23,41`.

## 1. Current state and immediate action

- **T-0013** = `blocked`, no branch, no report/evidence (`report_path=""`, `evidence_path=""`), `thread_id` `mcp:7a8a7ef2…`, `retry_after=""`. Its code exists only inside `ba9c656` (audit `:23`).
- **T-0014** = `done` (terminal, `store.py:48`), branch `ticket/t-0014-boxbox-sec-12-ttl-refresh-for-per-year-s` at `ba9c656`, pushed to `origin`, report `/home/kelanach/.local/state/t3-workflow/reports/T-0014.md`, manifest `evidence/T-0014.json`. No PR was created (`release` config has mode `branch` only; report/PR shows compare URL).
- **T-0018** = `backlog`, `high` risk/T0; acceptance requires preserving `ba9c656` as quarantine evidence, not merging it, creating a clean SEC-12-only branch from a recorded clean base, running `./scripts/test.sh` + ruff, and deciding T-0013 separately (ticket body in `tickets.sqlite`).
- **Now:** park T-0013 (leave blocked or move to `backlog`); quarantine T-0014 (keep branch/push/report, do not merge or delete). Do not start a clean rerun yet.

## 2. Clicking Ready/retry on T-0013: unsafe

`blocked → ready` is legal (`tickets/store.py:41-47`), but `move()` only changes status/note/retry_after/test_discovery; it never clears `thread_id` (`store.py:528-535`). `run_once()` sees the existing `thread_id` and sends the prompt to the old T-0013 thread instead of starting fresh (`watcher.py:452-471`). That thread works in the shared checkout, currently clean on `ticket/t-0014` (`git status --porcelain` empty, HEAD `ba9c656`). At release, `watcher.py:599-608` branches from current HEAD and `git add -A` stages everything, then commits (`:620`) and reports `diff main...HEAD` (`:631`), repeating contamination. Board answer route also flips blocked→ready (`board/server.py:1176-1177`); do not answer that thread.

- **Delete?** No. `store.delete()` writes a report then removes the row/dev_outcomes while keeping a snapshot event (`store.py:611-625`); deleting loses the T-0013 decision record and is not required.
- **Recommended:** move T-0013 to `backlog` with a park note (keeps row/events/thread_id; watcher only claims `ready`, `store.py:1159-1161`). Leaving `blocked` is also safe because `retry_after=""` means no auto-release (`store.py:767-770`). A later clean rerun must not reuse the old thread/ticket as-is.

## 3. T-0014 branch decision

**Quarantine/keep for audit — do not merge, do not delete.** Preserve local/remote `ba9c656` and report. `git show --stat ba9c656` shows 18 files including T-0013’s `analysis.py`, `api/main.py`, `tests/test_analysis.py`, `tests/test_api.py`, V5 docs, two TSX; parent is T-0002 `be3314e` (`git rev-parse be3314e^` = `main` `9dd259f`). Compare `main...ticket/t-0014` adds all 22 files incl. T-0002 work (audit `:10`). No PR/auto-merge is configured; do not open the compare URL as a merge. T-0018 already mandates this quarantine and clean replacement.

## 4. Safe sequence and do-not-touch

1. Park T-0013 via reversible board move (or leave blocked):
```bash
curl -s -X POST http://100.124.184.116:8787/api/tickets/T-0013/move \
 -H "X-Board-Token: $TOKEN" -H 'Content-Type: application/json' \
 -d '{"status":"backlog","note":"parked; clean rerun pending T-0018"}'
```
Token is in `~/.config/t3-workflow/board.env` (docs/api.md:290-304).
2. Record quarantine SHA read-only:
```bash
git -C .../boxbox-replay status --porcelain --branch
git -C .../boxbox-replay rev-parse HEAD main ticket/t-0002-v5-features-research
git -C .../boxbox-replay show --stat ba9c656
git ls-remote --heads origin
```
3. Before any clean branch: switch the clean checkout off the quarantined branch (`git -C .../boxbox-replay switch main` after confirming empty status; reversible), record its SHA. **Base ambiguity to resolve:** `main` `9dd259f` lacks `scripts/test.sh` and `docs/V5_SECURITY_AUDIT.md` (`git cat-file -e main:scripts/test.sh` fails); those exist only on T-0002 `be3314e`. T-0018’s `./scripts/test.sh` + “no V5 docs” requirements must be reconciled with the chosen base before starting.
4. Only then create clean SEC-12 branch/commit, run tests/ruff, and record result in T-0018/report. Do not run T-0018 via the shared watcher until isolation/base is settled (release still `git add -A`, `watcher.py:608`).
5. **Do not touch:** T-0001, T-0002 (`be3314e` local/remote), T-0008–T-0012, other repos, or current `t3-workflow` dirty/untracked files (`tests/test_board.py` modified; research docs untracked). T-0015–T-0017 remain backlog prerequisites.

## 5. Accepted evidence vs fail condition

**Accepted:** original `ba9c656` plus parent/report preserved and cited; recorded clean base SHA; new branch/commit whose diff contains only SEC-12 changes; `./scripts/test.sh` exit 0 and ruff pass; recorded branch/commit/report/manifest with quarantine note; T-0013 decision explicitly separate. **Fail:** clicking Ready/retrying T-0013 or reusing its thread; merging/deleting `ba9c656` or pushing onto `ticket/t-0014`; clean branch based on unrecorded/dirty state; diff carrying DATA-01/V5 docs or T-0002 work; failing tests/ruff; or claiming T-0014 is accepted pilot evidence.
