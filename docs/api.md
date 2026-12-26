# Board HTTP API

The board is a single Python file (`board/server.py`) serving one page and a small JSON API. It binds the Tailscale interface by default; `GET` is open to anyone on the tailnet, and every mutating `POST` requires the token; the two read-only `POST` aliases, `POST /healthz` and `POST /api/catalog`, are the exceptions and write nothing.

```
POST /api/tickets                      create a ticket
POST /api/tickets/<id>/move            move a ticket
POST /api/tickets/<id>/edit            edit a ticket's fields
POST /api/tickets/<id>/delete          delete a ticket (report kept)
POST /api/tickets/<id>/archive         archive/unarchive done or backlog (token)
POST /api/approvals/<id>/decide        approve or reject
POST /api/projects                     register a T3 project
POST /api/projects/<id>/remove         remove a project and all of its threads (confirm = title)
POST /api/threads/<thread>/adopt       adopt a T3 thread as a ticket
POST /healthz                          legacy alias for GET /healthz: same JSON, no token
POST /api/catalog                      legacy alias for GET /api/catalog: same JSON, no token

GET  /                                 the board page
GET  /guide                            how it works: lifecycle, test command, models, limits
GET  /static/<file>                    logo, favicon, touch icon
GET  /healthz                          status, counts, heartbeat and backup ages
GET  /metrics                          the same aggregates as Prometheus text
GET  /api/tickets                      tickets, approvals, profiles, counts
GET  /api/tickets/<id>/events          the ticket's event history
GET  /api/report/<id>                  the ticket's markdown report
GET  /api/catalog                      harnesses, models, presets, defaults
GET  /api/projects                     T3 projects
GET  /api/threads                      recent T3 threads (up to 200)
GET  /api/fs?path=<dir>                folder picker: names under a directory (token)
GET  /api/tickets/<id>/live            thread status and last messages (token)
GET  /api/brain/notes                  every note row from the brain CLI (token)
GET  /api/brain/graph                  note graph: nodes, edges, unresolved links (token)
GET  /api/brain/note?path=<note.md>    one note's frontmatter and body (token)
POST /api/watcher/run                  run one watcher step now (token)
POST /api/attachments                  upload a file for a ticket (token, 20 MB)
GET  /api/attachments?path=<abs path>  open a stored attachment (token, state folder only)
```

Every response carries `X-Content-Type-Options`, `X-Frame-Options: DENY`, a same-origin
`Content-Security-Policy` and a restrictive permissions policy. Authentication: `X-Board-Token: <token>` on every mutating `POST`, on `GET /api/fs` — that route lists filenames
from this machine — on both attachment routes, and on every `/api/brain/*` route, because note bodies
and uploaded files are private. The token comes from `--token`, or
`T3_BOARD_TOKEN` in the environment (the systemd unit reads it from
`~/.config/t3-workflow/board.env`). A missing or wrong token returns `401 {"error": "invalid token"}`.
Two `POST` routes are tokenless: `POST /healthz` and `POST /api/catalog` are read-only legacy aliases
that answer with the same JSON as their `GET` counterpart and write nothing (see
[GET /healthz and POST /healthz](#get-healthz-post-healthz-and-get-metrics) and the `GET /api/catalog`
section below). Send **no body** to either: the server never reads one on these two routes, so an
unexpected body would be left in the connection and could desynchronise the next request on it.
The brain routes refuse every request when no token is configured, even if the rest of the board runs
in its tokenless development mode. Attachment routes follow the normal board rule: the token is required
when one is configured; a deliberately tokenless development board is open like its other routes.

JSON bodies are bounded **before** they are read. Every `POST` that takes a JSON object requires a
`Content-Length` and caps it at 1 000 000 bytes (`Handler.max_json_bytes`): a length that is missing,
negative or not an integer is `400`, and an over-cap length is `413` — both answered without reading the
body, so an advertised megabyte never gets allocated (`tests/test_board.py`). A request without a
`Content-Length` header is refused, but one that sends `Content-Length: 0` is accepted: the empty body
parses as `{}`, which each route then validates like any other payload (`POST /api/tickets/<id>/delete`
without a body answers `400` for its missing `confirm`, not for its length). The attachment upload is the
exception — it takes raw bytes with its own 20 MB cap. A body that is not UTF-8 JSON is `400`.

Start it:

```bash
python3 board/server.py --host 100.64.0.1 --port 8787 --token "$(sed -n 's/^T3_BOARD_TOKEN=//p' ~/.config/t3-workflow/board.env)"
```

---

## GET /guide

A standalone page served from `board/static/guide.html`: the lifecycle and who moves a ticket, what the
test command is for and how its exit code decides, the harness/model resolution order, priorities,
approvals, adoption, limits and failure behaviour, Telegram commands, where the data lives, and the
gaps that are not built yet. It is linked from the board header. `200 text/html`, `404` if the file is
missing.

---

## GET /healthz, POST /healthz and GET /metrics

Both `GET` routes are open on the tailnet boundary and expose only aggregate numbers: no paths, ticket
titles, attachment names or tokens. `POST /healthz` is a **tokenless legacy alias** kept for an older
probe that posts: it does not read a body, needs no `X-Board-Token`, and answers `200` with exactly the
payload `GET /healthz` returns — both call the same builder, so the two cannot drift
(`tests/test_board.py::test_healthz_post_returns_the_same_payload_as_get`). Send it no body: that is the
documented usage, and the server does not drain one, so an unexpected body would sit in the connection.
`POST /api/catalog` is the other tokenless `POST`, under the same read-only and empty-body rule; neither
mutates anything. `/healthz` adds three fields to the container healthcheck:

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

`heartbeat_age_seconds` is `null` when the watcher has not written `watcher.json`, and
`last_backup_age_seconds` is `null` when no `tickets-<stamp>.sqlite` snapshot exists. Both are measured
in UTC: the heartbeat from its `at` field, the snapshot from its UTC filename stamp. `/metrics` returns
Prometheus text with `Content-Type: text/plain; version=0.0.4; charset=utf-8`:

```text
t3_board_tickets{status="backlog"} 2
t3_board_tickets{status="ready"} 1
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

Every status in the lifecycle is present, including zero counts. The heartbeat and backup lines are
omitted when their source is missing, so an alert should pair the comparison with `absent(...)` (see
[operations.md](operations.md#health-and-metrics)). `Cache-Control: no-store` and the security headers
are on both responses.

`GET /api/catalog` is served from a snapshot cached on the cache directory's mtime and file sizes, so a
provider probe that rewrites `~/.t3/caches/*.json` invalidates it; `loadedAt` therefore reports when the
snapshot was read, not when the request arrived.

---

## GET /api/tickets

Everything the board needs in one call. Archived tickets are excluded by default; add
`?archived=1` to include them (their `archived_at` is non-empty). The board sends the query only while
**Show archived** is on.

```bash
curl -s http://127.0.0.1:8787/api/tickets | python3 -m json.tool
curl -s 'http://127.0.0.1:8787/api/tickets?archived=1' | python3 -m json.tool
```

```json
{
  "tickets": [
    {
      "id": "T-0001",
      "title": "Pilot: prove the ticket loop",
      "status": "done",
      "priority": 2,
      "project": "t3-workflow",
      "model_profile": "fast",
      "test_cmd": "make check",
      "thread_id": "mcp:72b322c1-…",
      "branch": "ticket/t-0001-pilot-prove-the-ticket-loop",
      "pr_url": "",
      "report_path": "/home/…/reports/T-0001.md",
      "claimed_at": "2026-11-25T15:20:16+00:00",
      "claimed_by": "watcher",
      "created_at": "2026-11-25T15:14:43+00:00",
      "updated_at": "2026-11-25T15:48:19+00:00",
      "note": "release: ticket/… pushed to origin"
    }
  ],
  "approvals": [],
  "approvalCount": 0,
  "summary": { "done": 1 },
  "statuses": ["backlog", "ready", "in-progress", "testing", "review", "done", "blocked"],
  "transitions": { "backlog": ["blocked", "ready"], "done": [] },
  "profiles": ["build", "cheap", "deep", "fast"],
  "defaultProfile": "fast"
}
```

Each ticket also carries `thread_state` and `review_state` (from T3's latest run and turn item:
`status`, `last_type`, `last_state`, `last_at`) so a card can say "thread running · command execution ·
3s ago" without another request. `null` means the thread has no run yet or T3's database could not be
read; the card then says the thread is starting rather than guessing a failure.

Each ticket also carries `attachments_openable`, a path→boolean map used by the board's Open control.
For `done` tickets it also carries `next_step` (latest/active compact side-table summary),
`next_step_available` (true when a real candidate or active run exists), `next_step_kind`
(`integrate|reapply`) and `next_step_reason`: for every `done` ticket without a candidate/active run
(except a completed next-step summary, which already explains itself) this exposes the sanitized
computed unavailable reason — missing branch/commit, missing project/remote, clean branch while PR
or `nextStep.directBasePush` is off, already integrated, or stacked history. No candidate is
invented when the ticket is not `done`. Every ticket also exposes `approval_state`
(`none|pending|approved|rejected`) so the board can explain `requires_approval` before the watcher
creates an approval request.

`proof`, `changed_files` and `change_stat` are deliberately absent from this response — they can
contain build logs, a detailed change set or environment detail. The review is trimmed the same way: a ticket exposes `verify_verdict`, `verify_attempt`, `verify_provider`,
`verify_model`, `verify_started_at` and `verify_finished_at` so a card can show the outcome, while
`verify_findings` (reviewer prose), `verify_baseline` (a tree fingerprint) and `verify_run_id` (an internal
anchor) stay private. Verification provenance is exposed separately from the reviewer:
`verify_result` (`PASS|FAIL|BLOCKED`), `verify_result_detail`, `verify_result_source`
(`host|manual`), `verify_result_at`, `verify_result_command`, `verify_result_exit_code` and
`verify_result_duration_ms`; `verify_result_baseline` (internal tree anchor) and
`verify_result_output` (bulky command tail) stay private and are available in the report/manifest.
The response also carries `verification: {"enabled": bool, "maxAttempts": int}` so the
board can render `2/2` without guessing. Use `GET /api/report/<id>` or the CLI to read the findings.

Merge and deploy observation fields are additive and read-only:

- Merge: `merge_state` (`""|pending|merged|closed|conflict|checks_failed|blocked`), `merge_detail`,
  `merge_checks` (normalized `name: conclusion/status` summary), `merged_at`, `merge_commit`,
  `merge_checked_at`, `merge_poll_attempts`. Internal `merge_poll_started_at` and
  `merge_poll_errors` are hidden.
- Deploy: `deploy_state` (`""|running|deployed|failed|rolled_back|blocked`), `deploy_detail`,
  `deploy_commit`, `deploy_started_at`, `deploy_finished_at`, `deploy_exit_code`,
  `deploy_attempts`. `deploy_command` and `deploy_output` are operator/sensitive and stay hidden;
  both are available in the report and evidence manifest.
- Archive: `archived_at` (`""` when not archived).

## GET /api/catalog

Everything the model pickers need, read from `~/.t3/caches/<instanceId>.json`.

`POST /api/catalog` is a **tokenless legacy alias** for this route: it reads no body, answers `200` with
the same snapshot, and writes nothing. It exists so a caller that already posts can keep doing so; send
it no body, because the server never drains one.

```bash
curl -s http://127.0.0.1:8787/api/catalog | python3 -m json.tool | head -30
```

```json
{
  "providers": [
    {
      "instanceId": "pi", "displayName": "Pi", "driver": "pi",
      "enabled": true, "installed": true, "status": "ready",
      "checkedAt": "2026-11-26T16:34:25.065Z",
      "models": [
        { "slug": "opencode-go/deepseek-v4.1-flash", "name": "DeepSeek V4.1 Flash 1017",
          "subProvider": "opencode-go", "isDefault": false,
          "options": [ { "id": "thinking", "label": "Thinking",
                         "values": [ { "id": "low", "label": "Low" }, { "id": "high", "label": "High" } ] } ] }
      ]
    }
  ],
  "presets": [ { "name": "fast", "provider": "pi", "model": "opencode-go/deepseek-v4.1-flash" } ],
  "defaultProfile": "fast",
  "source": "/home/you/.t3/caches",
  "loadedAt": "2026-11-26T…"
}
```

Providers that T3 reports as `enabled: false` are still listed (with their models) so the API can
explain why a pick fails; the board only offers the enabled ones.

## POST /api/tickets

```bash
curl -s -X POST http://127.0.0.1:8787/api/tickets \
  -H "X-Board-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"title":"Add a filter","project":"t3-workflow","profile":"fast",
       "test_cmd":"make check","priority":2,"requires_approval":false}'
```

| Field | Required | Default |
|---|---|---|
| `title` | yes | — |
| `project` | yes | — |
| `profile` | no | `defaults.profile`; a preset name |
| `provider` | no | harness instance id; must be enabled when sent |
| `model` | no | model slug from that harness; must exist in the catalogue |
| `test_cmd` | no | empty means **automatic discovery**: the dev thread returns one `TEST COMMAND:` line, which the host runs |
| `attachments` | no | ordered list of absolute file paths; the legacy `attachment_path` is accepted as one path |
| `priority` | no | `3` |
| `status` | no | `backlog` |
| `requires_approval` | no | `false` |
| `risk_tier` | no | `low` / `medium` / `high`; config `risk.defaultTier`, itself `high` |
| `trust_level` | no | `T0..T4`; config project/default trust, itself `T0` |

Returns `{"ticket": {…}}`. Rejections with `409`:

- unknown preset — `model profile '<name>' is not in config`;
- unknown or disabled harness — `unknown provider '<id>'` / `is not enabled in T3`;
- model missing from that harness — `model '<slug>' is not offered by provider '<id>'`;
- a provider without a model — `provider and model must be set together`.

An explicit `provider`/`model` pair takes precedence over `profile`; a ticket with neither falls back
to `defaults.profile`. A project may carry defaults (`projects.<title>` in config); `profile` and an
explicit provider/model left out of the request are filled from them. **`test_cmd` is not auto-filled
from project defaults**: an omitted `test_cmd` remains automatic discovery for API callers. The
board uses `projectDefaults` and `/api/projects` detection to prefill its visible Test gate and sends
the chosen repo-owned command explicitly. A command flagged `needs_setup` is shown but not auto-filled.

## POST /api/tickets/<id>/edit

```bash
curl -s -X POST http://127.0.0.1:8787/api/tickets/T-0001/edit \
  -H "X-Board-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"title":"Better title","test_cmd":"make check","priority":2,"force":true}'
```

Editable fields: `title`, `body`, `test_cmd`, `priority`, `requires_approval`, `attachment_path`, `attachments`,
`model_profile`, `provider`, `model`, `project`, `risk_tier`, `trust_level`. A `done` ticket is refused (`409`); a ticket a stage is
working on (`in-progress`, `testing`, `review`) needs `"force": true`, which is the human override and is
recorded as an `edited` event. An explicit provider/model pair is validated against the catalogue like
creation.

## POST /api/tickets/<id>/delete

```bash
curl -s -X POST http://127.0.0.1:8787/api/tickets/T-0001/delete \
  -H "X-Board-Token: $TOKEN" -H 'Content-Type: application/json' -d '{"confirm": true}'
```

Returns `200 {"deleted": {"id": "T-0001", …}}`. Without `"confirm": true` it returns `400`; the report is
written before deletion, a `deleted` event stores a snapshot of the row, and `GET /api/report/<id>` keeps
serving the file afterwards.

## POST /api/tickets/<id>/move

```bash
curl -s -X POST http://127.0.0.1:8787/api/tickets/T-0001/move \
  -H "X-Board-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"status":"ready","note":"reviewed"}'
```

| Field | Meaning |
|---|---|
| `status` | target state |
| `note` | replaces the ticket's note |
| `force` | `true` skips the state machine and records a `forced` event |

Responses: `200 {"ticket": {…}}`, `409 {"error": "transition … is not allowed (allowed: …)"}`, `401` without the token.

## POST /api/tickets/<id>/archive

Token required. Archives or restores a `done` or `backlog` ticket without changing its status or
deleting its report/evidence; the archive action is appended to event history.

```bash
curl -s -X POST http://127.0.0.1:8787/api/tickets/T-0001/archive \
  -H "X-Board-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"archived":true}'
```

`archived` defaults to `true`; send `false` to unarchive. Responses: `200 {"ticket": {…}}` (`ticket
.archived_at` is set or empty), `401` without the token, `409` when the ticket is not `done` or
`backlog`. Events `archived`/`unarchived` are recorded. The open ticket list excludes archived rows
unless `GET /api/tickets?archived=1` is requested.

## POST /api/approvals/<id>/decide

```bash
curl -s -X POST http://127.0.0.1:8787/api/approvals/1/decide \
  -H "X-Board-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"approved":true,"note":"go"}'
```

The first decision wins; a second one returns `409 {"error": "approval 1 is already approved — second answer ignored"}`.

## GET /api/report/<id>

The **final report** written when the ticket reached `done`, not just the Independent review. Query
`?format=json` for the sections, `?format=html` for the standalone page, or no format for the markdown.
The Independent review section is one part of that report. See [report-structure.md](report-structure.md).

Returns `text/markdown`: status, project, profile, thread, branch/compare, test command, description,
per-run Result, Deliverables, proof, approval state and the full event table. `404` for an unknown ticket.

`?format=json` returns the named sections the board's tabs render: `{"sections": [{"id", "title",
"lead", "html"}]}` (Summary, Test command, What was asked, Result, Deliverables, Evidence,
Independent review, History). Result is the final assistant message of each dev run in run order;
Deliverables is the branch/link/commit/changed-file projection of the release.
`?format=html` returns the same report as a standalone HTML **document**: its own `<head>` with the
board's `/static/favicon.svg`, plus one `<style>` the board tags with the response nonce. Every
ticket field is escaped. A browser can open the URL directly; the board's report dialog parses out
the document's `<main>` for its single-panel fallback. The release writes the same document as a
`T-xxxx.html` page next to the markdown, and that page is what Telegram receives.

```bash
curl -s http://127.0.0.1:8787/api/report/T-0001 | head -20
```

## POST /api/projects

Registration goes through T3 itself.

```bash
curl -s -X POST http://127.0.0.1:8787/api/projects \
  -H "X-Board-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"title":"my-project","path":"/home/you/projects/my-project"}'
```

Validation: `title` non-empty, `path` absolute and an existing directory (`400` otherwise), and the folder
must not already be a project (`409` with `that folder is already the project '<title>' in T3`). It then runs
`t3 project add <path> --title <title>`; a non-zero exit returns `409` with the first line of its output.

## POST /api/projects/<id>/remove

Irreversible, and the only way to delete threads from here: T3's CLI has no per-thread delete, and
`t3 project remove --force` deletes the project together with every thread in it.

```bash
curl -s -X POST http://127.0.0.1:8787/api/projects/a5655872-…/remove \
  -H "X-Board-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"confirm": "e2e-loop-1795834852"}'
```

`confirm` must equal the project's title exactly, so a stray click cannot delete anything. Responses:
`200 {"removed": {"project_id", "title"}, "projects": […]}`; `400` when `confirm` is missing or differs;
`401` without the token; `404` for an unknown id; `409` when the CLI refuses. Tickets that pointed at the
project are kept, their reports stay on disk, and their cards show **project missing**.

## GET /api/projects

```json
{ "projects": [ { "project_id": "cf3876ca-…", "title": "demo", "workspace_root": "/home/you" } ] }
```

Read from T3's `statev2.sqlite`, `deleted_at is null`, ordered by title. Each entry also carries the
`test_command` the project declares (`Makefile` target, a `go.mod` build/vet/test chain, a
`package.json` script, `Cargo.toml`, pytest configuration resolved through the project's `.venv`, or a
`tests/` directory), its `test_command_source`, and `test_command_needs_setup` when the declaration needs
a database, Docker, a browser or a watch process. A configured `projects.<title>.test_cmd` wins and
reports `project default`. The board uses this to prefill the visible Test gate when a project is
selected; a command flagged `needs_setup` is shown as a warning but not auto-filled. `POST
/api/tickets` does **not** infer a command when `test_cmd` is omitted: an omitted/empty value still
means automatic discovery for API callers. The board sends the chosen repo-owned command explicitly.

## GET /api/tickets/<id>/live

The live modal's source: every thread the ticket owns — `implementation` and `review` — with each one's
status, model, last twelve messages and last twenty turn items, read from T3's database through its
indexes. Token required. `400` when the ticket has no thread, `404` for an unknown ticket; a thread that
cannot be read carries its own `error` instead of hiding the other.

```json
{ "threads": [
    { "role": "implementation", "thread_id": "mcp:…",
      "thread": { "title": "T-0003 · Brain Research", "status": "running",
                  "model": "opencode-go/deepseek-v4.1-flash", "runCount": 1 },
      "messages": [ { "role": "assistant", "at": "2026-11-28T09:09:50Z", "text": "…" } ],
      "activity": [ { "type": "command_execution", "status": "completed",
                      "at": "2026-11-28T09:09:51Z", "title": "pytest -q", "tool": "shell" } ] } ] }
```

## POST /api/tickets/<id>/answer

Answers a thread that stopped with `waiting` (the agent asked a question). Body:
`{"thread": "implementation" | "review", "text": "…"}`. The text is sent with `t3 thread send`, an
`answered` event is recorded, and a `blocked` ticket is moved to `ready` and claimed immediately — so the
watcher does **not** send the ticket prompt a second time. `409` when the ticket is not `blocked`,
`in-progress` or `review`, or when the CLI refuses; `400` for empty text or no thread. Token required.

`messages` only changes when an assistant turn closes; `activity` (turn items) is what grows during a
running step, which is why the modal shows both.

## POST /api/watcher/run

Runs `watcher.py --once` with the board's database and config, then answers with the last 4 000
characters of its output and the fresh heartbeat (`200`; `409` when the step reported an error). It is the
header's **Check now**: the claim is atomic, so this cannot start a ticket twice. Token required.

One run at a time: the board holds a process lock for the whole subprocess call, so a second request
while a run is active is refused immediately with
`409 {"error": "a watcher run is already active; try again when it finishes"}` instead of stacking
watchers. The lock is released even when the run fails or times out, and it is checked after the rate
limit, so a hammered button gets `429` rather than a queue of runs.

## POST /api/attachments

The drop zone's target. Send the file bytes as the body, the name URL-encoded in `X-Filename`, and the
board token. The file is copied to `~/.local/state/t3-workflow/attachments/<id>-<name>` (override with
`T3_ATTACHMENTS_DIR`); the response is `{"path", "name", "size"}` and the path is what the ticket passes
to the agent. Limits: `20 MB` (`413`), empty body (`400`), missing or dot-leading name (`400`), token
required (`401`).

## GET /api/attachments?path=<absolute path>

Opens a file that was uploaded through `POST /api/attachments`. Token required. The path must be an
absolute file inside `T3_ATTACHMENTS_DIR` (default `~/.local/state/t3-workflow/attachments`); traversal,
files outside that folder and missing files are rejected (`400`/`404`), and files over 50 MB return
`413`. Images, PDF and plain text are
served `inline`; other types are served as an attachment. Responses set
`X-Content-Type-Options: nosniff` and a filename. The board fetches this endpoint with the token. Images and text are rendered in an in-app preview
dialog from a safe blob; PDFs open in a new tab; other files download. The token is never placed in
the URL.

## GET /api/fs

The folder picker behind the attachment and project path fields.

```bash
curl -s "http://127.0.0.1:8787/api/fs?path=$HOME" -H "X-Board-Token: $TOKEN"
```

```json
{ "path": "/home/you", "parent": "/home",
  "home": "/home/you",
  "directories": [ { "name": "projects", "path": "/home/you/projects" } ],
  "files": [ { "name": "notes.md", "path": "/home/you/notes.md", "size": 1234 } ] }
```

`path` defaults to the home directory and accepts `~`. Names starting with `.` are hidden from the
listing. `/proc`, `/sys`, `/dev`, `/root`, `/boot`, `/run` and any path containing a hidden directory are
refused. Errors: `401` without the token, `403` for those paths, `404` when the path is not a directory,
`400` when it cannot be read. Only names and sizes are returned — never file contents.

## GET /api/threads

The 200 most recent threads, with the latest run's status.

```json
{
  "threads": [
    { "thread_id": "thread:delegated-task:…", "title": "Refresh screenshots",
      "project": "cve-injector", "workspace_root": "/home/…/cve-injector",
      "status": "completed", "created_at": "2026-11-25T…" }
  ]
}
```

## POST /api/threads/<thread>/adopt

Turns an existing thread into an `in-progress` ticket, so work already running in T3 can be handled from the board.

```bash
curl -s -X POST "http://127.0.0.1:8787/api/threads/$THREAD_ID/adopt" \
  -H "X-Board-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"title":"Refresh screenshots","project":"cve-injector","profile":"fast"}'
```

The resulting ticket has `status=in-progress`, `thread_id` set to the adopted thread, and the note `adopted from a T3 thread`.

## GET /api/tickets/<id>/next-steps

Token required; rate-limited (`next-step` bucket, 20/min/client). Read-only: computes real follow-up
candidates from the ticket, report/evidence paths, project workspace and git branch/base state.

```json
{
  "ticket_id": "T-0002",
  "candidates": [
    { "kind": "reapply", "label": "Reapply on clean base",
      "reason": "branch 'ticket/…' is not based on the current 'main' history; …",
      "base_branch": "main", "base_sha": "a421c3f…",
      "source_branch": "ticket/t-0002-…", "source_sha": "be3314e…",
      "requires_confirmation": false, "confirmation_phrase": "" }
  ],
  "reasons": [],
  "active": null,
  "latest": null,
  "directBasePush": false
}
```

- `integrate` requires a clean single ticket commit ahead of the base; `requires_confirmation` is
  true and `confirmation_phrase` is `merge <ticket_id> into <base>`.
- `reapply` covers stacked/old/diverged branches. If no candidate exists, `reasons` explains why;
  an already completed reapply returns no new candidate and points at its follow-up ticket.
- `active`/`latest` expose the side run (`next_step_id`, `kind`, `state`, note, follow-up ticket id,
  thread/reviewer ids, report/evidence paths).
- `401` without/wrong `X-Board-Token`, `404` unknown ticket, `409`/`429` through the shared error
  contract; GET never mutates state.

## POST /api/tickets/<id>/next-steps

Token required and rate-limited. Body must be a JSON object with `kind` (`integrate|reapply`),
`confirm: true`, and for `integrate` the exact typed `confirmation` phrase from the preview. The
candidate is revalidated live; the endpoint only inserts a `queued` row and returns:

```json
{ "next_step": { "next_step_id": 1, "ticket_id": "T-0019", "kind": "reapply",
                 "state": "queued", "base_sha": "…", "source_sha": "…" },
  "ticket": { "id": "T-0019", "status": "done", "next_step": { … } } }
```

- `400` invalid kind, missing `confirm: true`, missing/wrong confirmation phrase;
- `401` invalid token; `404` unknown ticket; `409` ticket not `done`, no current candidate, or a
  second active next step for the same ticket; `429` rate limit.
- Execution is asynchronous: the watcher drains the queue under its existing lock. The parent
  ticket status remains `done`; `reapply` creates a linked `ready` follow-up ticket and `integrate`
  uses a temporary worktree with host test + independent review before finalization. Invalid or
  stale candidates leave state untouched.

## GET /api/tickets/<id>/events

```json
{ "events": [ { "event_id": 1, "ticket_id": "T-0001", "at": "…", "kind": "created", "detail": "status=backlog profile=fast" } ] }
```

## GET /api/brain/notes

The **Second Brain** menu's note index. It proxies `brain list --json` from the vault CLI; the board
never parses Markdown or wikilinks itself. Token required. The payload is the CLI array unchanged:

```json
[ { "path": "00 Inbox/Inbox Guide.md", "basename": "Inbox Guide", "type": "note",
    "title": "Inbox Guide", "project": "", "zone": "00 Inbox", "generated": false,
    "updated": "", "modified": "2026-11-28T07:34:55Z", "size": 520 } ]
```

The list and the graph are cached in-process for 10 seconds. Add `?refresh=1` (the UI's Refresh button)
to bypass the cache entry for that route; repeated refreshes are coalesced to at most one per second. `503` when the CLI is missing, fails, times out (10 s), or returns invalid
JSON; the body is a one-line `{"error": "…"}`, never a traceback.

The vault and binary default to `~/brain` and `~/brain/bin/brain`, override with `BRAIN_VAULT` and
`BRAIN_BIN`, or with `--brain-vault` / `--brain-bin` when starting the server.

## GET /api/brain/graph

The graph document, unchanged from `brain graph --json`:

```json
{ "version": 1,
  "nodes": [ { "id": "00 Inbox/Inbox Guide.md", "label": "Inbox Guide", "type": "note",
               "project": "", "zone": "00 Inbox", "generated": false, "degree": 0 } ],
  "edges": [ { "source": "00 Inbox/A.md", "target": "00 Inbox/B.md" } ],
  "unresolved": [ { "target": "missing note", "count": 1 } ],
  "stats": { "nodes": 365, "edges": 375, "unresolved": 0 } }
```

Edges are undirected for display and `degree` counts both directions. Unresolved links appear in
`unresolved` but are not nodes; attachments and tags are not nodes in v1. Token required; same cache,
refresh and `503` behaviour as `/api/brain/notes`.

## GET /api/brain/note?path=<relative path>

One note, read-only, from `brain get <path> --json`:

```json
{ "path": "00 Inbox/Inbox Guide.md", "basename": "Inbox Guide",
  "frontmatter": { "type": "note", "title": "Inbox Guide" },
  "body": "# Inbox Guide\n",
  "html": "<h1>Inbox Guide</h1>" }
```

`path` is not trusted. Before the CLI runs, the board rejects empty paths, absolute paths, `..` or `.`
segments, anything whose suffix is not `.md`, a path that resolves outside the vault, and any path with
a symlink component (`400`). A note the vault does not contain is `404`. A missing or failing CLI is
`503`. The response keeps the vault-relative path; the local absolute path is never returned. Token
required.

## Errors

| Status | Meaning |
|---|---|
| `400` | malformed JSON, missing field, invalid path, missing/negative/non-integer `Content-Length` |
| `401` | missing or wrong `X-Board-Token` |
| `404` | unknown ticket, report, or static file |
| `409` | the store refused the operation (invalid transition, unknown profile, second decision), a watcher run is already active, or a `t3`/watcher step failed |
| `413` | the request body is over its cap: 1 MB for JSON, 20 MB for an upload, 50 MB when reading an attachment |
| `503` | the brain CLI is missing, failed, timed out, or returned invalid JSON |

All error bodies are `{"error": "<message>"}`; the message is written for the operator, not for a machine.
The examples above quote those messages verbatim, so a few are not in English —
that is the string the service returns, not a translation of it.
