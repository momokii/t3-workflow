# t3-workflow

<img src="board/static/logo.svg" alt="" width="56" height="56">

[![check](https://github.com/momokii/t3-workflow/actions/workflows/check.yml/badge.svg)](https://github.com/momokii/t3-workflow/actions/workflows/check.yml)

`t3-workflow` is the ticket-to-delivery automation layer for [T3 Code](https://github.com/pingdotgg/t3code):
a ticket becomes a T3 agent thread, the host proves the result with a test command, an independent
reviewer and host verification gate it, and the passing change is pushed to its own branch. You drive
it from a local kanban board on the tailnet, a Telegram bridge, or the CLI/API.

Everything runs on one Linux host as standard-library Python under `systemd --user` (or Docker), with
no runtime Python dependencies and no browser build step. Prerequisites: Linux, Python 3.12+, `git`
and a running T3 Code installation; the only external services you connect beyond T3 are the ones you
choose: GitHub (`gh`), Telegram, a `brain` vault and project-owned deploy commands are optional.

**New here?** Read [What this is](#what-this-is), [How the pieces fit together](#how-the-pieces-fit-together),
[End-to-end flow](#end-to-end-flow), then [Quick start](#quick-start). For a fresh machine or an installing
agent, use [docs/installation.md](docs/installation.md) and [docs/agent-setup.md](docs/agent-setup.md).
For the full documentation index, see [docs/README.md](docs/README.md).

## Contents

- [What this is](#what-this-is)
- [How the pieces fit together](#how-the-pieces-fit-together)
- [End-to-end flow](#end-to-end-flow)
- [Quick start](#quick-start)
- [Board and UI](#board-and-ui)
- [Services](#services)
- [Commands](#commands)
- [Configuration](#configuration)
- [Gates, risk and evidence](#gates-risk-and-evidence)
- [Release, merge and deploy](#release-merge-and-deploy)
- [Next step for completed tickets](#next-step-for-completed-tickets)
- [Data, backups and reports](#data-backups-and-reports)
- [Security model](#security-model)
- [Testing and verification](#testing-and-verification)
- [Repository layout](#repository-layout)
- [Documentation](#documentation)
- [Known limitations](#known-limitations)
- [License](#license)

## What this is

`t3-workflow` sits between you and [T3 Code](https://github.com/pingdotgg/t3code). T3 owns projects,
threads, agents, provider/model catalogues and live runs. This repository owns the ticket queue, the
release gates, the evidence, the board and the optional notification/brain views.

| Piece | Responsibility |
|---|---|
| `tickets/store.py` | SQLite source of truth: tickets, allowed transitions, atomic claim, approvals, proofs, reports, evidence references, archive state and Next step side table |
| `watcher.py` | Stage executor: claim/dev, sync, host test, independent review, host verification, release, merge observation, opt-in deploy and queued Next step runs |
| `tickets/verify_gate.py` | Host verification gate: run the repo-owned test command on the reviewed tree and classify `PASS`/`FAIL`/`BLOCKED` |
| `tickets/github_merge.py` + `tickets/github.py` | Normalize `gh pr view` state/checks, classify merge outcomes, send failed-check/conflict feedback, create PRs and request auto-merge |
| `tickets/prod_release.py` | Opt-in project-owned deploy gate: run `deployCmd` then mandatory `verifyCmd`, with optional `rollbackCmd` |
| `tickets/next_step.py` | Compute real follow-up candidates (`reapply` or `integrate`) for done tickets and build prompts/artifacts |
| `tickets/evidence.py` + `tickets/eval_gate.py` | Structured evidence manifest with hashes and the eval gate for `AGENTS.md`, `.agents/**`, `skills/**`, `prompts/**`, `docs/features/**` and `evals/**` changes |
| `bridge/t3_bridge.py` | Telegram long-poll bridge: read/write threads, create tickets, decide approvals, deliver reports |
| `board/` | Local kanban HTTP server and single-page UI, including the read-only Second Brain destination |
| `scripts/alert.py` | One Telegram alert when a `t3-*` systemd unit fails |

What this repository does **not** own: T3 Code's projects, threads and agent runs; your project
repositories and their test/deploy commands; GitHub rulesets, required checks or Actions; your
Telegram bot; your `~/brain` vault; or the `t3-brain` implementation. Those remain yours or the
separate project's. This repo reads T3's `statev2.sqlite` read-only and never writes to it.

## How the pieces fit together

```mermaid
flowchart LR
    subgraph T3["T3 Code (required)"]
        T3S["T3 server"]
        T3DB[("statev2.sqlite read-only")]
        T3C["t3 CLI"]
        AG["Installed agents / models"]
    end

    subgraph REPO["t3-workflow (one host, stdlib Python)"]
        BD["board/server.py + UI"]
        WT["watcher.py"]
        BR["bridge/t3_bridge.py"]
        ST[("tickets.sqlite")]
        ART["reports / evidence / backups"]
    end

    subgraph OTHER["Optional parts you connect"]
        GH["GitHub + gh CLI"]
        TG["Telegram bot"]
        BRAIN["~/brain + brain CLI<br/>(t3-brain reference)"]
        PROJ["Project git repos<br/>test_cmd + deploy commands"]
    end

    T3S --- T3DB
    T3C --> T3S
    AG --- T3S
    BD --> T3DB
    BD --> T3C
    WT --> T3C
    BD --> ST
    WT --> ST
    BR --> ST
    ST --> ART
    WT --> PROJ
    WT -.->|opt-in PR and auto-merge| GH
    BD -.->|read-only notes and graph| BRAIN
    BR <--> TG
```

### Related parts and setup

| Part | Required? | What it does in the loop | Setup | Details |
|---|---|---|---|---|
| **T3 Code server + `t3` CLI + signed-in agent** | **Yes**, for any ticket | Owns projects, threads, runs and model providers; the watcher starts/continues threads through the CLI and reads the database read-only | Official installer in [installation.md](docs/installation.md#1-install-and-start-t3-code); install/sign in to at least one agent and register a project with `t3 project add <abs-path> --title <name>` | [installation.md](docs/installation.md), [architecture.md](docs/architecture.md) |
| **Target project git repository + T3 project** | **Yes**, one per project you automate | Clean workspace, `test_cmd`, real changes, optional release remote and deploy commands | `t3 project add <abs-path> --title <name>`; add a project default/test command in config or the ticket | [usage.md](docs/usage.md), [test-command-detection.md](docs/test-command-detection.md) |
| **This repository: board + watcher + backup timer** | **Yes**, core install | Ticket queue, gates, report/evidence, board, watcher loop and daily backup snapshot | Clone, `make check`, `config.example.json` → config, token in `board.env`, `deploy/install.sh` | [installation.md](docs/installation.md), [operations.md](docs/operations.md) |
| **GitHub CLI `gh` + GitHub repo protection** | Optional (needed for PR/auto-merge/merge polling) | Creates the ticket PR, requests GitHub auto-merge, polls merge/check state; required status check gates the merge | Authenticate `gh auth login`; configure ruleset + required check in the repository; enable `release.pullRequest`/`autoMerge` deliberately | [installation.md](docs/installation.md#11-optional-github-pr-auto-merge-and-deploy), [operations.md](docs/operations.md#merge-polling-and-deploy-operations) |
| **Telegram bot + bridge** | Optional | Remote commands, ticket approvals, state notifications, report delivery | Separate `~/.config/t3-bridge/config.json` (mode `600`); run `bridge/t3_bridge.py` via `t3-bridge` | [notifications.md](docs/notifications.md), [installation.md](docs/installation.md#8-optional-telegram-bridge) |
| **Second Brain vault: `t3-brain` / `brain` CLI** | Optional | Read-only note list, graph and note dialog inside the board from `~/brain`; the board never writes the vault | Clone [`t3-brain`](https://github.com/momokii/t3-brain), run `make check && make sync`, put `BRAIN_VAULT`/`BRAIN_BIN` in `board.env` | [second-brain.md](docs/second-brain.md#setup), [installation.md](docs/installation.md#9-optional-second-brain) |
| **Eval harness (`evals/` + holdout key)** | Required only for changes to `AGENTS.md`, `.agents/**`, `skills/**`, `prompts/**`, `docs/features/**` or `evals/**` (or configured `evals.requiredPaths`) | Checks broken/working/missing fixtures, frozen holdout and independent judge before auto-merge | Configure `evals.*`, keep the holdout key outside the worker workspace; record with `tickets/cli.py eval-result` | [usage.md](docs/usage.md#risk-trust-evidence-and-auto-merge-v1), [spec/SPEC-risk-trust-v1.md](spec/SPEC-risk-trust-v1.md) |
| **Project-owned deploy commands** | Optional; off by default | After an observed merge, runs `deployCmd` then mandatory `verifyCmd`, with optional `rollbackCmd` | Add `deploy.projects.<project>.{deployCmd,verifyCmd,rollbackCmd}` where `<project>` matches the ticket's `project` field (T3 project title or absolute path, case-insensitive); enable `deploy.enabled` only when tested | [usage.md](docs/usage.md#merge-observation-and-opt-in-deploy), [operations.md](docs/operations.md#merge-polling-and-deploy-operations) |
| **Docker / Compose** | Optional alternative runtime | Containerised board/watcher/bridge with host networking and mounted T3/project paths | `deploy/docker/.env.example` → `.env`; read [docker.md](docs/docker.md) before mixing with systemd | [docker.md](docs/docker.md) |
| **Tailscale (or loopback + SSH tunnel)** | For remote board access | Access boundary: board binds the tailnet IP or `127.0.0.1`, never `0.0.0.0` | Install Tailscale; `deploy/install.sh --host "$(tailscale ip -4 | head -1)"` | [installation.md](docs/installation.md), [security.md](docs/security.md) |

The separate repositories behind optional integrations are
[`t3-brain`](https://github.com/momokii/t3-brain) and the reference T3 Code project at
[`pingdotgg/t3code`](https://github.com/pingdotgg/t3code). All paths in configuration are absolute
paths on the machine running the services.

## End-to-end flow

```mermaid
flowchart LR
    BL["backlog"] --> RD["ready"]
    RD -->|claim: clean tree + start_sha| DEV["in-progress<br/>T3 dev thread"]
    DEV -->|thread completed| TEST["testing<br/>host runs test_cmd"]
    TEST -->|exit non-zero| DEV
    TEST -->|exit 0| REV["review<br/>independent T3 reviewer"]
    REV -->|VERDICT: REJECT| DEV
    REV -->|VERDICT: ACCEPT| HV["host verification<br/>test_cmd + tree baseline"]
    HV -->|FAIL: findings to dev| DEV
    HV -->|BLOCKED / missing verdict / budget| BLK["blocked<br/>report + evidence kept"]
    HV -->|PASS: source host| REL["release<br/>ticket branch push"]
    REL -->|opt-in PR + auto-merge| GH["GitHub PR / required check"]
    REL --> DONE["done<br/>report + evidence"]
    GH -->|merge polling| MERGE{"merge state"}
    MERGE -->|conflict / checks_failed| DEV
    MERGE -->|closed / blocked| DONE
    MERGE -->|merged| DEP["opt-in deploy<br/>deploy → verify → rollback"]
    DEP --> DONE
    DONE -->|owner-triggered Next step| NS["reapply linked follow-up<br/>or integrate validated temp worktree"]
    NS -->|reapply| DEV
    NS -->|integrate after test + review| REL
```

Canonical diagram: ![End-to-end ticket flow](board/static/shots/flow-e2e.svg)

| Stage | Trigger | What the watcher does | Evidence / exit |
|---|---|---|---|
| **Intake** | Ticket created via board, CLI, API or Telegram | Validates project, profile/provider/model against config/T3 catalogue; records risk, trust snapshot, priority, test command, attachments and optional approval gate | `created` event; `backlog` or `ready` |
| **Claim / dev** | `ready`, free slot (`watcher.maxConcurrent`), approval satisfied | Refuses a dirty workspace; atomically claims with `start_sha`; starts a new T3 thread or continues the ticket's existing thread; captures final assistant outcomes | `claimed`, `thread`, `dev-outcome`; `in-progress` |
| **Host test** | Thread completed / idle | Runs the ticket's repo-owned `test_cmd` (or asks the dev thread for one `TEST COMMAND:` line when empty, which is **not** auto-merge proof); exit code decides | `proof` `[PASS]` or findings back to dev; bounded by `retry.maxTestAttempts` |
| **Independent review** | Test proof PASS | Fresh T3 thread with the ticket body, proof, `git status` and diff; must end `VERDICT: ACCEPT` or `VERDICT: REJECT`; verdict is anchored to run/tree | `verify-accept` / `verify-reject` / infra retry bounded; reject/findings go to dev |
| **Host verification** | Reviewer ACCEPT | Runs the repo-owned `test_cmd` once on the reviewed tree and records `verify_result` (`PASS|FAIL|BLOCKED`) with source `host`, command, exit, duration, baseline, timestamp and sanitized tail | Only unchanged tree + exit 0 is `PASS`; `FAIL` bounces to dev; anything else is `BLOCKED` and blocks; see [SPEC-verify-gate.md](spec/SPEC-verify-gate.md) |
| **Release** | Review accepted + host PASS | Commits only the ticket's own paths from `start_sha`, pushes `ticket/T-xxxx-<slug>` (never base), writes PR body, compare link and report/evidence; optionally creates a PR and requests GitHub auto-merge | Branch, compare/PR link, changed files, `done`, report + manifest |
| **Merge observation** | `done` ticket with a PR URL | Polls GitHub via `gh pr view`; records `pending`, `merged` (commit + timestamp), `closed`, `conflict`, `checks_failed` or `blocked`; failed checks/conflict stay `done` and send bounded feedback to the dev thread | Bounded by `release.mergePoll.*`; terminal states stop polling; [SPEC-github-merge.md](spec/SPEC-github-merge.md) |
| **Opt-in deploy** | Merged ticket + `deploy.enabled=true` + all gates pass | Runs project-owned `deployCmd` then mandatory `verifyCmd`; failure runs optional `rollbackCmd`; records exit/output/state | High risk/protected paths never deploy; interrupted deploy is marked `failed` and not retried; [SPEC-prod-release.md](spec/SPEC-prod-release.md) |
| **Next step** | Owner opens a `done` card's Next step dialog | `reapply` creates one linked `ready` follow-up on the current base; `integrate` validates a temp worktree with an agent, host test and independent reviewer, then uses PR/auto-merge or typed-confirmed direct push | Side table `next_steps`; parent stays `done`; failures preserve worktree and evidence |

The canonical stage contract, gates, state table and deferred boundaries are in
[e2e-flow.md](docs/e2e-flow.md); sequence diagrams and data model are in
[architecture.md](docs/architecture.md). Failures that a retry can plausibly fix are bounded;
configuration errors, unknown models and rejections do not loop silently.

## Quick start

**T3 Code is required.** Install and sign in to at least one T3 agent first; see
[installation.md](docs/installation.md#1-install-and-start-t3-code) and
[agent-setup.md](docs/agent-setup.md) for an agent-executable checklist.

```bash
git clone https://github.com/momokii/t3-workflow.git
cd t3-workflow
make check                                  # compile + hermetic tests; must exit 0

# configuration: edit t3.cli and t3.dbPath; add a model preset if the CLI will create tickets
install -d -m 700 ~/.config/t3-workflow
cp -n config.example.json ~/.config/t3-workflow/config.json
chmod 600 ~/.config/t3-workflow/config.json

# board token (mutating POSTs and Second Brain routes; keep mode 600)
if ! grep -q '^T3_BOARD_TOKEN=' ~/.config/t3-workflow/board.env 2>/dev/null; then
  (umask 077; printf 'T3_BOARD_TOKEN=%s\n' "$(python3 -c "import secrets; print(secrets.token_hex(16))")" \
    >> ~/.config/t3-workflow/board.env)
fi

# database + loopback smoke
python3 tickets/cli.py init
set -a; . ~/.config/t3-workflow/board.env; set +a
python3 board/server.py --host 127.0.0.1 --port 8787 --token "$T3_BOARD_TOKEN"
```

Open `http://127.0.0.1:8787/`, register a project (or `t3 project add /absolute/path --title name`),
and create a ticket. Check the dry run before letting the loop run:

```bash
python3 watcher.py --once --dry-run
```

For a persistent install, use the systemd units or Docker:

```bash
deploy/install.sh --print
deploy/install.sh --host "$(tailscale ip -4 | head -1)" --port 8787
systemctl --user daemon-reload
systemctl --user enable --now t3-bridge t3-watcher t3-board t3-backup.timer
```

Optional parts are independent: without Telegram, `gh`, Second Brain or deploy commands the core
loop still works. Set them up from the [related-parts table](#related-parts-and-setup) when needed.
For Docker, see [docs/docker.md](docs/docker.md) and use either compose services or systemd units,
never both for the same state directory.

## Board and UI

![Board overview](board/static/shots/board.png)

*Point-in-time board screenshot; the board's `/guide` and [docs/e2e-flow.md](docs/e2e-flow.md#state-and-action-matrix-canonical-how-to)
hold the canonical state/action matrix and the latest state gallery.*

- **Active-first layout.** The board opens on Ready, In progress, Testing, Review and Blocked. Backlog
  and Done are counted full-width shelves (Done is capped to the newest 6 cards with a session-only
  **Show all Done** control) so the active rail stays readable at any queue size.
- **Filters and URL state.** Search, project, risk, priority and sort (`newest`, `priority`, `risk`,
  `project`) apply to Board and List; `q`, `project`, `risk`, `priority`, `sort`, `show`, `view` and
  `archived` are URL-first and survive reload. **More → Show archived** (`?archived=1`) shows archived
  Done/Backlog tickets with a badge and Unarchive action.
- **Cards and state contract.** A card shows id, title, project, priority and exceptions; Done cards
  always show `review: … · verify: …` (plus `no thread recorded` when applicable), a Next-step row and
  a compact ship line once merge/deploy observations exist. One contextual primary action is visible
  (**Move**, **Retry**, **Live**, **Next step**, **History** or **Report**). **More actions** holds the
  report, thread details, History when Next step is primary, Edit on non-Done tickets,
  Move…/Force move…, Archive/Unarchive and Delete. **Done is final (no Edit)**; Force move is a recorded
  `forced` override.
- **Next step.** A `done` card offers **Next step** only when the backend computes a real candidate
  (`reapply` or `integrate`), previews real SHAs in a token-guarded dialog and queues one run; History
  remains available for the thread record. Failed or moved-base integrations block with evidence and
  never force-push.
- **Reports and approvals.** The report dialog shows the final report in tabs (Summary, Test command,
  What was asked, Result, Deliverables, Evidence, Independent review, History) with a full-page/raw
  Markdown view. Pending approvals appear on the card; the live modal shows thread steps and messages
  and can answer a waiting thread.
- **Queue and accessibility.** Cards support keyboard/single-pointer Move controls, drag-and-drop,
  visible focus, skip/labels, dark/light/system themes, reduced motion and a compact mobile layout
  (one active stage at a time). The **Guide** link (`/guide`) explains states, priorities, review,
  verification and gates.
- **Second Brain (`/#brain`).** Optional read-only destination showing the `~/brain` vault as a
  searchable note list plus an interactive graph (hover info, filters, local graph, Preview/Raw
  Markdown, backlinks, Copy Markdown/path, Obsidian deep link). The list is the keyboard-accessible
  alternative to the canvas. Setup: [docs/second-brain.md](docs/second-brain.md#setup).

The canonical card/state contract is in [spec/SPEC-card-state-truth.md](spec/SPEC-card-state-truth.md);
queue scale controls are in [spec/SPEC-ui-queue.md](spec/SPEC-ui-queue.md) and the canonical state/action
gallery is in [docs/e2e-flow.md](docs/e2e-flow.md#state-and-action-matrix-canonical-how-to).

## Services

Installed as `systemd --user` units; templates live in `deploy/` and `deploy/install.sh` renders them
with the repository path, Python interpreter, board host and port. It writes files and stops there;
it does not enable or start anything for you.

| Unit | What it runs | Schedule / notes |
|---|---|---|
| `t3-board.service` | `board/server.py --host <tailnet-ip> --port 8787` | Continuous; binds Tailscale IP (never `0.0.0.0`) |
| `t3-watcher.service` | `watcher.py --loop` | Every `watcher.intervalSeconds` (default 120) |
| `t3-bridge.service` | `bridge/t3_bridge.py` | Optional Telegram long polling |
| `t3-backup.service` + `t3-backup.timer` | `tickets/cli.py backup --keep 7` | Daily at 03:20 local; persistent timer |
| `t3-alert@.service` | `scripts/alert.py %i` | Invoked by `OnFailure=` in `[Unit]` of long-running units |

Every long-running unit sets `OnFailure=t3-alert@%N.service` in the `[Unit]` section (not `[Service]`).
The board and watcher units include `~/.local/bin` in `PATH` so `gh` is found. See
[operations.md](docs/operations.md) for start/stop, pause, token rotation, upgrades, backup/restore,
incidents and observability; see [notifications.md](docs/notifications.md) for the bridge and alerts.

## Commands

### From Telegram

The optional bridge polls Telegram and forwards allowlisted chats to T3/tickets. Full command semantics
are in [notifications.md](docs/notifications.md).

| Command | Effect |
|---|---|
| `/projects`, `/threads <project>`, `/ctx <thread> [n]` | List projects, project threads, or thread context |
| `/send <thread or project> <text>` | Send a message (or queue a turn on a busy thread) |
| `/new <project> <text>` | Start a new T3 thread |
| `/tickets [status]`, `/ticket <project> <text>` | List or create a ticket in `backlog` |
| `/pending`, `/approve <id> [note]`, `/reject <id> [note]` | Inspect/decide approvals once |
| `/report <ticket>`, `/id`, `/help` | Deliver the saved report, show chat id, help |

### From the board

Use **＋ Ticket** to create a ticket (title, project, harness/model from T3's live catalogue or a
preset, context, attachments, Test gate, risk tier, priority, optional approval), **Register project**
(writes through `t3 project add`), **Adopt thread** (turn an existing T3 thread into a `ready` ticket
without starting a duplicate), and **More** for Adopt thread, Register project, Check now, Show
archived, watcher heartbeat, time zone, Board legend and Guide. See [Board and UI](#board-and-ui).

### From the terminal

```bash
python3 tickets/cli.py init
python3 tickets/cli.py profiles
python3 tickets/cli.py add "Title" --project t3-workflow --profile agent --test "make check"
python3 tickets/cli.py list [--status ready]
python3 tickets/cli.py show T-0001
python3 tickets/cli.py move T-0001 ready [--note "..."] [--force]
python3 tickets/cli.py edit T-0001 --risk-tier low --trust-level T2
python3 tickets/cli.py report T-0001 [--out reports/T-0001.md]
python3 tickets/cli.py backfill T-0001 T-0002       # recapture outcomes/changes
python3 tickets/cli.py backup [--offsite DIR] [--keep 7]
python3 tickets/cli.py trust --project t3-workflow --level T2 --reason "manual review"
python3 tickets/cli.py verify-result T-0001 PASS --details "fixture + build match"
python3 tickets/cli.py artifact T-0001 --type screenshot --path ./shot.png
python3 tickets/cli.py eval-result T-0001 --file eval.json
python3 tickets/cli.py evidence-manifest T-0001

python3 watcher.py --once [--dry-run]
python3 watcher.py --loop [--interval 120]

make check          # compile + tests
make snapshot       # regenerate local STATE.md (git/services/tickets/catalogue)
make selftest       # bridge config check + model profiles
make dry-run        # one watcher step, no side effects
```

`tickets/cli.py verify-result` records source `manual` for legacy/inspection and is **never** enough
for auto-merge; the watcher's host verification gate records source `host`. The `models` section starts
empty in `config.example.json`; add a preset from the board picker or copy one from `GET /api/catalog`
before using `--profile`.

## Configuration

`~/.config/t3-workflow/config.json` (mode `600`). Start from [`config.example.json`](config.example.json);
it is the authoritative safe default and every integration is opt-in. Replace the `CHANGE_ME` T3
paths and add model presets; values below are illustrative only. Telegram has its own
`~/.config/t3-bridge/config.json` documented in [`bridge/config.example.json`](bridge/config.example.json)
and [notifications.md](docs/notifications.md).

```json
{
  "models": { "agent": { "provider": "your-provider-instance-id", "model": "your-model-slug" } },
  "defaults": { "profile": "agent" },
  "projects": {},
  "watcher": { "enabled": true, "intervalSeconds": 120, "maxConcurrent": 1 },
  "limits": { "maxInProgressMinutes": 180, "maxTestDiscoveryMinutes": 30 },
  "release": {
    "enabled": false, "remote": "origin", "mode": "branch", "baseBranch": "main",
    "pullRequest": { "enabled": false },
    "autoMerge": { "enabled": false, "method": "squash" },
    "mergePoll": { "enabled": true, "maxAttempts": 360, "timeoutMinutes": 720, "maxErrors": 3 }
  },
  "nextStep": { "directBasePush": false },
  "deploy": { "enabled": false, "minTrust": "T3", "projects": {} },
  "verification": {
    "enabled": true, "profile": "", "maxAttempts": 2,
    "maxInfraAttempts": 2, "timeoutMinutes": 20, "maxDiffBytes": 60000
  },
  "retry": { "maxThreadAttempts": 3, "maxTestAttempts": 3, "maxQuotaAttempts": 3, "quotaBackoffMinutes": 60 },
  "risk": { "defaultTier": "high" },
  "trust": { "default": "T0", "projects": {} },
  "evals": { "maxRounds": 3, "maxWorkers": 2, "maxMinutes": 30, "requireDifferentJudge": true },
  "t3": { "cli": "/home/you/.local/bin/t3", "dbPath": "/home/you/.t3/userdata/statev2.sqlite", "timeoutSeconds": 180 }
}
```

| Key | Meaning |
|---|---|
| `models.<name>` | A preset: provider instance id + model slug (human-edited config; never invented by the watcher) |
| `defaults.profile` | Default profile when a ticket names none |
| `projects.<name>` | Optional project defaults (`test_cmd`, `profile`) |
| `watcher.enabled`, `intervalSeconds`, `maxConcurrent` | Loop on/off, step interval and active-slot limit |
| `limits.maxInProgressMinutes`, `maxTestDiscoveryMinutes` | Stuck/overrun ticket budget and test-discovery timeout (`0` disables) |
| `release.enabled`, `remote`, `mode`, `baseBranch` | Branch push stage; only `mode: branch` is supported; base branch is never pushed |
| `release.pullRequest.enabled` | Create a GitHub PR after pushing the ticket branch (default `false`) |
| `release.autoMerge.enabled`, `method` | Request GitHub auto-merge when the risk × trust gate passes (default `false`) |
| `release.mergePoll.*` | Observe PR outcome/checks after `done`; never infer a merge from an auto-merge request |
| `nextStep.directBasePush` | Allow typed-confirmed direct base push for `integrate` when PR/auto-merge is unavailable (default `false`) |
| `deploy.enabled`, `minTrust`, commands | Opt-in post-merge deploy; `projects.<project>.deployCmd`/`verifyCmd`/`rollbackCmd`; high risk never deploys |
| `verification.*` | Independent reviewer attempts/infra retries/timeout/diff size |
| `retry.*` | Bounded thread, test and quota retry budgets |
| `risk.defaultTier`, `trust.default`, `trust.projects` | Risk tier fallback (`high`) and trust ceiling (`T0..T4`); promote project trust only with `tickets/cli.py trust` (audited) |
| `evals.*` | Eval rounds/workers/minutes and independent-judge requirement |
| `t3.cli`, `t3.dbPath`, `timeoutSeconds` | T3 binary, SQLite database belonging to the running server and CLI timeout |

The board token lives in `~/.config/t3-workflow/board.env` (`T3_BOARD_TOKEN`, mode `600`); optional
`BRAIN_VAULT` and `BRAIN_BIN` also go there. Telegram credentials live in
`~/.config/t3-wa-notify/config.json` (inherited by bridge and alert script; bridge config may override).
Never commit live config, tokens or state files.

## Gates, risk and evidence

Tickets carry `risk_tier` (`low|medium|high`, default `high`) and a `trust_level` snapshot (`T0..T4`).
Trust is configured per project (`trust.default: T0`, `trust.projects`) and promoted manually with an
audit row; a ticket can lower but never raise its project ceiling:

```bash
python3 tickets/cli.py trust --project t3-workflow --level T2 --reason "manual review"
```

| Risk | Minimum trust for auto-merge | Auto-merge / deploy |
|---|---|---|
| `low` | `T2` | Auto-merge only when every gate passes; deploy needs `minTrust` (default `T3`) and `deploy.enabled=true` |
| `medium` | `T3` | Same gates; T3+ trust |
| `high` | Any | **Never** auto-merges or deploys (protected paths force effective high) |

Protected path defaults include `.github/**`, `Dockerfile`, `docker-compose.yml`, `deploy/**`,
`migrations/**`, `auth/**`, `payment/**`, `**/.env*`, `config*.json`, `cloudbuild.yaml`,
`compose.yaml`; override `risk.protectedPaths` only when you accept the blast radius.

**Gate distinction is intentional:** reviewer `VERDICT: ACCEPT|REJECT` is separate from host
verification `verify_result` (`PASS|FAIL|BLOCKED`). After `ACCEPT`, the watcher runs the repo-owned
`test_cmd` once on the reviewed tree and records source `host`, baseline, command, exit code, duration,
timestamp and sanitized output tail. `PASS` requires exit 0 with unchanged before/after tree
fingerprints; `FAIL` bounces findings to the dev thread within `retry.maxTestAttempts`; missing or
auto-discovered command, missing anchor, changed tree, timeout or launch error is `BLOCKED` and blocks
with report/evidence. `BLOCKED` is never `PASS`. Manual `tickets/cli.py verify-result` records source
`manual` and never qualifies for auto-merge. See [spec/SPEC-verify-gate.md](spec/SPEC-verify-gate.md).

Auto-merge additionally requires all of: PR creation enabled, repo-owned `test_cmd` (automatic
discovery never counts), `[PASS]` proof, host-sourced PASS anchored to the reviewed tree
(`verify_result_source=host`, `verify_result_baseline == verify_baseline`), reviewer ACCEPT anchored
to run/tree, recorded commit/change set, no approval/forced move, and eval `PASS` when paths touch `AGENTS.md`, `.agents/**`, `skills/**`, `prompts/**`,
`docs/features/**` or `evals/**` (or configured `evals.requiredPaths`). Evals reject wrong verdicts, hard failures, incomplete
rubric and over-budget runs; a holdout key must live outside the worker workspace and a different-model
judge is required by default. `10/10` is evidence for its cases, not certification.

Evidence is a structured manifest under `T3_EVIDENCE_DIR` (default state `evidence/T-xxxx.json`)
recording risk/trust/reasons, commit/files/stat, proof, verification provenance and output, reviewer
model/thread/run/tree, eval result and artifact paths with SHA-256 (missing artifacts get no hash).
Reports (`reports/T-xxxx.md` + standalone `.html` + `.pr.md`) are generated from state and never
hand-edited; blocked/next-step runs also keep report and evidence. See
[report-structure.md](docs/report-structure.md) and [autonomy.md](docs/autonomy.md).

## Release, merge and deploy

- **Branch-only by default.** Release refuses without `[PASS]` proof, requires `HEAD == start_sha`, and
  commits only the ticket's own changed paths. It pushes `ticket/T-xxxx-<slug>` to `release.remote`;
  the base branch is never pushed. Missing remote, moved HEAD, unsupported mode or failed push fails
  loudly/blocks instead of silently skipping.
- **PR and auto-merge are opt-in.** With `release.pullRequest.enabled` and authenticated `gh`, the
  watcher creates a PR; with `release.autoMerge.enabled` it requests `gh pr merge --auto` only when the
  risk × trust × evidence gate passes. Ruleset/branch protection and required checks are owned by the
  GitHub repository; the ticket branch is never force-pushed.
- **Merge observation is built in.** `release.mergePoll` polls done tickets with a PR URL through
  `gh pr view`, records `pending|merged|closed|conflict|checks_failed|blocked`, merge commit/timestamp
  and check summary. `conflict`/`checks_failed` keep the ticket `done` and send one bounded feedback
  message into the dev thread when one exists; closed is recorded without feedback; terminal states
  stop polling. See [spec/SPEC-github-merge.md](spec/SPEC-github-merge.md).
- **Deploy is opt-in and project-owned.** `deploy.enabled` is `false` by default. When enabled, a
  merged ticket passing every gate runs the project's `deployCmd` then mandatory `verifyCmd` in the
  project directory; failure runs optional `rollbackCmd`. High risk/protected paths never deploy;
  timeout/launch errors and failed rollback are explicit; interrupted `running` deploy becomes `failed`
  with "not retried automatically". Output is sanitized/bounded and recorded in report/evidence while
  `/api/tickets` hides `deploy_command`/`deploy_output`. No built-in cloud provider, secret manager,
  canary or automatic retry exists. See [spec/SPEC-prod-release.md](spec/SPEC-prod-release.md).

For a fresh GitHub setup (install/authenticate `gh`, protect the base branch, enable flags, promote
trust, configure deploy commands and rollback), follow
[installation.md](docs/installation.md#11-optional-github-pr-auto-merge-and-deploy) and the incident/
runbook procedures in [operations.md](docs/operations.md#merge-polling-and-deploy-operations).

## Next step for completed tickets

A `done` card offers **Next step** as its contextual primary action only when the backend computes a
real follow-up from the recorded branch, base, report/evidence and clean workspace; otherwise it keeps
History or Report and shows `Next step unavailable: <reason>`.

- **Reapply** (`kind=reapply`) appears when a ticket branch is stacked, old or unsafe to integrate.
  Confirming creates one linked follow-up ticket in `ready` with copied project/test/profile/risk/trust
  fields, parent description/report/evidence paths, source branch/SHA and current base SHA; the normal
  watcher pipeline runs it, and the parent stays `done`.
- **Integrate** (`kind=integrate`) appears for a clean single ticket commit ahead of the base. It runs
  in a clean temporary worktree under `<state>/next-step-worktrees/`, starts an integration agent,
  runs the repo-owned host test and an independent reviewer anchored to the diff/fingerprint, then
  finalizes through configured PR/auto-merge or, only when `nextStep.directBasePush=true` and the owner
  types the exact confirmation phrase, a direct base push. Failures/moved base/missing verdict block
  with report/evidence and preserve the worktree; no force-push.
- Runs live in the `next_steps` side table with `queued|in-progress|testing|review|done|blocked`; only
  the watcher executes them, one active per ticket, and HTTP only validates/enqueues. Details:
  [spec/SPEC-agent-next-step.md](spec/SPEC-agent-next-step.md) and
  [docs/usage.md](docs/usage.md#next-step-for-completed-tickets-v1).

## Data, backups and reports

| Path | Contents |
|---|---|
| `~/.local/state/t3-workflow/tickets.sqlite` | tickets, events, approvals, trust audit, Next step table and evidence references |
| `~/.local/state/t3-workflow/attachments/` | uploaded ticket files (token-guarded, not inside SQLite) |
| `~/.local/state/t3-workflow/reports/` | `T-xxxx.md`, `T-xxxx.html` (standalone page), `T-xxxx.pr.md` and `T-xxxx.next-step-N.md` |
| `~/.local/state/t3-workflow/evidence/` | `T-xxxx.json` manifests and `T-xxxx.next-step-N.json` (override `T3_EVIDENCE_DIR`) |
| `~/.local/state/t3-workflow/next-step-worktrees/` | temporary worktrees for active/blocked integration runs |
| `~/.local/state/t3-workflow/backups/` | five stamp-matched snapshot families: SQLite, reports, attachments, evidence manifests and bridge audit JSONL; retention 7 per family |
| `~/.local/state/t3-bridge/audit.jsonl` | every bridge command/decision; append-only, mode `600` |

`tickets/cli.py backup [--offsite DIR]` uses SQLite's backup API for a consistent snapshot while
services run; `--offsite` copies the same snapshot with the same retention. Lists, ticket reports and
deletion preserve evidence: a deleted ticket keeps its report file and a `deleted` event with a row
snapshot. Restore and drill procedures: [operations.md](docs/operations.md#restore); alerting and
notifications: [notifications.md](docs/notifications.md).

## Security model

- **Telegram is untrusted input.** Only chat ids listed in `telegram.allowChatIds` are served; others are
  logged and dropped. Keep bot tokens, `T3_BOARD_TOKEN`, `gh` credentials and `board.env` private.
- **Every mutating `POST` needs `X-Board-Token`.** The only tokenless `POST` routes are the read-only
  aliases `POST /healthz` and `POST /api/catalog`, which write nothing. Ordinary `GET` is open to the
  tailnet (the access boundary) except `/api/fs`, attachment routes and every `/api/brain/*` route,
  which require the token. Tokens are compared in constant time.
- **Second Brain is a read-only proxy.** The board calls the `brain` CLI with an argument vector and
  `shell=False`, never calls `brain put`, never writes `~/brain` or parses wikilinks itself; note paths
  are validated against traversal, non-`.md` suffixes and symlink components.
- **The release stage never pushes the base branch** and refuses a ticket without passing proof.
- **Shell execution is owner-owned.** `test_cmd`, auto-discovered test commands, `deployCmd`,
  `verifyCmd` and `rollbackCmd` run through a shell in the project directory by design. Only use
  trusted projects/agents, configure commands you own and review tickets before moving them to
  `ready`; the default deploy flag is off, high-risk/protected paths never auto-merge or deploy, and
  deploy output is bounded/sanitized and hidden from the open ticket API.
- **No Python runtime dependencies:** standard library plus the T3 CLI; the only browser dependency is
  the vendored MIT `board/static/vendor/cytoscape.min.js` loaded from this repository (no CDN, no
  build step). Every response carries security headers and a nonce-based same-origin CSP.
- **T3 is the source of truth.** Point the CLI and board at the running T3 server's database; do not
  share a state directory between a systemd watcher and a compose watcher.

Threat model and residual risks: [docs/security.md](docs/security.md); responsible disclosure:
[SECURITY.md](SECURITY.md).

## Testing and verification

```bash
make test        # both suites verbosely
make check       # compileall + both suites (what CI runs)
make snapshot    # write ignored local STATE.md from measured state
```

| Suite | Covers |
|---|---|
| `tests/` | store/transitions/approvals/proofs, watcher stages (dev/test/review/host verification/release/merge/deploy/Next step), board HTTP API/UI contracts, limits, backup/restore, docs/language guards, optional integration T3 test (skipped unless `T3_INTEGRATION=1`) |
| `bridge/tests/` | Telegram command parsing, allowlist, thread resolution, ticket commands and polling loop against a fake Telegram server |

Tests are hermetic: no network, real Telegram, real T3 or browser calls, and state/reports/evidence/
attachments are redirected to temporary directories. One opt-in integration test requires a live T3:

```bash
T3_INTEGRATION=1 python3 -m unittest tests.test_integration_t3 -v
```

`make check` is the gate before commits and CI;
`.github/workflows/check.yml` runs it read-only with pinned action SHAs. Optional browser smoke
(`tests/browser/smoke.js`, Playwright/Chromium) is deliberately outside `make check` and CI; prerequisites
and command are in [docs/browser-smoke.md](docs/browser-smoke.md). Live pilot/preflight evidence for the
current gates is recorded in [readiness-live-pilot-research.md](docs/readiness-live-pilot-research.md)
and [t0024-preflight-research.md](docs/t0024-preflight-research.md); the full test map is in
[docs/README.md](docs/README.md#current-readiness-evidence).

## Repository layout

```text
board/                  HTTP server, single-page UI, vendored Cytoscape.js 3.35.0, screenshots
bridge/                 Telegram <-> T3 bridge, example config, its own test suite
tickets/                SQLite store, CLI, policy, verification gate, GitHub merge adapter,
                        deploy gate, Next step engine, evidence/eval helpers
watcher.py              dev, test, review/host-verification, release, merge/deploy and Next step loop
evals/                  eval fixtures, rubric, holdout key example and runner
scripts/                alert.py and rotate_audit.py
deploy/                 systemd unit templates, install.sh, docker/ (.env example, smoke test)
docs/                   guides, runbooks, contracts, architecture and research notes (see docs/README.md)
spec/                   capability maps and feature contracts
tasks/                  implementation plans and checklists (working records)
config.example.json     safe starting configuration
Dockerfile / docker-compose.yml   optional container runtime
Makefile                test, check, compile, selftest, dry-run, snapshot
```

## Documentation

Start with the [full documentation index](docs/README.md) for every guide, contract and historical
research note. Core entry points:

| Document | What it covers |
|---|---|
| [docs/installation.md](docs/installation.md) | Fresh-machine install: T3 Code (required), configuration, token, board, systemd, optional Telegram/Second Brain/Docker/GitHub + deploy |
| [docs/agent-setup.md](docs/agent-setup.md) | Agent-executable setup contract, inputs, Phase 0–7 checkpoints, stop conditions and completion report |
| [docs/e2e-flow.md](docs/e2e-flow.md) | Canonical end-to-end flow, stage contract, gates, 31-state action matrix, diagrams and deferred boundaries |
| [docs/architecture.md](docs/architecture.md) | Components, related services, data model, state machine, sequence diagrams and failure/concurrency rules |
| [docs/usage.md](docs/usage.md) | Operator guide: workflows, board, model/priority guidance, risk/trust, auto-merge, deploy, Next step, FAQ |
| [docs/operations.md](docs/operations.md) | Runbook: services, pause, token rotation, backup/restore, audit rotation, incidents, merge/deploy ops and metrics |
| [docs/api.md](docs/api.md) | Board HTTP API, payloads, auth rules, examples and error codes |
| [docs/second-brain.md](docs/second-brain.md) | Optional `~/brain` vault + `brain` CLI setup, data seam, path validation, graph and limits |
| [docs/notifications.md](docs/notifications.md) | Telegram bridge, approvals, report delivery, unit-failure alerts and Docker caveat |
| [docs/docker.md](docs/docker.md) | Docker/Compose deployment, host networking/volumes, verification, backups/alerts and troubleshooting |
| [docs/security.md](docs/security.md) | Threat model, trust boundaries, controls and residual risks |
| [docs/report-structure.md](docs/report-structure.md) | Final report structure, tabs/sections, evidence manifest and access routes |
| [docs/browser-smoke.md](docs/browser-smoke.md) | Optional Playwright/Chromium smoke + screenshot capture |
| [docs/handoff-template.md](docs/handoff-template.md) | Handoff template for another human/agent |
| [docs/public-release.md](docs/public-release.md) | Owner-gated public release history rewrite, tags and retained T3 checkpoint refs |
| [docs/production-readiness-research.md](docs/production-readiness-research.md) | Production-readiness/licensing/security/backups/metrics research and executed history-rewrite record |
| [docs/production-readiness-implementation-plan.md](docs/production-readiness-implementation-plan.md) | Task-by-task production-readiness plan and deferred rulings |
| [docs/readiness-live-pilot-research.md](docs/readiness-live-pilot-research.md) | Live T-0023 pilot evidence (verify gate, PR, auto-merge, merge polling, deploy) and remaining gaps |
| [docs/t0024-preflight-research.md](docs/t0024-preflight-research.md) | Read-only preflight for T-0024 required-check E2E |
| [docs/documentation-e2e-audit-research.md](docs/documentation-e2e-audit-research.md) | This documentation/E2E audit and updated-doc inventory |
| [docs/adr-001-risk-trust-v1.md](docs/adr-001-risk-trust-v1.md) | V1 risk × trust, evidence, eval and PR/auto-merge decision record |
| [docs/adr-002-ticket-isolation-ui.md](docs/adr-002-ticket-isolation-ui.md) | V2 ticket isolation, blocked reports and test-gate/UI decisions |
| [spec/SPEC-verify-gate.md](spec/SPEC-verify-gate.md) | Host verification gate contract |
| [spec/SPEC-risk-trust-v1.md](spec/SPEC-risk-trust-v1.md) | Risk/trust/evidence/eval contract |
| [spec/SPEC-github-merge.md](spec/SPEC-github-merge.md) | Merge observation, polling and failed-check/conflict feedback |
| [spec/SPEC-prod-release.md](spec/SPEC-prod-release.md) | Opt-in deploy gate/verify/rollback contract |
| [spec/SPEC-agent-next-step.md](spec/SPEC-agent-next-step.md) | Next step reapply/integrate contract |
| [spec/SPEC-card-state-truth.md](spec/SPEC-card-state-truth.md) | Deterministic card/List state and actions |
| [spec/SPEC-state-gallery-e2e.md](spec/SPEC-state-gallery-e2e.md) | Canonical state gallery, diagrams and screenshot manifest |
| [spec/SPEC-ticket-flow-e2e.md](spec/SPEC-ticket-flow-e2e.md) | Workspace isolation and ticket-flow contract |
| [spec/SPEC-ui-queue.md](spec/SPEC-ui-queue.md) | Queue scale controls and archive contract |
| [AGENTS.md](AGENTS.md) | Invariants for coding agents in this repository |
| [RESEARCH.md](RESEARCH.md) | Why the design looks like this |
| [SECURITY.md](SECURITY.md) | Supported versions and private vulnerability reporting |
| [CHANGELOG.md](CHANGELOG.md) | Released and unreleased changes |
| [docs/README.md](docs/README.md) | Complete documentation index (current guides, decisions, specs, evidence, historical research) |

## Known limitations

1. **T3 Code is required and version-coupled.** Tested with T3 Code `0.1.9`; `statev2.sqlite` is read
   read-only and a T3 version changing that schema can require a code update (`make check` after upgrades).
2. **GitHub paths are opt-in and GitHub-specific.** PR creation/auto-merge/merge polling require an
   authenticated `gh` with `repo` scope; rulesets, required checks and workflow files are owned by the
   GitHub repository. Non-GitHub remotes work for branch push only. A repository without a remote
   cannot release; dirty workspaces block rather than resetting; base branches are never pushed.
3. **Merge polling records, it does not resolve.** Conflicts or failed required checks keep the ticket
   `done`, send bounded feedback to the dev thread, and wait for an owner fix/Next step/new ticket;
   closed PRs are recorded. Merge polling never infers a merge from a requested auto-merge.
4. **Deploy is project-owned and off by default.** No built-in cloud provider, secret manager, canary
   or production environment system ships; high-risk/protected paths never deploy; failed/interrupted
   deploys are not retried automatically and require an operator-fixed command/rollback. Bounded output
   is kept in local reports/manifests (the report route is open to the tailnet), not in the open ticket
   API fields.
5. **Wall-clock budget only.** No token/cost accounting, quota guard or cost report; retries are
   bounded by counts/backoff windows, not spend.
6. **Single watcher loop.** No durable multi-worker leases or crash-recovery daemon; `maxConcurrent`
   controls active ticket slots and `limits.maxInProgressMinutes` blocks overruns. Transient Next step
   integration worktrees exist, not full per-ticket worktrees.
7. **Metrics are process-local event aggregates.** `/healthz` and `/metrics` expose counts, heartbeat/
   backup age, event/attempt/wall/manual false-accept totals; merge/deploy observations live in ticket
   fields, events, reports and evidence. No external time-series history, SLOs or shipped alert rules;
   failures reach the operator through `OnFailure=` and the bridge.
8. **Optional browser smoke is not CI.** It needs external Playwright/Chromium and never runs in
   `make check` or the GitHub workflow; browser/chat write-flow E2E CI is not included. Screenshots are
   point-in-time examples, not guarantees.
9. **Editing/deletion limits.** A `done` ticket is final (`Done is final (no Edit)`); deleting keeps
   reports/snapshots but there is no undelete; attachments are copied absolute paths, not binary ticket
   fields; Telegram is the only notification/approval channel (WhatsApp was not implemented); report
   delivery is Markdown/HTML, not PDF.
10. **Model options and Docker trade-off.** T3 catalogue options (`thinking`/`variant`/`effort`) are
    shown but `t3 thread start` has no per-ticket flag, so the thread uses project defaults; Docker uses
    host networking because T3 identifies projects by real absolute path (see [docs/docker.md](docs/docker.md)),
    and compose does not run systemd `OnFailure` alerts.
11. **Eval gate scope.** Eval PASS is required only for configured risky paths (`AGENTS.md`,
    `.agents/**`, `skills/**`, `prompts/**`, `docs/features/**`, `evals/**` or custom
    `evals.requiredPaths`); it needs a holdout key outside the worker workspace and a different judge
    by default, and a perfect score is evidence for its cases, not certification.

## License

[MIT](LICENSE) © 2026 Kelana Chandra Helyandika.

Use, fork, modify and redistribute it, including commercially; keep the copyright notice and
permission notice with any substantial portion. The license covers the code in this repository. T3
Code is a separate product under its own license, and the vendored
`board/static/vendor/cytoscape.min.js` (Cytoscape.js, MIT) keeps its own notice.

Report a vulnerability privately, never in a public issue: [SECURITY.md](SECURITY.md).
