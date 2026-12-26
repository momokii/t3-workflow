# t3-workflow

<img src="board/static/logo.svg" alt="" width="56" height="56">

[![check](https://github.com/momokii/t3-workflow/actions/workflows/check.yml/badge.svg)](https://github.com/momokii/t3-workflow/actions/workflows/check.yml)

Ticket-driven automation for [T3 Code](https://github.com/pingdotgg/t3code): a ticket becomes an agent thread, the thread's work is tested with evidence, and a passing ticket is pushed as its own branch — with a local kanban board and a Telegram bridge to drive it from a phone.

```
backlog ──► ready ──► in-progress ──► testing ──► review ──► done
                     (continue the     (watcher    (independent    (branch
                      linked thread     runs tests)  review, then    + push)
                          │              │            release)         │
                    t3 thread     test command     VERDICT: ACCEPT   markdown
                       start      + exit code      gate              report
```

Everything runs on one machine, without a daemon on the target side of T3 and without third-party Python packages: the three services are standard-library scripts under `systemd --user`.

## Contents

- [What it does](#what-it-does)
- [Quick start](#quick-start)
- [Installation](docs/installation.md)
- [Agent setup](docs/agent-setup.md)
- [Services](#services)
- [Commands](#commands)
- [Configuration](#configuration)
- [Lifecycle and states](#lifecycle-and-states)
- [Release and push policy](#release-and-push-policy)
- [Limits and budgets](#limits-and-budgets)
- [Data, backups and reports](#data-backups-and-reports)
- [Operations](#operations)
- [Security model](#security-model)
- [Testing](#testing)
- [Repository layout](#repository-layout)
- [Documentation](#documentation)
- [Known limitations](#known-limitations)
- [License](#license)

## What it does

| Piece | Responsibility |
|---|---|
| `tickets/store.py` | SQLite source of truth: tickets, allowed transitions, atomic claim, approvals, proofs, reports, edits and deletions |
| `watcher.py` | Stage executor: claim/dev, host test, independent review, release, plus queued Next step runs (reapply a completed ticket or validate an integration in a temporary worktree) |
| `bridge/t3_bridge.py` | Telegram ⇄ T3 over long polling: read, send, create tickets, decide approvals |
| `board/` | Local kanban on the tailnet: an Active-first flow rail with Backlog/Done bands, compact cards with drag/an accessible Move control and owner-confirmed **Next step**, approvals, ticket/project creation, thread adoption, and a read-only **Second Brain** view |
| `scripts/alert.py` | One Telegram message when a `t3-*` unit fails |

T3 keeps owning threads and projects; this repository owns the queue, the evidence and the release step. The board reads T3's `statev2.sqlite` to list projects and recent threads, and can adopt an existing thread as an `in-progress` ticket.

## Quick start

**T3 Code is required.** `t3-workflow` is an extension of T3 Code: T3 owns projects, threads and
agents; this repository owns the ticket queue, test/review gates, release step and reports. Install and
sign in to at least one T3 agent before queueing work. The Second Brain view is optional and needs the
separate brain CLI and a Markdown vault.

The complete fresh-machine walkthrough — T3 install, project registration, configuration, token,
systemd, verification and troubleshooting — is [docs/installation.md](docs/installation.md). For an
agent performing the setup, use [docs/agent-setup.md](docs/agent-setup.md).

```bash
git clone https://github.com/momokii/t3-workflow.git
cd t3-workflow
make check

# configuration: edit t3.cli and t3.dbPath; add a model preset if the CLI will create tickets
install -d -m 700 ~/.config/t3-workflow
cp -n config.example.json ~/.config/t3-workflow/config.json
chmod 600 ~/.config/t3-workflow/config.json

# board token (used by every write and by the Second Brain routes)
if ! grep -q '^T3_BOARD_TOKEN=' ~/.config/t3-workflow/board.env 2>/dev/null; then
  (umask 077; printf 'T3_BOARD_TOKEN=%s\n' "$(python3 -c "import secrets; print(secrets.token_hex(16))")" \
    >> ~/.config/t3-workflow/board.env)
fi

# database and a loopback smoke test
python3 tickets/cli.py init
set -a; . ~/.config/t3-workflow/board.env; set +a
python3 board/server.py --host 127.0.0.1 --port 8787 --token "$T3_BOARD_TOKEN"
```

Open `http://127.0.0.1:8787/`, register the T3 project with **Register project** (or `t3 project add
/absolute/path --title name`), and create a ticket. Run one watcher step only after the catalogue shows
an enabled model: `python3 watcher.py --once --dry-run`.

The Telegram bridge is optional and has its own config at `~/.config/t3-bridge/config.json`; see
[Configuration](#configuration) and [docs/installation.md](docs/installation.md#8-optional-telegram-bridge).
Without it the rest still works.

## Run it in Docker

The board and both workers ship as one image with a compose file:

```bash
cp deploy/docker/.env.example .env     # HOME, PROJECTS_ROOT, T3_BOARD_HOST
docker compose up -d --build board     # board on http://$T3_BOARD_HOST:$T3_BOARD_PORT
docker compose --profile automation up -d --build   # + bridge + watcher
deploy/docker/smoke.sh                 # health, endpoints, token enforcement
```

The containers use the host network and mount the host's T3 data, project, bridge-config and bridge-state
paths, because T3 identifies a project by its absolute path and the CLI reaches its server on loopback.
Read [docs/docker.md](docs/docker.md) before switching: run either the compose services or the systemd
units, not both. Docker restarts containers but does not provide systemd `OnFailure` alerts; see
[docs/notifications.md](docs/notifications.md).

## Services

Installed as `systemd --user` units. The repository ships the templates and a renderer, so a fresh checkout can reproduce the exact units:

```bash
deploy/install.sh --print                          # inspect without writing
deploy/install.sh --host "$(tailscale ip -4 | head -1)" --port 8787
systemctl --user daemon-reload
systemctl --user enable --now t3-bridge t3-watcher t3-board t3-backup.timer
```

`deploy/install.sh` substitutes the repository path, the Python interpreter, and the board host/port. It writes files and stops there: nothing is enabled or started for you.

| Unit | What it runs | Schedule |
|---|---|---|
| `t3-bridge.service` | `bridge/t3_bridge.py` | continuous long polling |
| `t3-watcher.service` | `watcher.py --loop` | every `watcher.intervalSeconds` |
| `t3-board.service` | `board/server.py --host <tailnet-ip> --port 8787` | continuous |
| `t3-backup.service` + `t3-backup.timer` | `tickets/cli.py backup --keep 7` | daily, 03:20 local, persistent |
| `t3-alert@.service` | `scripts/alert.py %i` | invoked through `OnFailure=` |

Every long-running unit sets `OnFailure=t3-alert@%N.service` **in the `[Unit]` section** — `systemd` ignores the directive under `[Service]`.

```bash
systemctl --user status t3-watcher
journalctl --user -u t3-watcher -f
```

## Commands

### From Telegram

| Command | Effect |
|---|---|
| `/projects` | list T3 projects |
| `/threads <project>` | list a project's threads with ids and status |
| `/ctx <thread> [n]` | title, status, model, link and the last n messages |
| `/send <thread or project> <text>` | send a message; a busy thread queues it as its next turn |
| `/new <project> <text>` | start a thread in a project |
| `/tickets [status]` | list tickets |
| `/ticket <project> <text>` | create a ticket in `backlog` |
| `/pending` | approvals waiting for a decision |
| `/approve <id> [note]`, `/reject <id> [note]` | decide once; a second decision is rejected |
| `/id` | the chat id, for the allowlist |
| `/help` | the list above |

`/send` and `/ctx` accept a thread id (`UUID`, optionally prefixed with `mcp:`) or a project name that has exactly one thread; when a project has several threads the reply lists their ids.

### From the board

- **＋ Ticket** — title, project, **harness and model chosen from T3's live catalogue** (or a preset
  that fills both), context, multiple attachments (upload or path), a visible **Test gate** (repo-owned
  project/detected command prefilled when available; automatic discovery is an explicit fallback),
  risk tier, priority (1 urgent … 5 later), and an optional approval gate.
- **Register project** — writes through `t3 project add`; the path must be absolute and exist.
- **Adopt thread** — turns an existing T3 thread into a `ready` ticket that keeps the thread; the
  watcher sends the ticket prompt into that same thread instead of starting a new one.
- The board opens on **Active** (Ready, In progress, Testing, Review, Blocked). Backlog and Done stay as counted shelves in the toolbar and appear only when toggled; search, project and scope survive reloads in the URL, and List applies the same filters. On a phone the stage rail shows one active stage at a time.
- A card shows its id, two-line title, project, priority and exceptions. The title opens the report; one contextual primary is visible (**Move**, **Retry**, **Live**, **Next step** with active state, **History** only for Done with a thread, or **Report** for legacy Done without a thread). Done cards add an outcome row (`review: … · verify: …`, plus `no thread recorded`) and a Next-step row (active/completed follow-up, available kind or every unavailable reason). **More actions** holds the report, thread details, History when Next step is primary, Edit on non-Done tickets, **Move…**/**Force move…**, Delete and normal metadata. Done is final (no Edit); **Force move…** also works on Done as a recorded `forced` override. Drag a card between columns, or use **Move** as the keyboard/single-pointer alternative required by WCAG 2.2 SC 2.5.7. The full state/action matrix is in the guide and `docs/e2e-flow.md`.
- Loading, an initial load failure with **Retry**, an empty queue, no matches and hidden search matches each have their own state. When Active has nothing in it, a **Nothing in motion** panel shows the Backlog/Done counts with buttons to open either shelf; blocked tickets raise a short alert with a **Review blocked** button.
- **Report** opens the **final report** written at `done`: a tabbed reader (Summary, Test command,
  What was asked, Result, Deliverables, Evidence, Independent review, History) with the full page and
  raw markdown one click away. Result is the agent's per-run conclusion; Deliverables holds the branch,
  compare link and changed files; Independent review is one section, not the whole report; `/#list`,
  `/#live-T-xxxx` and `/#report-T-xxxx` are deep links. Blocked cards offer **Retry**; **Delete ticket**
  lives in **More actions** with a confirmation and keeps the report and a snapshot.
- **Next step** appears as the primary action on a `done` card only when the backend computes a real
  follow-up from its branch/base/report state. The confirmation dialog previews real branch/base SHAs:
  `reapply` creates a linked follow-up ticket in `ready` on the current clean base and runs the normal
  test/review/release pipeline; `integrate` runs a clean temporary worktree, integration agent, host
  test and independent review before finalizing through configured PR/auto-merge, or—only when
  `nextStep.directBasePush` is true and the owner types the shown confirmation phrase—a direct base
  push. History moves to **More actions** when Next step is primary; failed or moved-base integration
  blocks with evidence and never force-pushes.
- **Second Brain** (`/#brain`) is a separate destination: a searchable note list plus an interactive
  graph of `~/brain`, read-only and token-guarded. Hover information, a graph-options help dialog,
  Preview/Raw Markdown, scrollable backlinks and a light/dark/system theme button are included. Desktop splits
  list and graph; mobile offers List and Graph tabs. The list is the keyboard-accessible text alternative
  to the canvas. See
  [docs/second-brain.md](docs/second-brain.md#setup).

### From the terminal

```bash
python3 tickets/cli.py init
python3 tickets/cli.py profiles
python3 tickets/cli.py add "Title" --project t3-workflow --profile agent --test "make check"
python3 tickets/cli.py list [--status ready]
python3 tickets/cli.py show T-0001
python3 tickets/cli.py move T-0001 ready [--note "..."] [--force]
python3 tickets/cli.py report T-0001 [--out reports/T-0001.md]
python3 tickets/cli.py backfill T-0001 T-0002   # capture outcomes/changes and rewrite reports
python3 tickets/cli.py backup [--out DIR] [--keep 7]
python3 tickets/cli.py verify-result T-0001 PASS --details "fixture + build match"
python3 tickets/cli.py artifact T-0001 --type screenshot --path ./shot.png
python3 tickets/cli.py eval-result T-0001 --file eval.json
python3 tickets/cli.py trust --project t3-workflow --level T2 --reason "manual review"
python3 tickets/cli.py evidence-manifest T-0001

python3 watcher.py --once [--dry-run]
python3 watcher.py --loop [--interval 120]

make snapshot      # regenerate STATE.md (git, services, tickets, catalogue)
make selftest      # bridge config check + model profiles
make dry-run       # one watcher step, no side effects
```

The template starts with no model presets. Add one from the board's harness/model picker or
`GET /api/catalog` before using `--profile agent`.

## Configuration

`~/.config/t3-workflow/config.json`, mode `600`. Start from [`config.example.json`](config.example.json);
`bridge/config.example.json` documents the separate Telegram bridge config at
`~/.config/t3-bridge/config.json`. Replace the example paths and model values with values from your T3
installation; the values below are illustrative.

```json
{
  "models": {
    "agent": { "provider": "your-provider-instance-id", "model": "your-model-slug" }
  },
  "defaults": { "profile": "agent" },
  "watcher": { "enabled": true, "intervalSeconds": 120, "maxConcurrent": 1 },
  "limits":  { "maxInProgressMinutes": 180 },
  "release": {
    "enabled": false, "remote": "origin", "mode": "branch", "baseBranch": "main",
    "pullRequest": { "enabled": false },
    "autoMerge": { "enabled": false, "method": "squash" },
    "mergePoll": { "enabled": true, "maxAttempts": 360, "timeoutMinutes": 720, "maxErrors": 3 }
  },
  "deploy": { "enabled": false, "minTrust": "T3", "projects": {} },
  "risk":  { "defaultTier": "high" },
  "trust": { "default": "T0", "projects": {} },
  "evals": { "maxRounds": 3, "maxWorkers": 2, "maxMinutes": 30, "requireDifferentJudge": true },
  "t3":    { "cli": "/home/you/.local/bin/t3", "dbPath": "/home/you/.t3/userdata/statev2.sqlite" }
}
```

| Key | Meaning |
|---|---|
| `models.<name>` | a preset: provider instance id + model slug; only a human edits this file |
| *(per ticket)* | `provider` + `model` chosen from `GET /api/catalog`; they override the preset |
| `defaults.profile` | profile used when a ticket does not name one |
| `watcher.enabled` | `false` pauses the loop without touching systemd |
| `watcher.intervalSeconds` | delay between loop steps |
| `watcher.maxConcurrent` | how many tickets may be `in-progress` before new work waits |
| `limits.maxInProgressMinutes` | a ticket older than this moves to `blocked`; `0` disables |
| `limits.maxTestDiscoveryMinutes` | how long a ticket may wait for the agent's `TEST COMMAND:` line (default 30; `0` disables) |
| `release.enabled` | enables the push stage |
| `release.remote` | git remote to push to, default `origin` |
| `release.mode` | only `branch` is implemented; anything else fails loudly |
| `release.baseBranch` | used for the compare link and PR base |
| `release.pullRequest.enabled` | create a GitHub PR via `gh` after pushing the ticket branch; default `false` |
| `release.autoMerge.enabled` | request GitHub auto-merge when the risk × trust gate passes; default `false` |
| `release.mergePoll.*` | observe the PR after release (`enabled=true`, `maxAttempts=360`, `timeoutMinutes=720`, `maxErrors=3`); never guesses a merge from a request |
| `deploy.*` | opt-in post-merge deploy (`enabled=false` default, `minTrust=T3`, per-project `deployCmd`/`verifyCmd`/`rollbackCmd`, timeouts); high risk never deploys |
| `nextStep.directBasePush` | allow an explicit typed-confirmed direct base push for `done` ticket integration when PR/auto-merge is unavailable; default `false` |
| `verification.maxInfraAttempts` | bounded retry for reviewer transport failures before blocking; default `2` |
| `risk.defaultTier` | fallback ticket tier; default `high` (protected paths still force high) |
| `trust.default`, `trust.projects` | per-project/flow trust level `T0..T4`; manual promotion via `tickets/cli.py trust` |
| `evals.*` | eval budget (`maxRounds`, `maxWorkers`, `maxMinutes`) and judge diversity |
| `t3.cli`, `t3.dbPath` | the T3 binary and its SQLite database |

Telegram credentials live in `~/.config/t3-wa-notify/config.json` and are inherited by both the bridge and `scripts/alert.py`; the bridge config may override the token and allowlist.

## Lifecycle and states

```
backlog → ready → in-progress → testing → review → done
   ↑        ↓          ↓           ↓         ↓
   └──── blocked ◄──────┴───────────┴─────────┘
```

| Stage | Trigger | What happens |
|---|---|---|
| dev | ticket in `ready`, slot free, approval satisfied | claim atomically; if the ticket carries a thread, `t3 thread send` continues **that** thread, otherwise `t3 thread start` creates one; store the thread id |
| sync | every loop | a ticket in `in-progress` whose thread reports `completed`/`idle` moves to `testing`; `failed`/`cancelled` moves to `blocked` |
| test | ticket in `testing` | if `test_cmd` is empty, ask the dev thread for one `TEST COMMAND:` line (adding tests is allowed); then run that command in the project directory and store the exit code/output as proof; `review` on 0; a failure goes **into the dev thread**, the ticket returns to `in-progress`, and testing waits for the next run (`retry.maxTestAttempts`) |
| review | ticket in `review`, verification enabled | start a second thread in a fresh context with the ticket's harness and model (`verification.profile` overrides); it gets the ticket, the proof, `git status` and `git diff HEAD`, and must end with `VERDICT: ACCEPT` or `VERDICT: REJECT`; a rejection sends the findings into the dev thread and spends one of `verification.maxAttempts`; a missing verdict, a failed reviewer, a timeout or a tree that changed mid-review blocks the ticket |
| host verification | accepted review, verification enabled | run the repo-owned `test_cmd` once on the reviewed tree; record `verify_result` source `host` + tree baseline: `PASS` (exit 0, tree unchanged) releases; `FAIL` bounces findings to dev within `retry.maxTestAttempts`; `BLOCKED` (missing/auto-discovered command, missing anchor, changed tree, timeout/launch error) blocks |
| release | ticket in `review` with a passing proof and an accepted review | create `ticket/T-xxxx-<slug>`, commit, push, store branch and compare link, write the PR body, optionally create a PR and request GitHub auto-merge for eligible low/medium changes, write the evidence manifest, finish the ticket and write the report |
| merge poll | done ticket with a PR URL, `release.mergePoll.enabled` | observe PR state/checks from GitHub; record `pending`/`merged`/`closed`/`conflict`/`checks_failed`/`blocked`; failed checks/conflict stay `done` and send bounded feedback to the dev thread; terminal states are not polled again |
| deploy | merged ticket, `deploy.enabled=true`, all gates pass | run the project's repo-owned `deployCmd` then mandatory `verifyCmd`; on failure run optional `rollbackCmd`; record command, exit, bounded output and state in report/evidence; high risk never deploys |

Stages are drained in that order, so a ticket waiting in `testing` is tested before a new thread is started, and `review` verifies before it releases.

Failures that a retry can fix are not dumped as `blocked`: a crashed `t3` call or a dead thread sends the ticket back to `ready`, a failing test sends its output into the dev thread, and both are bounded (`retry.maxThreadAttempts`, `retry.maxTestAttempts`). Configuration errors and reviewer rejections are not retried blindly — see the table in [docs/usage.md](docs/usage.md#when-something-fails-and-how-it-comes-back).

## Risk tier, trust and auto-merge (V1)

Tickets carry `risk_tier` (`low|medium|high`, default `high`) and a `trust_level` snapshot
(`T0..T4`). Trust is configured per project (`trust.default: T0`, `trust.projects`) and promoted
manually with an audit row:

```bash
python3 tickets/cli.py trust --project t3-workflow --level T2 --reason "manual review"
```

Auto-merge is **off by default** and requires `release.pullRequest.enabled` and
`release.autoMerge.enabled`. When enabled, low risk needs T2+ and medium T3+; high risk, protected
paths, approval/forced moves, unknown change sets, auto-discovered test commands, missing host proof,
missing host verification `PASS` anchored to the reviewed tree, missing reviewer `ACCEPT`, or missing
eval for skill/rule/feature-map changes are refused.
Release still pushes only the ticket branch and requests GitHub auto-merge via `gh pr merge --auto`;
it never pushes base. After the ticket is `done`, merge polling observes the actual PR outcome
(`merged|closed|conflict|checks_failed|blocked`) and an explicit opt-in deploy stage (`deploy.enabled`,
default false) can run a project-owned deploy + mandatory verify command with rollback. A separate owner-triggered **Next step** action can reapply a
completed ticket or run a validated integration; direct base push is opt-in (`nextStep.directBasePush`,
default `false`) and requires typed confirmation. A release touching a skill/rule/prompt/feature map also
requires a passing eval, even when auto-merge is off. Verification results are `PASS|FAIL|BLOCKED`;
`BLOCKED` is never treated as PASS. After reviewer `ACCEPT` the watcher runs the repo-owned
`test_cmd` once on the reviewed tree and records source `host` (PASS only for exit 0 with matching
before/after fingerprints; FAIL bounces to dev; missing command/anchor, changed tree, timeout or error
is BLOCKED). A manual `verify-result` records source `manual` and is not enough for auto-merge.
Evidence and eval details are in
[docs/usage.md](docs/usage.md#risk-trust-evidence-and-auto-merge-v1),
[docs/report-structure.md](docs/report-structure.md) and
[ADR-001](docs/adr-001-risk-trust-v1.md).

## Release and push policy

- Pushes are automatic, but **never to the base branch**: every release goes to `ticket/T-xxxx-<slug>` on `origin`.
- A ticket without a `[PASS]` (passing) proof is refused; a human can still move it by hand.
- A release starts from the ticket's recorded `start_sha`; if HEAD moved since claim, release refuses rather than attributing another ticket's work. The report's changed files are the ticket commit's own delta, while the compare link still points at the release base.
- After the push the ticket stores `branch`, `pr_url` (a `…/compare/main...branch?expand=1` link when the remote is HTTP or SSH) and a PR body file (`T-xxxx.pr.md`) containing the summary and the test evidence.
- Creating the pull request needs `gh` and an authenticated GitHub CLI; when
  `release.pullRequest.enabled` is false the push and compare link still work.
- `release.mode` is validated: an unsupported value is an error, not a silent fallback.
- Auto-merge is default off (`release.autoMerge.enabled=false`). When enabled, it only requests
  GitHub's own auto-merge for low T2+ or medium T3+ changes; high risk, protected paths,
  approval/forced moves, missing proof, auto-discovered test commands, missing reviewer ACCEPT,
  missing host-sourced verification PASS anchored to the reviewed tree, or missing required eval
  are refused. Manual CLI verification is recorded as `manual` and is not enough for auto-merge.
  It never pushes the base branch. Merge observation is separate; deployment is opt-in
  (`deploy.enabled=false`), runs only after an observed merge, refuses high-risk/protected paths,
  requires host PASS + reviewer ACCEPT anchored to the reviewed tree, and never automatically retries
  an interrupted or failed deploy.
- The evidence manifest (`T-xxxx.json`) records the risk/trust decision inputs, commit, files,
  test proof, verification result/source/command/exit/duration/baseline/output, reviewer, eval and
  artifact hashes; see
  [docs/report-structure.md](docs/report-structure.md) and [ADR-001](docs/adr-001-risk-trust-v1.md).

## Limits and budgets

- `watcher.maxConcurrent` counts tickets in `in-progress`; above it, new tickets wait while testing and release keep draining.
- `limits.maxInProgressMinutes` moves a stuck ticket to `blocked` with the measured minutes in its note, so a lost thread cannot hold the slot forever.
- The budget is wall-clock only. Token accounting is not implemented (see [Known limitations](#known-limitations)).

## Data, backups and reports

| Path | Contents |
|---|---|
| `~/.local/state/t3-workflow/tickets.sqlite` | tickets, events, approvals |
| `~/.local/state/t3-workflow/attachments/` | uploaded ticket files, token-guarded; not stored inside SQLite |
| `~/.local/state/t3-workflow/reports/T-xxxx.md` | report, written automatically when a ticket reaches `done` |
| `~/.local/state/t3-workflow/reports/T-xxxx.pr.md` | PR body |
| `~/.local/state/t3-workflow/evidence/T-xxxx.json` | structured evidence manifest, written for done and blocked tickets (override with `T3_EVIDENCE_DIR`) |
| `~/.local/state/t3-workflow/backups/` | one snapshot: `tickets-YYYYMMDD-HHMMSS.sqlite`, `reports-*`, `attachments-*`, `evidence-*` and `audit-*.jsonl`; retention 7 per family |
| `~/.local/state/t3-bridge/audit.jsonl` | every bridge command and decision; append-only |

Backups use SQLite's own backup API, so they are consistent while the services run. A snapshot
contains the database, reports, evidence manifests, attachments and audit under one stamp. `--offsite PATH`
copies that snapshot to a second directory (another disk or host) with the same retention. Restore
procedure: [docs/operations.md](docs/operations.md#restore).

## Operations

```bash
systemctl --user restart t3-watcher          # after a code change
systemctl --user stop t3-watcher             # stop automation, keep the board
journalctl --user -u t3-bridge -n 50         # bridge log
tail -f ~/.local/state/t3-bridge/audit.jsonl   # every command and decision
```

Full runbook — pause, rotate the board token, restore a backup, read a failure — is in [docs/operations.md](docs/operations.md).

## Security model

- **Telegram is untrusted input.** Only chat ids in `telegram.allowChatIds` are served; everything else is logged and dropped.
- **Board writes require a token.** Every mutating `POST` needs `X-Board-Token`; the page receives it in a `<meta>` tag, scripts must send it. The only tokenless `POST` routes are the read-only aliases `POST /healthz` and `POST /api/catalog`, which write nothing. `GET` is open to the tailnet, which is the actual access boundary, except `/api/fs`, the attachment routes and all `/api/brain/*` routes, which need the token.
- **The Second Brain view is read-only.** It proxies the brain CLI with a fixed argument vector and
  `shell=False`, never calls `brain put`, and never writes to `~/brain`; note paths are validated against
  traversal and symlinks.
- **The release stage never pushes the base branch** and refuses a ticket without passing proof.
- **`test_cmd` runs through a shell** in the project directory. Ticket creation is gated by the allowlist, so the blast radius is "the owner's own account", but a hijacked Telegram session becomes code execution as this user. Keep the bot token private and review tickets before moving them to `ready`.
- **No Python dependencies**: the attack surface is the standard library plus the T3 CLI. T3 Code is a
  required external service; the board only reads its SQLite state. The browser vendors one MIT graph
  library and loads no CDN script.
- **Security headers and a same-origin CSP** are sent on every response; the details and the threat
  model are in [docs/security.md](docs/security.md).
- **T3 is the source of truth.** Do not point the workflow at a T3 database from a different user or a
  different T3 data directory; the CLI and the board must agree on the running server. The browser side vendors one MIT graph library, `board/static/vendor/cytoscape.min.js`, served from this repository rather than a CDN; it is not a runtime service.

## Testing

```bash
make test     # both suites
make check    # compile everything, then run both suites
make snapshot # write STATE.md: a measured snapshot for handoffs and reviews
```

| Suite | Covers |
|---|---|
| `tests/` | ticket store, transitions, approvals, proofs, watcher stages, release against a temporary bare remote, board HTTP API, limits, backups |
| `bridge/tests/` | command parsing, allowlist, thread resolution, ticket commands, polling loop against a fake Telegram server |

Rules the suites keep: no network, no real Telegram call, no real T3 call, no browser, and every suite
that overrides the report, backup or attachment directory points it at a temporary directory (or blanks
it to prove the state default, without writing there), so a test run cannot touch production data.
`tests.test_board` and `tests.test_backup` restore the overrides they set when a test ends; the other
suites set `T3_REPORTS_DIR` for the process and leave it set. One integration suite is skipped by
default:

```bash
T3_INTEGRATION=1 python3 -m unittest tests.test_integration_t3 -v
```

A real-browser check is optional and deliberately outside `make check` and CI: `tests/browser/smoke.js`
drives Chromium through Playwright over a running board (board, report and Second Brain at 390, 768 and
1440 px) and fails on console errors, CSP violations or horizontal overflow. Prerequisites and the exact
command are in [docs/browser-smoke.md](docs/browser-smoke.md); nothing is installed by this repository.

## Repository layout

```
board/          kanban HTTP server and single-page UI (no build step)
deploy/         systemd unit templates, install.sh, docker/ (smoke test, .env example)
config.example.json  safe starting configuration; edit the T3 paths and model values
Dockerfile      python:3.12-slim plus git, openssh-client, libatomic1 (for the T3 CLI)
docker-compose.yml  board by default, bridge and watcher under the "automation" profile
bridge/         Telegram ⇄ T3 bridge, example config, tests
scripts/        alert.py for systemd OnFailure
tickets/        SQLite store and CLI
tests/          workflow, release, board, limits, backup, integration
watcher.py      dev + test + release stages
docs/           architecture, API, operations
```

## Documentation

| File | Purpose |
|---|---|
| [README.md](README.md) | this file: usage and configuration |
| [docs/installation.md](docs/installation.md) | fresh-machine install: T3, config, token, services, optional components |
| [docs/agent-setup.md](docs/agent-setup.md) | agent-executable setup contract, checkpoints and completion report |
| [docs/architecture.md](docs/architecture.md) | components, data model, state machine, sequences |
| [docs/e2e-flow.md](docs/e2e-flow.md) | canonical end-to-end flow map with diagrams, stages, Next step, gates, evidence and deferred boundaries |
| [docs/usage.md](docs/usage.md) | how to use it, which workflow to pick, model and priority guidance, FAQ |
| [docs/report-structure.md](docs/report-structure.md) | what the final report is, every section, and why Independent review is only one tab |
| [docs/security.md](docs/security.md) | threat model, trust boundaries, controls and residual security risks |
| [docs/security-hardening-plan.md](docs/security-hardening-plan.md) | the bounded hardening follow-up: nonce CSP, rate limits and attachment preview |
| [docs/production-readiness-research.md](docs/production-readiness-research.md) | researched answer to "is anything left?": license, history, backups, metrics, with sources |
| [docs/production-readiness-implementation-plan.md](docs/production-readiness-implementation-plan.md) | the task-by-task plan for that research and the rulings on what stays deferred |
| [docs/public-release.md](docs/public-release.md) | owner runbook for the license, the history rewrite, tags and the T3 checkpoint refs |
| [docs/handoff-template.md](docs/handoff-template.md) | how to hand work to another thread without losing state |
| [docs/api.md](docs/api.md) | board HTTP API with payloads and curl examples |
| [docs/second-brain.md](docs/second-brain.md) | the read-only vault view: setup, data seam, path validation, graph behaviour, limits |
| [docs/browser-smoke.md](docs/browser-smoke.md) | the optional Playwright smoke test for the board UI: prerequisites, command, what it asserts |
| [docs/notifications.md](docs/notifications.md) | Telegram bridge, ticket approvals, reports, systemd failure alerts and the Docker caveat |
| [docs/documentation-audit-research.md](docs/documentation-audit-research.md) | source-backed audit of the deployment, T3, notification, Second Brain and E2E documentation |
| [docs/preset-field-visibility-research.md](docs/preset-field-visibility-research.md) | the New ticket preset/manual harness-model visibility contract and evidence |
| [docs/backlink-ux-research.md](docs/backlink-ux-research.md) | sourced research for backlink filtering and safe attachment opening |
| [docs/operations.md](docs/operations.md) | runbook: services, backup/restore, incidents, troubleshooting |
| [docs/docker.md](docs/docker.md) | container deployment: mounts, host networking, verification, troubleshooting |
| [RESEARCH.md](RESEARCH.md) | why the design looks like this, with the measured facts behind it |
| [SECURITY.md](SECURITY.md) | supported versions and the private channel for reporting a vulnerability |
| [AGENTS.md](AGENTS.md) | invariants an agent must keep when changing this code |
| [docs/autonomy.md](docs/autonomy.md) | the autonomous loop: decisions, enforcement, out of scope |
| [docs/adr-001-risk-trust-v1.md](docs/adr-001-risk-trust-v1.md) | V1 risk tier × trust level, evidence, eval and PR/auto-merge decisions |
| [spec/SPEC-risk-trust-v1.md](spec/SPEC-risk-trust-v1.md) | V1 feature contract and success criteria |
| [spec/SPEC-verify-gate.md](spec/SPEC-verify-gate.md) | Host verification gate (`verify-gate`) contract and as-built notes |
| [spec/SPEC-card-state-truth.md](spec/SPEC-card-state-truth.md) | Deterministic card/List state and action contract |
| [spec/SPEC-state-gallery-e2e.md](spec/SPEC-state-gallery-e2e.md) | Canonical E2E state/how-to matrix, diagrams, screenshots and freshness tests |
| [docs/adr-002-ticket-isolation-ui.md](docs/adr-002-ticket-isolation-ui.md) | V2 ticket isolation, blocked reports and test-gate decisions |
| [spec/SPEC-ticket-flow-e2e.md](spec/SPEC-ticket-flow-e2e.md) | V2 ticket isolation/board flow contract |
| [spec/SPEC-agent-next-step.md](spec/SPEC-agent-next-step.md) | Owner-triggered Next step for done tickets (V1) |
| [spec/SPEC-github-merge.md](spec/SPEC-github-merge.md) | GitHub merge observation, bounded polling and failed-check/conflict feedback |
| [spec/SPEC-prod-release.md](spec/SPEC-prod-release.md) | Opt-in post-merge deploy gate, verify and rollback contract |
| [spec/SPEC-ui-queue.md](spec/SPEC-ui-queue.md) | Queue scale controls: Done cap, sort/filter, archive and merge/deploy visibility |
| [docs/retry-evidence.md](docs/retry-evidence.md) | what a failed run records, and which failures may retry |
| [docs/test-command-detection.md](docs/test-command-detection.md) | what each project declares as its test command, and which declarations are safe unattended |
| [docs/ui-live-status.md](docs/ui-live-status.md) | what a running thread actually updates, heartbeat and upload measurements |
| [docs/ui-ticket-states.md](docs/ui-ticket-states.md) | per-card live state queries, reviewer state, tabs and list-view patterns |
| [CHANGELOG.md](CHANGELOG.md) | released versions |

## Known limitations

1. **A repository without a remote cannot release.** The stage fails loudly instead of skipping; CI runs on GitHub Actions for `main`.
2. **PR/auto-merge is opt-in and asynchronous.** With `gh` authenticated, `release.pullRequest.enabled` creates the PR and `release.autoMerge.enabled` requests GitHub auto-merge; the watcher then polls the PR via `release.mergePoll` and records the observed outcome. This repo does not provision rulesets/branch protection.
3. **Deploy is opt-in, project-owned and off by default.** `deploy.enabled=false` in the example; no built-in cloud provider, secret injection, canary or high-risk deploy exists. An enabled project must supply its own `deployCmd`/`verifyCmd` (and optional `rollbackCmd`) in config; interrupted or failed deploys are recorded and not retried automatically.
4. **Wall-clock budget only.** No token accounting, no provider quota guard, no cost report. Retries are bounded by counts (`retry.*`), not by spend.
5. **Editing is bounded.** A `done` ticket is final (its report is the record); a ticket a stage is working on needs `force`. Deleting keeps the report and an audit snapshot — there is no undelete.
6. **Attachments are copied paths, not binary ticket fields.** The board copies uploads to the state folder and passes their paths to the agent; images are not sent through `t3 thread send` itself. The finished report is delivered to Telegram as a markdown document, not a PDF.
7. **Telegram-only approvals.** WhatsApp was planned as a fallback and is not implemented.
8. **Metrics are process-local event aggregates.** `GET /healthz` reports ticket counts, watcher heartbeat age, pending approvals and backup age; `GET /metrics` adds event counts, eval/auto-merge status, attempts, recorded wall-clock and manual false-accept count. Merge/deploy observations live in ticket fields, events, reports and evidence (no external time-series history or alert rules ship); failures still reach the operator through `OnFailure=` and the bridge. Token/cost data is not exposed by the current provider path and is not fabricated.
9. **Model options are not applied per ticket.** The catalogue shows `thinking`/`variant`/`effort`,
   but `t3 thread start` has no flag for them, so the thread uses the project defaults.
10. **The Docker deployment uses host networking.** See [docs/docker.md](docs/docker.md) for the trade-off; the systemd units avoid it.

## License

[MIT](LICENSE) © 2026 Kelana Chandra Helyandika.

Use, fork, modify and redistribute it, including commercially; keep the copyright notice and the
permission notice with any substantial portion. The license covers the code in this repository. T3
Code is a separate product under its own license, and the vendored
`board/static/vendor/cytoscape.min.js` (Cytoscape.js, MIT) keeps its own notice.

Report a vulnerability privately, never in a public issue: [SECURITY.md](SECURITY.md).
