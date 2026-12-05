# Documentation audit research — t3-workflow

Read-only audit of the public docs against the code and a live installation, 2026-12-05.
Measured environment: `t3 v0.1.9`, `Python 3.12.3`, Docker 29.3.1 / Compose v5.1.1, board bound to
`100.124.184.116:8787` (tailnet), `~/brain` with 459 notes, `make check` exits `0`.
Nothing was written outside this file: no service restarted, no ticket moved, no backup or watcher run
started, no image built.

## 1. Claim by claim

### Deployment — systemd and installer

| Doc claim | Evidence | Verdict |
|---|---|---|
| `deploy/install.sh` substitutes repo, Python, host and port, writes files only and enables nothing | `deploy/install.sh:31-57`; ran `deploy/install.sh --print` and `--target $(mktemp -d)` — 6 units written, nothing enabled | accurate |
| The rendered units are valid and `OnFailure=` is under `[Unit]` | `deploy/*.service.in:1-5`; `systemd-analyze verify --user` on all five rendered units exits `0` | accurate |
| `OnFailure=t3-alert@%N.service` reaches a real unit | `systemctl --user show t3-watcher -p OnFailure` → `t3-alert@t3-watcher.service`; `systemctl --user list-units 't3-alert*'` shows it loaded | accurate |
| `t3-backup.timer` is daily 03:20, persistent, `--keep 7` | `deploy/t3-backup.timer:5-7`, `deploy/t3-backup.service.in:3-7`; `~/.local/state/t3-workflow/backups/` holds 7 `tickets-*` plus the other three families | accurate |
| "The units read the token and optional brain settings from `board.env`" | `docs/installation.md:226` vs `deploy/t3-board.service.in:8` — only the board has `EnvironmentFile`; bridge and watcher have none | overclaimed |
| Restore moves four pieces aside, restores them from one stamp, then verifies | `docs/operations.md:129-203`; ran the drill on the newest real snapshot into `mktemp -d` → `tickets/cli.py --db … list` printed `T-0003 …` and all four pieces copied | accurate |
| Upgrade = backup, `git pull --ff-only`, `make check`, restart board+watcher+bridge, health check | `docs/operations.md:356-369`; `make check` passes on this tree | accurate |
| "A downgrade is not supported; restore a backup instead" | `docs/operations.md:369` — honest, but there is no code or image rollback: `t3-workflow:local` is a mutable tag | stale |
| No report/backup evidence is hand-edited; deletion keeps the report | `AGENTS.md` invariant 6, `tickets/store.py` `deleted` event; reports dir intact | accurate |

### Deployment — Docker

| Doc claim | Evidence | Verdict |
|---|---|---|
| `cp deploy/docker/.env.example .env`, one image serves three services, host networking, identical paths | `deploy/docker/.env.example`, `docker-compose.yml:11-64`; `docker compose config` renders 3 services with `network_mode: host` | accurate |
| Seven mounts are exactly the ones listed (`docs/docker.md:36-46`) | `docker-compose.yml:22-29` — same seven, same modes | accurate |
| The `automation` profile runs the bridge with its documented config | `docker-compose.yml:22-29` has no `~/.config/t3-bridge` and no `~/.local/state/t3-bridge`; `bridge/t3_bridge.py:53,57` reads exactly those | stale |
| `deploy/docker/smoke.sh` verifies health, endpoints and token enforcement | ran it: 6/6 `ok` on `100.124.184.116:8787`; on `127.0.0.1:8787` all five reads `FAIL` because the systemd board binds the tailnet IP, and a failed curl prints `000000` (`deploy/docker/smoke.sh:16`) | accurate, brittle |
| Image is `python:3.12-slim` + `git`, `openssh-client`, `libatomic1` | `Dockerfile:3-8` | accurate |
| The board must never bind `0.0.0.0` (`README.md:131`, `docs/security.md:24`, `docs/installation.md:195`) | `Dockerfile:22` `CMD … --host 0.0.0.0`; compose overrides it, a bare `docker run` does not | overclaimed |
| Docker hosts keep state and recover the same way as systemd | `docs/docker.md:93-108` covers logs/rebuild only; there is no backup service, timer or `OnFailure` path in the image, and `README.md` presents `t3-backup.timer` as the backup | missing |

### Connection to T3 Code

| Doc claim | Evidence | Verdict |
|---|---|---|
| The board reads `statev2.sqlite` read-only (`mode=ro`, `query_only`) | `board/server.py:139,142,180,183` (`file:…?mode=ro`, `pragma query_only=ON`) | accurate |
| It reads projects, recent threads and the latest run/turn item | `board/server.py:148-154,193-198,512,531`; live `GET /api/projects` and `/api/threads` returned real rows | accurate |
| The catalogue is T3's own provider cache, not a copy | `board/server.py:102`; `docs/api.md:183`, `docs/usage.md:157`; `GET /api/catalog` returned the cached providers (all `enabled:false` right now, which is exactly the documented empty-catalogue case) | accurate |
| Ticket `provider`+`model` are validated against that cache | `docs/architecture.md:256`, `tickets/store.py` profile checks | accurate |
| The CLI surface is `thread start/send/show/list` and `project add/remove` | `watcher.py:411,426,443`, `bridge/t3_bridge.py:286-296`, `board/server.py:1311`; measured `t3 thread list --project "$PWD" --json` → rc `0`, real JSON | accurate |
| "Tested with T3 Code `0.1.9` and Python `3.12`" | `docs/installation.md:24`; `t3 --version` → `t3 v0.1.9`, `python3 --version` → `3.12.3` | accurate |

### Notifications — Telegram, approvals, alerts, Docker

| Doc claim | Evidence | Verdict |
|---|---|---|
| Every command in the Telegram table exists, plus `/start` | `bridge/t3_bridge.py:500-543` (all eleven plus `start`); live `t3-alert@brain-sync.service` shows the template is shared | accurate |
| A second decision on one approval is rejected, not applied | `bridge/t3_bridge.py` + test output `approval 1 is already approved — second answer ignored` during `make check` | accurate |
| The finished report is sent as a markdown document | `bridge/t3_bridge.py:184-212,693-694` | accurate |
| `scripts/alert.py` reads credentials from `~/.config/t3-wa-notify/config.json` | `README.md:237`, `scripts/alert.py:17,25-30`; the path is named but no step creates the file and its schema (`{"telegram":{"botToken","chatId"}}`) is never shown | missing |
| "Leave `bridge.allowWrites` off until you have tested read commands" | `docs/installation.md:270` vs `bridge/t3_bridge.py:71` (default `true`) and `bridge/config.example.json:12` (`true`) | stale |
| Write routes need `X-Board-Token`; only `POST /healthz` and `POST /api/catalog` are tokenless | live: both POSTs `200`, `POST /api/watcher/run` `401`, `GET /api/fs` `401`, `GET /api/brain/notes` `401`; `board/server.py:784-802,1272-1284` | accurate |
| Every response carries the security headers and a nonce CSP | live `curl -D -`: `nosniff`, `DENY`, `no-referrer`, `Permissions-Policy`, `style-src … 'sha256-pgvDUBa4IjFA2yuSJ2cqcyxmNYJMborsd0ORcRv9vw8='` matching `board/server.py:61` | accurate |

### Second Brain

| Doc claim | Evidence | Verdict |
|---|---|---|
| Read-only proxy over `brain list/graph/get`, `shell=False`, argv, 10 s timeout, `--json` appended | `board/server.py:248-285` | accurate |
| List and graph cached 10 s, `?refresh=1` bypasses, refresh coalesced to 1/s | `board/server.py:117-120,287-306`; `docs/second-brain.md:146` | accurate |
| Path validation rejects empty, absolute, `..`/`.`, dash-prefixed, non-`.md`, symlink and escaping paths | `board/server.py:308-336` | accurate |
| Setup: clone `t3-brain` to `~/brain`, `make check`, `make sync`, `bin/brain` executable | `docs/installation.md:275-301`; `~/brain/Makefile:3,6` has `sync` and `check`; `~/brain/bin/brain` is executable | accurate |
| Enabling is `BRAIN_VAULT`/`BRAIN_BIN` in `board.env` + board restart; defaults `~/brain`, `~/brain/bin/brain` | `docs/second-brain.md:76-91`; `board/server.py:109-116` | accurate |
| Verification: board count equals `brain list --json`, `git -C ~/brain status` clean | measured: 459 vs 459, `git status --porcelain` empty | accurate |
| Docker does not mount a vault; add a read-only override at the same absolute path | `docs/docker.md:123-158`; compose confirms no brain mount | accurate |
| Anything that moves the bridge config can be expressed by an env var | `bridge/t3_bridge.py:53` honours `T3_BRIDGE_CONFIG`, but no doc names it — the only alternative to a missing Docker mount | missing |

### E2E and version claims

| Doc claim | Evidence | Verdict |
|---|---|---|
| `make check` is the gate and exits `0` | ran it: both suites, `OK` | accurate |
| `/healthz` reports counts, heartbeat, pending approvals, backup age; `/metrics` is Prometheus text | live `/healthz` `{status, tickets, summary, heartbeat_age_seconds:28, pending_approvals, last_backup_age_seconds:27938}`; `/metrics` `Content-Type: text/plain; version=0.0.4; charset=utf-8` | accurate |
| Optional browser smoke is outside CI and needs Node/Playwright | `tests/browser/smoke.js` present, `.github/workflows/check.yml` runs only `make check` | accurate (not executed here) |
| Documentation guards keep links, headings and runbooks honest | `tests/test_docs.py:13-328` passes; it asserts links, headings, install needles, rotate runbook, CI pins, API wording | accurate but narrow (see G2/G4) |

## Resolution status

The findings in this note were fixed after the audit; the original claims are kept as the measured
"before" record. See the commits that add `docs/notifications.md`, the Docker bridge mounts, the
Dockerfile loopback default, the notifier setup, the Docker backup/rollback section and the
environment-override table. The current docs and `tests/test_docs.py`/`tests/test_deploy.py` are the
source of truth.

## 2. Gaps

**G1 — Critical. The Docker bridge cannot see its own config or state.**
`docker-compose.yml:22-29` mounts `~/.config/t3-workflow` and `~/.config/t3-wa-notify`, never
`~/.config/t3-bridge` or `~/.local/state/t3-bridge`, while `bridge/t3_bridge.py:53-57` reads
`~/.config/t3-bridge/config.json` and appends to `~/.local/state/t3-bridge/audit.jsonl`. The container
therefore silently falls back to the notifier token (with a one-chat allowlist), ignores
`bridge.allowWrites`/`t3.*`, and keeps audit + `state.json` inside the container, so `docker compose down`
destroys the audit evidence `README.md` and `docs/operations.md` promise. `docs/docker.md:36-46` also
omits both paths from the mount table.
*Smallest fix:* two bind mounts (`~/.config/t3-bridge` ro, `~/.local/state/t3-bridge` rw) in
`docker-compose.yml`, two rows in `docs/docker.md:36-46`, one sentence in `docs/docker.md:93-108` that the
bridge audit lives on the host mount.

**G2 — Important. The shipped image binds `0.0.0.0` by default.**
`Dockerfile:22` (`CMD … --host 0.0.0.0 --port 8787`) contradicts the "never `0.0.0.0`" rule repeated in
`README.md:131`, `docs/installation.md:195`, `docs/security.md:24` and `docs/agent-setup.md:22`; compose
hides it, `docker run t3-workflow:local` does not. No doc test covers it.
*Smallest fix:* `CMD … --host 127.0.0.1`, and one sentence in `docs/docker.md` "Troubleshooting" for
people who need the tailnet address.

**G3 — Important. `alert.py` has no install step and no documented schema.**
`README.md:237` and `docs/docker.md:44` name `~/.config/t3-wa-notify/config.json`, but no page creates it;
`scripts/alert.py:22-30` exits `1` when it is missing, which is exactly how the live
`t3-alert@brain-sync.service` sits in `failed`. Installation §8 teaches only the bridge config, so a
user who follows it gets a working bridge and silent `OnFailure` alerts.
*Smallest fix:* four lines in `docs/installation.md` §8 creating the notifier file with
`{"telegram":{"botToken","chatId"}}`, plus a troubleshooting row "no alert arrived → check
`~/.config/t3-wa-notify/config.json`".

**G4 — Important. Docker has no backup, no crash alert and no rollback story.**
`README.md` and `docs/operations.md:88` present `t3-backup.timer` as *the* backup; inside compose nothing
schedules `tickets/cli.py backup`, `restart: unless-stopped` replaces `OnFailure=`, and
`docs/docker.md:93-108` covers only logs/rebuild. `docs/operations.md:369` refuses downgrades and the
image tag is mutable, so a bad rebuild has no documented way back.
*Smallest fix:* a "Backup, alerts and rollback with compose" subsection in `docs/docker.md`: host cron or
`docker compose run --rm board python3 tickets/cli.py backup`, the missing `OnFailure` equivalent, and
"tag the image before `build` (`docker tag t3-workflow:local t3-workflow:prev`) to roll back".

**G5 — Important. `docs/installation.md:226` says "the units" read `board.env`.**
Only `deploy/t3-board.service.in:8` does; the bridge's config path cannot be moved from a unit at all,
which is why G1 has no env-var workaround.
*Smallest fix:* "The board unit reads … from `board.env`" and add `EnvironmentFile=-%h/.config/t3-workflow/board.env`
to `deploy/t3-bridge.service.in` (or document `T3_BRIDGE_CONFIG` in `docs/operations.md`).

**G6 — Minor. `bridge.allowWrites` advice contradicts the shipped default.**
`docs/installation.md:270` says leave it off; `bridge/t3_bridge.py:71` and `bridge/config.example.json:12`
set `true`, so "leave it" is a no-op.
*Smallest fix:* "the example sets `allowWrites: true`; set it to `false` while you test read commands".

**G7 — Minor. `deploy/docker/smoke.sh:16` prints `000000` on failure and assumes `127.0.0.1`.**
Measured: five `FAIL … 000000` lines when the board binds the tailnet IP, while `docs/docker.md:74-80`
hard-codes `127.0.0.1:8787` and `.env.example` recommends the tailnet address.
*Smallest fix:* `code=$(curl … || true)` then print `${code:-000}`, and `docs/docker.md:79` use
`T3_BOARD_HOST=… deploy/docker/smoke.sh`.

**G8 — Minor. `T3_BRIDGE_CONFIG`, `T3_DB`, `T3_DB_PATH`, `T3_TICKETS_DB` are read by the code and named in
no doc** (`bridge/t3_bridge.py:53`; env scan of `store.py`/`cli.py`). `T3_REPORTS_DIR`,
`T3_ATTACHMENTS_DIR`, `T3_AUDIT_PATH`, `T3_BACKUPS_DIR` and `T3_WORKFLOW_CONFIG` are documented.
*Smallest fix:* one "Environment overrides" table in `docs/operations.md`, or delete the aliases.

**G9 — Minor. `tests/test_docs.py` cannot catch G1/G2/G3.** It checks prose needles and links, not compose
mounts, the Dockerfile default host, or the notifier config. The three defects above are exactly what it
would need to assert.
*Smallest fix:* add an assertion that `docker-compose.yml` mounts every path its table names, and one that
the Dockerfile `CMD` does not contain `0.0.0.0`.

## 3. Is it documented end-to-end?

**Yes for the systemd path, with two seams missing; no for Docker.**

Reproduced on this machine from the docs alone: unit rendering and validation, `OnFailure` wiring, the
token boundary (401s and the two tokenless aliases), `/healthz` + `/metrics` shape, the T3 read-only
connection, the catalogue source, the whole Second Brain setup and its 459 == 459 verification, the
four-family backup layout, the offline restore drill, and `make check`. Coverage of the *failure* paths
(restore, rotate, quota/test/review retries) is unusually good for a repo this size and matches the code.

The weak seams are the ones a reader cannot notice from the prose: the Telegram **notifier** file (G3) and
the Docker **bridge** mounts/state (G1), plus Docker backup and rollback (G4) and the image's own `0.0.0.0`
default (G2). All four are configuration facts the docs assert in the abstract but never wire to an
artifact the reader can copy.

Not testable on this machine, so not claimed here: a fresh-machine T3 install through
`https://t3.codes/install.sh` and provider sign-in; the Tailscale/SSH-tunnel path from a second device;
a real Telegram round trip (send, approval, report document); `docker compose build`/`up` (no build was
run); the Playwright browser smoke; and an actual `release.enabled=true` push to a remote.

## 4. Sources

Repo paths (all read in place): `README.md`, `AGENTS.md`, `config.example.json`, `docker-compose.yml`,
`Dockerfile`, `.dockerignore`, `.env`, `deploy/install.sh`, `deploy/*.service.in`, `deploy/t3-backup.timer`,
`deploy/docker/.env.example`, `deploy/docker/smoke.sh`, `bridge/t3_bridge.py`,
`bridge/config.example.json`, `scripts/alert.py`, `board/server.py`, `tickets/store.py`, `tickets/cli.py`,
`watcher.py`, `tests/test_docs.py`, `tests/browser/smoke.js`, `.github/workflows/check.yml`,
`docs/installation.md`, `docs/agent-setup.md`, `docs/architecture.md`, `docs/operations.md`,
`docs/docker.md`, `docs/second-brain.md`, `docs/security.md`, `docs/usage.md`, `docs/api.md`.

Measured, not read: `t3 --version` (`t3 v0.1.9`), `python3 --version` (`3.12.3`), `make check`,
`deploy/install.sh --print`, `systemd-analyze verify --user`, `systemctl --user show t3-watcher -p
OnFailure`, `docker compose config`, `deploy/docker/smoke.sh`, live `curl` against
`http://100.124.184.116:8787` (`/`, `/healthz`, `/metrics`, `/api/tickets`, `/api/projects`,
`/api/threads`, `/api/catalog`, `/api/fs`, `/api/brain/notes`, POST aliases),
`brain list --json` (459), `git -C ~/brain status --porcelain`, and the restore drill into `mktemp -d`.

External primary sources used: `https://github.com/pingdotgg/t3code#install` and
`https://t3.codes/install.sh` (the install command `docs/installation.md:28-40` quotes; not re-run here),
`https://github.com/momokii/t3-brain` (the reference vault the Second Brain docs point at; validated
locally as `~/brain`). No other external source was used.
