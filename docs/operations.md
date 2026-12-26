# Operations runbook

Day-two operations for the four moving parts. For a fresh install, start with [installation.md](installation.md); for an agent-driven install, use [agent-setup.md](agent-setup.md). Every command here has been run on the machine this repository was built on.

## Services at a glance

```bash
systemctl --user list-units 't3-*' --all
systemctl --user is-active t3-bridge t3-watcher t3-board
systemctl --user list-timers t3-backup.timer
```

| Unit | Failure you would notice | First check |
|---|---|---|
| `t3-bridge` | Telegram stops answering | `journalctl --user -u t3-bridge -n 50` |
| `t3-watcher` | tickets stop advancing | `journalctl --user -u t3-watcher -n 50` |
| `t3-board` | the board URL does not load | `ss -ltn \| grep 8787` |
| `t3-backup.timer` | no new file in `backups/` | `journalctl --user -u t3-backup -n 20` |

Every long-running unit carries `OnFailure=t3-alert@%N.service` in `[Unit]`, so a crash sends one Telegram message through `scripts/alert.py`. The bridge, approvals, report delivery and Docker caveat are documented in [notifications.md](notifications.md).

## Start, stop, restart

```bash
systemctl --user restart t3-watcher      # after a code change
systemctl --user restart t3-bridge t3-board
systemctl --user disable --now t3-watcher   # stop automation entirely
```

Restart the service after editing any Python file: the running process keeps the old code. Static files under `board/static/` are re-read per request, so the page needs no restart.

## Pause automation without stopping the service

```bash
python3 - <<'PY'
import json, pathlib
p = pathlib.Path.home()/".config/t3-workflow/config.json"
c = json.loads(p.read_text()); c["watcher"]["enabled"] = False
p.write_text(json.dumps(c, indent=2)+"\n")
PY
systemctl --user restart t3-watcher
journalctl --user -u t3-watcher -n 3     # "watcher paused by config"
```

Set it back to `true` and restart to resume. The bridge and the board keep working while the watcher is paused.

## Rotate the board token

```bash
NEW=$(openssl rand -hex 16)
printf 'T3_BOARD_TOKEN=%s\n' "$NEW" > ~/.config/t3-workflow/board.env
chmod 600 ~/.config/t3-workflow/board.env
systemctl --user restart t3-board
```

The page embeds the token at serve time, so a reload picks up the new one. Any script holding the old token gets `401` immediately.

## Second Brain configuration

The board's **Second Brain** view reads the vault through the brain CLI; it never writes. The board
process must run as a user that can execute the CLI and read the vault (the default is `~/brain`).

| Setting | Default | Override |
|---|---|---|
| vault | `~/brain` | `BRAIN_VAULT` or `--brain-vault` |
| CLI | `~/brain/bin/brain` | `BRAIN_BIN` or `--brain-bin` |

Check the seam without opening the browser:

```bash
TOKEN=$(sed -n 's/^T3_BOARD_TOKEN=//p' ~/.config/t3-workflow/board.env)
curl -s -H "X-Board-Token: $TOKEN" http://127.0.0.1:8787/api/brain/notes | head
curl -s -H "X-Board-Token: $TOKEN" http://127.0.0.1:8787/api/brain/graph | head
```

Expected failure modes: `401` without the token, including when the board was started without one;
`400` for a path with traversal, a non-`.md` suffix or a symlink component; `404` for a missing note;
`503` when the CLI is missing, fails, times out after 10 seconds or returns invalid JSON. List and graph
are cached for 10 seconds; the **Refresh** button sends `?refresh=1`. Vault changes therefore appear
without restarting the board. Python changes still need `systemctl --user restart t3-board`.

The integration is read-only by construction: there is no `brain put` call, and note bodies are inserted
as text. The CLI receives a small allowlist (`PATH`, `HOME`, locale/timezone, Python UTF-8/encoding, optional
XDG config/cache and `BRAIN_VAULT`), not the board's `T3_BOARD_TOKEN` or the rest of the service
environment. Verify after an upgrade with `git -C ~/brain status`; it must stay clean with respect to board
activity.

## Environment overrides

The services are configured by files first; these variables exist for alternate layouts and tests.
Put board-specific variables in `board.env`, not in a shell profile, so the systemd board unit sees
them. The watcher reads its config file; the bridge reads its own config (or `T3_BRIDGE_CONFIG` in a
unit override).

| Variable | Read by | Meaning |
|---|---|---|
| `T3_BOARD_TOKEN` | board | required token for mutating routes, `/api/fs`, attachments and brain routes |
| `BRAIN_VAULT`, `BRAIN_BIN` | board | optional vault path and brain CLI; defaults `~/brain` and `~/brain/bin/brain` |
| `T3_TICKETS_DB` | store/CLI | ticket database; default `~/.local/state/t3-workflow/tickets.sqlite` |
| `T3_WORKFLOW_CONFIG` | store/CLI | workflow config; default `~/.config/t3-workflow/config.json` |
| `T3_DB_PATH` | `tickets/cli.py` | T3 `statev2.sqlite` used by CLI helpers; default `~/.t3/userdata/statev2.sqlite` |
| `T3_BRIDGE_CONFIG` | bridge | bridge config; default `~/.config/t3-bridge/config.json` |
| `T3_REPORTS_DIR` | store/board/backup | report directory; default `~/.local/state/t3-workflow/reports` |
| `T3_ATTACHMENTS_DIR` | board/backup | attachment directory; default `~/.local/state/t3-workflow/attachments` |
| `T3_AUDIT_PATH` | backup | audit source; default `~/.local/state/t3-bridge/audit.jsonl` (the bridge itself has no override) |
| `T3_BACKUPS_DIR` | board health/metrics | where `/healthz` and `/metrics` look for the latest snapshot; default `~/.local/state/t3-workflow/backups` |
| `T3_EVIDENCE_DIR` | watcher/CLI | structured evidence manifests; default `~/.local/state/t3-workflow/evidence` (tests use the reports sibling) |

`T3_DB` is the board's internal constant, not an environment override; use `--t3-db` for the board.
The watcher's T3 database is selected by the `--t3-db` argument, not by an environment variable.
`T3_TICKETS_DB`, `T3_WORKFLOW_CONFIG` and `T3_REPORTS_DIR` are read by the store module in **every**
process; setting them only in `board.env` changes the board and leaves the watcher/bridge on the defaults. Put a shared
override in each service's environment, or change the service config/arguments instead.

## Backup

Automatic: `t3-backup.timer` runs `tickets/cli.py backup --keep 7` daily at 03:20 (persistent, so a missed run happens after boot).

```bash
python3 tickets/cli.py backup                         # on demand
python3 tickets/cli.py backup --offsite /mnt/backup   # plus an off-host copy
ls -lh ~/.local/state/t3-workflow/backups/
```

One snapshot is five stamp-matched paths:

| Path | Contents |
|---|---|
| `tickets-YYYYMMDD-HHMMSS.sqlite` | tickets, events and approvals (SQLite backup API, consistent while services run) |
| `reports-YYYYMMDD-HHMMSS/` | `T-xxxx.md`, `T-xxxx.html`, `T-xxxx.pr.md`, and Next step reports `T-xxxx.next-step-N.md` |
| `attachments-YYYYMMDD-HHMMSS/` | uploaded ticket files |
| `evidence-YYYYMMDD-HHMMSS/` | structured evidence manifests `T-xxxx.json` and `T-xxxx.next-step-N.json` |
| `audit-YYYYMMDD-HHMMSS.jsonl` | every bridge command and decision |

The default sources follow the state layout: `T3_REPORTS_DIR` (or `reports/`),
`T3_ATTACHMENTS_DIR` (or `attachments/`), `T3_EVIDENCE_DIR` (or `evidence/`) and `T3_AUDIT_PATH` (or
`~/.local/state/t3-bridge/audit.jsonl`); `--reports`, `--attachments`, `--evidence` and `--audit`
override them per run. `T3_AUDIT_PATH` only tells `backup` where to read the log from: the bridge always appends to
`~/.local/state/t3-bridge/audit.jsonl` and has no env override, so a moved audit file is an empty source.
An empty or whitespace-only environment value counts as unset (it falls back to the state default,
never to the working directory), and a blank `--reports`, `--attachments`, `--evidence`, `--audit` or `--out` is
rejected instead of being guessed at, so no run can snapshot its own working directory. A source that
does not exist is skipped rather than failing the backup.
Retention prunes each family independently to the newest 7 snapshots; `--keep 0` keeps everything.

`--offsite PATH` copies the just-written snapshot to a second directory and applies the same `--keep`
policy there: the offsite directory is pruned family by family with the same count as the local one,
while the copy just written and any unrelated file stay. It is a copy, not a move: the local snapshot
stays complete, a file that is not a snapshot in either directory is never removed, and a failure
writing the offsite copy fails the command. Point it at another disk or host (a mounted backup volume,
or a Tailscale-reachable machine) so one disk failure cannot take both copies.

A backup that cannot complete prints one `backup failed: …` line and exits non-zero instead of a
traceback, so `t3-backup.service` fails loudly and `OnFailure=t3-alert@%N.service` sends a readable
message instead of a stack trace.

## Restore

Stop the writers first, so nothing is appended during the swap. One snapshot restores all five pieces;
the stamp is the whole `YYYYMMDD-HHMMSS` suffix.

```bash
systemctl --user stop t3-bridge t3-watcher

STATE=~/.local/state/t3-workflow
BRIDGE=~/.local/state/t3-bridge
BACKUPS=$STATE/backups
LATEST=$(ls -1t "$BACKUPS"/tickets-*.sqlite | head -1)
STAMP=$(basename "$LATEST" .sqlite | cut -d- -f2-)
KEEP=$STATE/before-restore-$(date +%Y%m%d-%H%M%S)

# 1. move every current piece aside; a restore never deletes evidence
mkdir -p "$KEEP/t3-workflow" "$KEEP/t3-bridge"
if [ -f "$STATE/tickets.sqlite" ]; then
  mv "$STATE/tickets.sqlite" "$KEEP/t3-workflow/tickets.sqlite"
fi
for piece in reports attachments evidence; do
  if [ -d "$STATE/$piece" ]; then
    mv "$STATE/$piece" "$KEEP/t3-workflow/$piece"
  fi
done
if [ -f "$BRIDGE/audit.jsonl" ]; then
  mv "$BRIDGE/audit.jsonl" "$KEEP/t3-bridge/audit.jsonl"
fi

# 2. copy every piece the snapshot carries back into place
cp "$LATEST" "$STATE/tickets.sqlite"
for piece in reports attachments evidence; do
  if [ -d "$BACKUPS/$piece-$STAMP" ]; then
    cp -r "$BACKUPS/$piece-$STAMP" "$STATE/$piece"
  fi
done
mkdir -p "$BRIDGE"
if [ -f "$BACKUPS/audit-$STAMP.jsonl" ]; then
  cp "$BACKUPS/audit-$STAMP.jsonl" "$BRIDGE/audit.jsonl"
fi

# 3. verify before starting anything
python3 tickets/cli.py list | head
python3 - <<'PY'
import json, sqlite3
from pathlib import Path
state = Path.home() / ".local/state/t3-workflow"
con = sqlite3.connect(state / "tickets.sqlite")
print("tickets:", con.execute("select count(*) from tickets").fetchone()[0])
print("approvals:", con.execute("select count(*) from approvals").fetchone()[0])
missing = [path for (raw,) in con.execute("select attachments from tickets")
           for path in json.loads(raw or "[]") if not Path(path).is_file()]
print("missing attachments:", missing)
PY

systemctl --user start t3-bridge t3-watcher
```

`$KEEP` holds the state exactly as it was before the restore — database, `reports/`, `attachments/`,
`evidence/` and the bridge audit log — so reports, attachments, evidence manifests and audit lines written after the snapshot are
preserved instead of deleted, and a restore can be undone by moving them back. Remove it only after
the verification passes. A snapshot that lacks a family (an older snapshot, or a source that did not
exist at backup time) skips that copy; the current copy then stays in `$KEEP` and nothing is invented.

Attachment paths in the database are absolute, so restoring on the same machine and state layout keeps
them valid; after restoring to a different location, re-point a ticket with
`tickets/cli.py edit T-xxxx --attachment PATH`. The audit file belongs to the bridge state directory
(`~/.local/state/t3-bridge/`), which is where the bridge appends it; `T3_AUDIT_PATH` is only the
`backup` source and does not move the bridge's log. A snapshot written before this
layout holds only the database and a short-stamp `reports-HHMMSS/` copy; skip the attachment and audit
copies for that older snapshot (including `evidence-*`).

Verification that the restore worked: `tickets/cli.py list` shows the tickets from that snapshot, `pending_approvals()` is consistent (no orphan `approval_id`), the attachment check prints an empty list, and the board loads with the same counts.

## Rotate the audit log

The bridge appends one JSON line per command and decision to
`~/.local/state/t3-bridge/audit.jsonl` and never truncates it, so the file grows for the life of the
install. Rotation is bounded and manual:

```bash
python3 scripts/rotate_audit.py --dry-run                        # report, change nothing
python3 scripts/rotate_audit.py                                 # rotate above 10 MiB, keep 7
python3 scripts/rotate_audit.py --max-bytes 1048576 --keep 14   # tighter threshold, longer history
python3 scripts/rotate_audit.py --path /tmp/audit.jsonl --keep 0 # another log, keep every rotation
```

A run that finds the file at or under `--max-bytes` (default 10 MiB) does nothing at all: nothing is
rotated and nothing is deleted, so no unrotated line is ever lost. Above the threshold the live file is
renamed to `audit.jsonl.YYYYMMDDTHHMMSSZ` with one atomic `os.replace` in the same directory, a fresh
empty `audit.jsonl` is created with mode 600, and only then are archives beyond `--keep` (default 7)
removed, oldest first. `--keep 0` rotates and keeps every archive; `--max-bytes 0` forces a rotation of
any non-empty file. A same-second second rotation gets a `-1` suffix instead of overwriting the first.
The archive a run just wrote is never pruned by that same run, even if a clock that stepped backwards
makes its name sort oldest.

Mode 600 is intentional: the audit log names every command and decision, so only the bridge user may
read it — do not widen it to 664 to match an older file. Run the script as the user that runs the
bridge (the owner of `audit.jsonl`), never through `sudo`: the fresh live file belongs to whoever runs
the rotation, so a root-owned `audit.jsonl` would make every later `audit()` append fail. The script
enforces this and refuses a log owned by another uid with `rotation failed: … is owned by uid N, not
the current user …`.

Stopping the bridge is not required and not useful: every append opens and closes the file, so a line
written during the rename lands in the archive and is preserved — the log is never truncated. The
archives are plain JSONL, one per rotation, and sort oldest first:

```bash
ls -1 ~/.local/state/t3-bridge/audit.jsonl.*                    # archives, oldest first
tail -n 50 "$(ls -1t ~/.local/state/t3-bridge/audit.jsonl.* | head -1)"  # the newest archive
```

Nothing schedules this: there is no timer, the script is not wired into `make check`, and
`t3-backup.timer` snapshots the live file exactly as it is. Run the command by hand when the log is
large, or write your own trigger if you want one. Failures (a missing file, a directory, an
unreadable parent, a negative limit) print one `rotation failed: …` line and exit non-zero. A failure
before the rename leaves the live file untouched; a failure after it leaves every line in the archive
it was moved to, and the next append recreates the live file.

## Incidents

| Symptom | Likely cause | Fix |
|---|---|---|
| Bridge silent, `getUpdates` failing | network or a competing webhook | `journalctl --user -u t3-bridge -n 50`; confirm no webhook with the Bot API `getWebhookInfo` |
| Cycle repeats "no ready tickets" | nothing queued | move a ticket to `ready` |
| Ticket blocks with `workspace dirty before claim` | another process/ticket left uncommitted changes in the project | inspect/preserve the files, clean the workspace, then move the ticket to `ready`; the watcher never auto-resets dirty work |
| Ticket stuck `in-progress` | thread still running, lost, or completed with no readable outcome | read `dev-outcome-error`; wait for the bounded capture retries, then inspect the thread or move it by hand with `--force` |
| Release fails with "has no remote" | repository has no `origin` | `git remote add origin <url>` |
| Release fails with "has no passing test evidence" | ticket reached `review` without a test run | move it back to `testing` and let the watcher run it |
| Approval never arrives in Telegram | bridge down, or chat id not allowlisted | check the bridge log; `/id` from the chat and compare with `allowChatIds` |
| Board returns `401` on a move | page loaded before a token rotation | reload the page |
| `t3-alert@…` did not fire | `OnFailure` written under `[Service]` | it belongs in `[Unit]`; check `systemctl --user show t3-watcher -p OnFailure` |
| Ticket blocks with a usage limit | the watcher scheduled a retry (`retry_after`) and will move it to `ready` itself | wait for the window; to try immediately, `blocked → ready`; raise `retry.maxQuotaAttempts` only if the quota really returns that often |
| Ticket blocks with a context overflow | a retry would re-send the same history | shorten the thread or start a new ticket; `blocked → ready` after that |
| Ticket bounces `in-progress → ready` | a bounded retry: the T3 call failed or the thread died | read the note (`retry 1/3`); nothing to do unless it ends in `blocked` |
| Ticket says `waiting for the dev thread to resume` | findings were sent and testing waits for the thread's next run | watch the thread in T3; `limits.maxInProgressMinutes` blocks it if the thread never resumes |
| Test keeps failing | the tail is sent into the dev thread each time, bounded by `retry.maxTestAttempts` | after the budget, `blocked`; read the proof, fix by hand or raise the budget |
| No report arrived in Telegram | `sendDocument` needs a readable `report_path` and a bot token | check `journalctl --user -u t3-bridge` for `report not sent: …` |
| Review blocks with "no verdict line in the reply" | the reviewer replied without the required last line | read `/api/report/<id>`, then either send it back (`blocked → ready`) or force `done` if you accept the work yourself |
| Review blocks with "project changed during verification" | something edited the project while the reviewer was reading it | move the ticket to `ready`; the next review takes a fresh fingerprint |
| Review blocks after two rejections | `verification.maxAttempts` reached | read the findings in the note and the report; fix in the dev thread, then `blocked → ready` |
| Review blocks with "reviewer timed out" | no verdict within `verification.timeoutMinutes` | inspect the review thread in T3; raise the timeout only if the work is genuinely large |
| Ticket blocks with `host verification BLOCKED` | missing/auto-discovered `test_cmd`, missing reviewer ACCEPT/run/baseline, tree changed before/during the command, timeout or launch error | read `verify_result_detail` and the report; fix the command/workspace/thread, then move `blocked → ready` (a new run starts a fresh review and host check) |
| Ticket shows `host verification failed` or returns to `in-progress` | the host re-ran the repo-owned `test_cmd` after review and it exited non-zero; output tail went to dev | inspect the proof/report and `verify_result_detail`; the retry budget is `retry.maxTestAttempts`, after which it blocks with the `FAIL` result |
| Auto-merge is skipped with `not host` or `not anchored to the reviewed tree` | a manual CLI `verify-result` or a stale baseline was recorded instead of the watcher's host gate | rerun a fresh review/host gate; manual CLI results remain `manual` and are not auto-merge proof |
| Done ticket stays `merge: pending` | GitHub has not merged yet (required check/ruleset), or `gh` cannot read the PR | read `merge_detail`/`merge_checks` and the PR; confirm ruleset/check; terminal states stop polling automatically |
| Done ticket shows `merge: checks_failed` or `merge: conflict` | GitHub reported a failing required check or merge conflict; the ticket stays done | read the feedback sent into the dev thread (or `merge_detail`), then use Next step/reapply or a fresh ticket after fixing |
| Done ticket shows `merge: blocked` | polling spent `mergePoll.maxAttempts`/`timeoutMinutes` or `maxErrors` consecutive observation errors | inspect `merge_detail` and `gh auth status`/network; raise limits only if genuinely needed; no merge is assumed |
| Deploy `blocked` | gate refused: disabled, high risk/protected path, trust below `minTrust`, missing merge observation/commit/host PASS/reviewer anchor/test proof/eval, approval/forced move, or missing project commands | read `deploy_detail` (all reasons are listed); fix config/evidence/trust and use normal review/merge path; blocked deploy never ran |
| Deploy `failed` or `rolled_back` | deploy/verify command exited non-zero, timed out or could not launch; rollback ran when configured | inspect `deploy_detail`, exit code and bounded output in the report/manifest; fix the project command before opening a fresh ticket; failed/interrupted deploys are never retried automatically |
| Deploy stuck in `deploy: running` after a crash | watcher stopped while the deploy command was in flight | start the watcher: it records `failed` with "not retried automatically" rather than re-executing a possibly half-applied deploy; verify production state manually |

### Merge polling and deploy operations

- `release.mergePoll` is enabled by default (`maxAttempts=360`, `timeoutMinutes=720`, `maxErrors=3`).
  The watcher polls only `done` tickets with a PR URL and empty/`pending` merge state; terminal
  observations (`merged`, `closed`, `conflict`, `checks_failed`, `blocked`) are not polled again.
- `checks_failed` and `conflict` keep the ticket `done` and send one feedback message into the dev
  thread (when one exists); `closed` is recorded without feedback. The merge is never inferred from an
  auto-merge request.
- `deploy.enabled` defaults `false`. When enabled, `tickets/prod_release.py` evaluates risk (high risk
  and protected paths never deploy), trust (`minTrust`, default `T3`), observed merge with commit and
  timestamp, repo-owned test proof, host-sourced `PASS` anchored to the reviewed tree, reviewer
  `ACCEPT` anchored to run/tree, no approval/forced move, relevant eval PASS, and per-project
  `deployCmd`/`verifyCmd`. It then runs deploy → mandatory verify in the project directory, with
  optional `rollbackCmd` on failure and bounded sanitized output.
- Runbook to opt in safely: configure a project entry in `deploy.projects` with commands you own and
  have tested (and rollback if the target can need it), ensure anti-merge risk is `low`/`medium` with
  sufficient project trust and host verification evidence, then set `deploy.enabled=true` deliberately.
  Keep `release.autoMerge.enabled=false` until the PR/ruleset pilot is observed; never enable high-risk
  deploy. Inspect the report/evidence manifest for `Deploy` and `Merge observation` sections.
- Merge/deploy details are stored in ticket columns, events, report and evidence manifest; they are not
  exported as separate Prometheus series (existing `/metrics` remains process-local event/attempt
  aggregates). Open `/api/tickets` hides deploy command/output and internal poll fields.

### Next step runs

- `GET /api/tickets/<id>/next-steps` previews candidates; `POST` with `confirm: true` queues one run
  (typed phrase required for `integrate`). The parent stays `done`; progress is the `next_steps`
  row and `next-step-*` events, shown inline on the card with a follow-up link.
- `reapply` creates a linked follow-up ticket in `ready`; normal watcher dev/test/review/release
  continues automatically. No base push is performed by the next step itself.
- `integrate` uses a temporary worktree under `next-step-worktrees/`. If it blocks, inspect the
  ticket note and `reports/T-xxxx.next-step-N.md` / `evidence/T-xxxx.next-step-N.json`; the
  worktree is preserved for inspection and the base is unchanged. Fix the cause (for example a
  moved base or dirty workspace), then retry from the card's Next step dialog when a candidate is
  available. Remove a stale worktree only after confirming no evidence is needed
  (`git worktree remove <path>`). Direct base push requires `nextStep.directBasePush=true` and the
  typed confirmation phrase; failures never force-push.
- A clean branch with PR/auto-merge off and `directBasePush=false` shows a visible
  `Next step unavailable: …` reason instead of an action. Configure `gh` + `release.pullRequest`/
  `release.autoMerge` or enable `nextStep.directBasePush` deliberately, then reopen the dialog.

## Where the state lives

| Path | Contents | Grows |
|---|---|---|
| `~/.local/state/t3-workflow/tickets.sqlite` | tickets, events, approvals | with tickets and moves |
| `~/.local/state/t3-workflow/attachments/` | uploaded ticket files, token-guarded; not inside SQLite | with uploads |
| `~/.local/state/t3-workflow/reports/` | `T-xxxx.md`, `T-xxxx.html`, `T-xxxx.pr.md`, `T-xxxx.next-step-N.md`, Next step PR body files | markdown report/page/PR body and Next step reports |
| `~/.local/state/t3-workflow/evidence/` | `T-xxxx.json`, `T-xxxx.next-step-N.json` | evidence manifests (included in backups) |
| `~/.local/state/t3-workflow/next-step-worktrees/` | temporary clean worktrees for approved `integrate` runs when a run is active or blocked | one per active/blocked integration; removable after evidence is persisted |
| `~/.local/state/t3-workflow/backups/` | snapshots | daily, pruned to 7 per family |
| `~/.local/state/t3-bridge/audit.jsonl` | every bridge command and decision | append-only; rotate with `scripts/rotate_audit.py` (keep 7) |
| `~/.config/t3-workflow/config.json` | profiles, limits, release policy | rarely |
| `~/.config/t3-workflow/board.env` | board token | on rotation |

## Logs

```bash
journalctl --user -u t3-watcher --since today
journalctl --user -u t3-bridge  --since today
journalctl --user -u t3-board   --since today
tail -n 100 ~/.local/state/t3-bridge/audit.jsonl
```

Watcher output is one line per step (`22:49:14 no ticket is ready`). Bridge output is one line per state change and per error. Neither logs the Telegram token.

Older audit lines live in the rotated `audit.jsonl.*` files next to the live log; see
[Rotate the audit log](#rotate-the-audit-log) for the command and the retention default.

## Health and metrics

`GET /healthz` stays the container healthcheck and adds the two ages an operator alerts on. It never
returns a path or a ticket's prose.

```bash
curl -fsS "http://$BOARD_HOST:8787/healthz" | python3 -m json.tool
```

```json
{
  "status": "ok",
  "tickets": 12,
  "summary": {"done": 9, "ready": 1, "blocked": 2},
  "heartbeat_age_seconds": 41,
  "pending_approvals": 0,
  "last_backup_age_seconds": 4300
}
```

Both ages are `null` when their source is missing: no watcher heartbeat has been written, or no
`tickets-<stamp>.sqlite` snapshot exists. They are measured in UTC — from the heartbeat's `at` field
and from the snapshot's UTC filename stamp — so a host in another timezone cannot skew them. A null
backup age means "no backup", not "a fresh one".

`GET /metrics` serves the same aggregates as Prometheus text
(`text/plain; version=0.0.4; charset=utf-8`), so a tailnet scraper needs no extra service or exporter:

```bash
curl -fsS "http://$BOARD_HOST:8787/metrics"
```

```text
t3_board_tickets{status="backlog"} 2
t3_board_tickets{status="ready"} 1
...
t3_board_heartbeat_age_seconds 41
t3_board_pending_approvals 0
t3_board_last_backup_age_seconds 4300
t3_workflow_events_total{kind="eval"} 2
t3_workflow_eval_results{result="PASS"} 1
t3_workflow_auto_merge{status="requested"} 1
t3_workflow_reviewer_verdicts{verdict="ACCEPT"} 1
t3_workflow_retries_total 0
t3_workflow_blocked_tickets 0
t3_workflow_attempts_total{kind="dev"} 3
t3_workflow_wall_seconds_total 42
t3_workflow_false_accept_total 0
t3_board_uptime_seconds 86400
```

The `t3_workflow_*` lines are event/ticket aggregates: retry/blocked events, eval results, auto-merge
status, attempts, wall-clock recorded at release and manual false-accept evidence. Token/cost is not
available in the current provider path and is deliberately not exported.

The heartbeat and backup lines are omitted when their source is missing, so alert on absence too:

```promql
t3_board_heartbeat_age_seconds > 900
or absent(t3_board_heartbeat_age_seconds)
```

```promql
t3_board_last_backup_age_seconds > 172800
or absent(t3_board_last_backup_age_seconds)
```

`t3_board_uptime_seconds` restarts at zero when the board restarts; it is a liveness signal, not a
service-level objective. Both routes are `GET`s, open on the tailnet boundary like the rest of the
reads, and carry only aggregate numbers. The board reads `~/.local/state/t3-workflow/backups`; set
`T3_BACKUPS_DIR` on the board unit when `tickets/cli.py backup --out` writes somewhere else.

## Upgrade

Back up first, then update the code and restart every long-running unit:

```bash
python3 tickets/cli.py backup
git pull --ff-only
make check
systemctl --user restart t3-bridge t3-watcher t3-board
systemctl --user is-active t3-bridge t3-watcher t3-board
curl -fsS "http://$BOARD_HOST:8787/healthz"
```

Migrations run on open: stopping the services is not required for a column addition, but it is the safe order. A downgrade is not supported; restore a backup instead. For a second machine, start from [installation.md](installation.md#another-vm) instead of copying a live database.

## Restore drill (verified 2026-12-01)

The whole snapshot is restored into a throwaway directory, so production is never at risk:

```bash
DRILL=$(mktemp -d)
BACKUPS=~/.local/state/t3-workflow/backups
LATEST=$(ls -1t "$BACKUPS"/tickets-*.sqlite | head -1)
STAMP=$(basename "$LATEST" .sqlite | cut -d- -f2-)
cp "$LATEST" "$DRILL/tickets.sqlite"
cp -r "$BACKUPS/reports-$STAMP" "$DRILL/reports"
cp -r "$BACKUPS/attachments-$STAMP" "$DRILL/attachments"
cp -r "$BACKUPS/evidence-$STAMP" "$DRILL/evidence"
cp "$BACKUPS/audit-$STAMP.jsonl" "$DRILL/audit.jsonl"
python3 tickets/cli.py --db "$DRILL/tickets.sqlite" list | head -3
python3 - "$DRILL" <<'PY'
import json, sqlite3, sys
from pathlib import Path
drill = Path(sys.argv[1])
con = sqlite3.connect(drill / "tickets.sqlite")
print("tickets:", con.execute("select count(*) from tickets").fetchone()[0])
print("approvals:", con.execute("select count(*) from approvals").fetchone()[0])
missing = [path for (raw,) in con.execute("select attachments from tickets")
           for path in json.loads(raw or "[]") if not (drill / "attachments" / Path(path).name).is_file()]
print("missing from snapshot:", missing)
PY
```

Expected: the CLI prints the tickets held in the snapshot, the counts match the snapshot rather than
the live database, and `missing from snapshot` is empty. A drill printing zero tickets means the wrong
file was copied, not that the backup is empty. Re-run the drill after any change to the snapshot naming.
