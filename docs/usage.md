# Usage guide

How to use the system, which workflow to pick, and what the watcher will and will not do on your behalf.

Read [README.md](../README.md) for the public overview, related parts (T3 Code, `gh`/GitHub, Telegram,
`t3-brain`/Second Brain, deploy commands) and installation; see
[installation.md](installation.md) and [agent-setup.md](agent-setup.md) for setup steps, and
[architecture.md](architecture.md) for the mechanics. The board also serves the same material as a
page: open **Guide** in its header, or `/guide` directly.

## 1. The mental model

The canonical end-to-end map (with diagrams and every gate/artifact) is [docs/e2e-flow.md](e2e-flow.md).

| Object | Lives in | Meaning |
|---|---|---|
| **Ticket** | this repository (`tickets.sqlite`) | the unit of work: what to do, how it is tested, which model, how urgent |
| **Thread** | T3 Code | where an agent actually works: plan, edits, commands, questions |

A ticket may or may not carry a thread:

- **no `thread_id`** — the watcher starts a **new thread** when the ticket becomes `ready`;
- **with `thread_id`** — the watcher **continues that thread** with the ticket's prompt. It never starts a second thread for the same ticket.

That single rule decides the whole flow, and it is what makes adoption real rather than bookkeeping.

## 2. What runs where

```
you                watcher                          T3 thread            external / host
─────────────────────────────────────────────────────────────────────────────────────────────
create ticket  →   ready → claim (clean tree, start SHA)
                   send prompt ───────────────────→  dev agent plans, edits
                                                     dev agent finishes
                   sync: thread completed   ←───────┘
                   → testing
                   run test_cmd ──────────────────────────────────────────→ host shell
                   exit non-zero → findings back to dev (bounded)
                   exit 0 → review
                   start reviewer ────────────────→  independent reviewer
                   VERDICT: ACCEPT ────────────────┘
                   host verification: run test_cmd on reviewed tree ───→ host shell
                   PASS (source host) → release: ticket branch + push
                   → done (report + evidence)
                   optional: PR + auto-merge ─────────────────────────────→ GitHub (gh)
                   merge polling → merged / conflict / checks_failed ──────→ GitHub (gh)
                   optional: deploy → verify → rollback ─────────────────→ project commands
                   owner-triggered Next step → reapply follow-up or integrate in temp worktree
```

Nothing external is assumed unless configured: the core loop needs T3 Code plus a target git
repository; GitHub PR/auto-merge, Telegram, Second Brain/`t3-brain` and deploy commands are optional
and documented in the [README related-parts table](../README.md#related-parts-and-setup).

Two honest clarifications:

1. **The agent works in the thread; the test runs outside it.** The test stage executes the ticket's
   `test_cmd` on the host (or in the container) and reads the exit code. It does not ask the thread to
   run the tests, so a passing test cannot be faked by the model.
2. **Planning happens inside the thread.** There is no separate "plan gate". The ticket body is the
   contract; if you want to see a plan first, say so in the body and set *requires approval* so the
   watcher waits for you before it starts.

## 3. Two workflows

### A. New work → new thread

Use when nothing exists yet.

1. **＋ Ticket** on the board (or `/ticket` in Telegram, or `tickets/cli.py add`).
2. Fill in the title, project, model profile, **context** (including acceptance criteria), optional
   attachments (PRD, spec, screenshots), and either leave the test command automatic or choose a
   custom command.
3. Move the ticket to `ready`.
4. The watcher claims it, starts one thread, and records the thread id on the ticket.
5. When the thread finishes, the watcher moves the ticket to `testing` by itself, runs the test
   command, and either sends it to `review` (exit 0) or back to `in-progress` with the failure text.
6. A ticket in `review` is released automatically: `ticket/T-xxxx-<slug>` is pushed and the ticket
   becomes `done` with a report. The report is the **whole final record**; **Independent review** is
   one tab inside it, not the report by itself. See [report-structure.md](report-structure.md).

### B. Existing work → adopt the thread

Use when an agent is already working, or when you want to continue an earlier thread instead of
starting over.

1. **Adopt thread** on the board, pick the thread from the list, and add context. Leave the test field
   empty for automatic discovery, or choose a repo-owned/custom command.
2. The ticket is created as `ready` **with the thread id attached**.
3. The watcher sends the ticket prompt **into that same thread** and records a `continued` event.
4. The rest is identical: thread finishes → `testing` → `review` → release → `done`.

The work, the plan and the follow-up questions all stay in one thread, which is what keeps the
context intact. The board shows the ticket and its thread side by side.

### C. Work that needs your decision first

Tick **requires approval** (or `/ticket` then edit the flag in the database — the UI is the intended
path). The watcher creates an approval request instead of starting:

- Telegram sends one message with the id;
- the board shows a card with **Approve** / **Reject**; `/approve <id>` and `/reject <id>` work too;
- the first decision wins; a second one is rejected;
- `reject` moves the ticket to `blocked`, `approve` lets the watcher proceed.

### What happens in `review` (independent review)

Before a ticket is pushed, a second thread judges the work in a fresh context. It is started by the
watcher, runs in the same project folder, and by default uses the ticket's own harness and model; set
`verification.profile` to a preset (for example `deep`) if you want a different model for reviews.

The reviewer receives the ticket, the recorded test proof, `git status` and `git diff HEAD` — not a
summary written by the dev model — and must end its reply with exactly one line:

```
VERDICT: ACCEPT
```

or

```
VERDICT: REJECT
```

| Outcome | Ticket |
|---|---|
| `VERDICT: ACCEPT` | host verification runs next (below); on host `PASS` release pushes the branch, writes the report and moves to `done`. The card reads `review accept · first attempt`; the budget appears only after a rejection (`reject · attempt 1 of 2`), because a spare attempt is not work left undone |
| `VERDICT: REJECT`, attempts left | findings are sent into the dev thread and the ticket goes back to `in-progress` |
| `VERDICT: REJECT` at `verification.maxAttempts` | `blocked`, findings in the note and the report |
| no verdict line | `blocked` — a reply that does not decide is not an acceptance |
| reviewer failed, asked a question, or exceeded `verification.timeoutMinutes` | `blocked` |
| the project folder changed while the reviewer was reading it | `blocked` — the verdict no longer belongs to that tree |

Defaults live in `~/.config/t3-workflow/config.json`:

```json
"verification": { "enabled": true, "profile": "", "maxAttempts": 2,
                  "timeoutMinutes": 20, "maxDiffBytes": 60000 }
```

`enabled: false` restores the old flow, where `review` releases directly. `maxDiffBytes` caps the diff
that goes into the prompt; a larger change is truncated in the prompt and says so.

After `VERDICT: ACCEPT` and before release, the watcher runs the **host verification gate** using the
ticket's repo-owned `test_cmd` on the exact reviewed tree (fingerprint checked before and after):

| Host result | Meaning | Ticket |
|---|---|---|
| `PASS` | command exited 0, repo-owned, fingerprints match the reviewer baseline | release may run; recorded with source `host`, command, exit code, duration, baseline and output tail |
| `FAIL` | command exited non-zero on the unchanged tree | output tail goes to the dev thread, ticket returns to `in-progress`, bounded by `retry.maxTestAttempts`; when spent it blocks with `FAIL` evidence |
| `BLOCKED` | missing/auto-discovered command, missing reviewer anchor, tree changed before or during the command, timeout or launch error | ticket blocks with report/evidence; `BLOCKED` is never `PASS` |

A new reviewer start, clear, rejection, host FAIL bounce or move back to backlog/ready/in-progress/testing
clears the current verification result and reviewer verdict, so a stale `PASS`/`ACCEPT` cannot pair with
a different tree. The `FAIL` retry budget uses its own `verify_gate_attempts` counter, so a passing
test/thread sync cannot reset it; it clears on host `PASS` or when the ticket returns to `ready`/`backlog`.
Manual `tickets/cli.py verify-result` remains available but is stored with source `manual` and is never
accepted as an auto-merge proof; `verification.enabled=false` also refuses auto-merge for any stale result.

### When something fails (and how it comes back)

The loop is meant to finish without you, so failures are classified rather than dumped as `blocked`:

| Failure | What happens | Bounded by |
|---|---|---|
| The test fails | the output tail is sent **into the dev thread**, the ticket returns to `in-progress`, and testing waits until the thread starts a new run | `retry.maxTestAttempts` (3) |
| The dev thread reports `failed`/`cancelled`/`interrupted` | the ticket goes back to `ready` for another attempt | `retry.maxThreadAttempts` (3) |
| `t3 thread start`/`send` fails to run (crash, timeout, non-JSON) | same retry, with the exit code in the note | `retry.maxThreadAttempts` (3) |
| The review rejects | findings into the dev thread, one review attempt spent | `verification.maxAttempts` (2) |
| Host verification fails (`FAIL`) | output tail into the dev thread, ticket `in-progress`; at the budget it blocks with `FAIL` evidence | `retry.maxTestAttempts` (3) |
| Host verification is `BLOCKED` | ticket blocks with report/evidence (missing/auto-discovered command, missing anchor, changed tree, timeout or launch error) | — |
| The ticket has no custom test command | automatic discovery asks the dev thread for one `TEST COMMAND:` line | — |
| Provider usage limit | `blocked` with a retry time; the watcher puts it back in `ready` by itself after `retry.quotaBackoffMinutes` | `retry.maxQuotaAttempts` (3), then it waits for you |
| Context overflow, model removed, provider version mismatch | `blocked` at once: a retry re-sends the same history or needs an upgrade | — |
| A model or preset is unknown, a remote is missing, a push fails, the reviewer never decides | `blocked`: retrying would loop forever, and a stuck ticket must not starve the queue | — |

Two guards make the loop safe rather than optimistic: the resume anchor (`dev_run_id`) stops the
watcher from testing the code that just failed, and every retry is counted on the ticket
(`dev_attempts`, `test_attempts`) so a broken loop ends in `blocked` with the reason, not in silence.
The classification comes from T3's own error item (`failure.class` and `failure.message`), read
read-only; the measured taxonomy is in `docs/retry-evidence.md`.

Telegram announces the work as it moves: an acknowledgement when a ticket is claimed, the agent's plan
(the first assistant message of the run, once per run), a retry notice, the review verdict, and on `done`
the markdown report as a document. Every ticket-driven message starts with `🤖 ticket automation`, so it is
distinguishable from a reply to a command you typed (`/send`, `/ctx`, …), which carries no prefix.

## 4. Recommendations

### Choosing the harness and the model

The board does not invent a list. It reads T3's own provider cache (`~/.t3/caches/<instanceId>.json`),
so the dropdowns show exactly the harnesses and models T3 currently reports as installed and enabled:
`pi` and `opencode` on this machine, with 38 and 141 models respectively. Disabled harnesses are
listed nowhere in the pickers, and the API rejects them.

There are two ways to choose:

1. **Harness + model** — pick the harness (`pi`, `opencode`, …) and then a model from that harness.
   This is stored on the ticket as `provider` + `model` and wins over everything else.
2. **Preset** — a named pair from `~/.config/t3-workflow/config.json`. Choosing a preset fills the
   harness and model for you and hides those two pickers; leaving it on *manual* shows them again and
   keeps whatever you selected.

Resolution order, from strongest to weakest: **ticket `provider`/`model` → ticket preset →
`defaults.profile`**. A half-filled choice (a provider without a model) is rejected, and so is a
model that the catalogue does not list for that harness.

**Model options** (`thinking`, `variant`, `effort`, `agent`) are shown under the model picker for
information. The `t3 thread start` CLI has no flag to set them, so the thread keeps the project
default options; changing them per ticket is a T3 feature, not something this tool can fake.

The bundled presets remain a convenience, not a limit:

| Preset | Provider / model | Use for |
|---|---|---|
| `fast` | `pi` · deepseek-v4.1-flash | most work: code changes, tests, documentation |
| `deep` | `pi` · qwen3.8-max | ambiguous problems, architecture, debugging that resists a quick pass |
| `cheap` | `pi` · claude-haiku-5-5 | mechanical edits, renames, small fixes |
| `build` | `opencode` · big-pickle | when you specifically want the other harness driving the thread |

### Priority

| Value | Meaning | When |
|---|---|---|
| 1 | urgent | production broken, blocking work |
| 2 | high | promised for today, or blocks somebody else |
| 3 | normal | the default queue |
| 4 | low | polish, cleanup |
| 5 | later | ideas that should not compete for the slot |

The watcher takes the lowest number first, then the oldest ticket at that priority.

### Writing a test command

The board's **Test gate** is always visible. When the selected project has a configured
`projects.<title>.test_cmd` or a safe detected command, the field is prefilled with that command and
its source is shown; edit it if the project needs a different repo-owned command. A command flagged
`needs_setup` is shown as a warning but not auto-filled. The entered command runs from the project
directory and ends with an exit code, for example `make check`, `go test ./...`, `npm test -- --run`
or `python3 -m unittest discover -s tests`. Prefer the command CI runs. Only the last 40 lines are
stored as proof, with terminal control sequences stripped.

If no safe command exists, uncheck **Use a repo-owned or custom test command** to use automatic
discovery: at `testing` the watcher asks the dev thread to inspect the work, add or update tests, and
return exactly one line:

```
TEST COMMAND: <one command for this project folder>
```

The host still runs that command and uses the exit code as proof; the agent's prose is never proof.
Auto-discovery is a manual fallback for trusted repositories/agents: because the agent chose the
command, it is **not repo-owned and cannot satisfy the auto-merge gate**. The wait is bounded by
`limits.maxTestDiscoveryMinutes` (default 30). A custom command left empty in the board is rejected
inline; the watcher never derives a command from ticket prose. API callers that omit `test_cmd` still
get automatic discovery.

### Context and attachments

- **Context** is the ticket body: acceptance criteria, file hints, links, what not to touch. The agent
  receives it verbatim in the prompt.
- **Attachments** accept multiple files. Drop one or more files (up to 20 MB each) or browse; every file
  is copied to the state folder and its absolute path is sent to the agent. Paths can also be pasted and
  added manually. Each row has **Remove**; the list is saved with the ticket and restored when you edit it.
- A PRD, specification or screenshot is better as an attachment than pasted into the description.
  Uploaded files are not binary fields in SQLite; the ticket stores their paths.
- The agent can read the attachments from this machine. `t3 thread send` itself remains text-only.

### When to adopt instead of creating

| Situation | Do this |
|---|---|
| An agent already produced work in a thread | adopt that thread |
| You want to continue yesterday's thread | adopt it |
| A new, independent piece of work | create a ticket (new thread) |
| The same topic but a different deliverable | create a new ticket; keep the old thread as history |
| A thread that is still running | adopt it — the watcher queues the prompt as the next turn |

### Project defaults (one-line tickets)

A project can carry its own defaults, so creating a ticket is title + project:

```json
"projects": {
  "t3-workflow": { "test_cmd": "make check", "profile": "agent" }
}
```

The board applies the project's **profile** preset and safe test command when selected; the Test
gate makes the chosen source explicit and editable. `tickets/cli.py add` still uses `--test` /
`--profile` when given. A provider/model pair in the defaults is validated like an explicit choice.

### Editing and deleting

- **Edit** changes the human-owned fields: title, context, test command/mode, priority, attachments, risk tier,
  preset, provider/model and project. It goes through `store.update()`, is refused on a `done` ticket, needs
  `force` while a stage is working on it, and is recorded as an `edited` event.
- **Delete ticket** in a card's **More actions** menu (or `tickets/cli.py delete T-0001 --yes`, `POST
  /api/tickets/<id>/delete` with `{"confirm": true}`) asks for confirmation, writes the report first,
  records a `deleted` event with a snapshot of the row, then removes it. `GET /api/report/<id>` keeps
  serving the file, so the evidence outlives the ticket.

### The board, scopes and cards

The first load opens the **Active** board: the flow rail shows Ready, In progress, Testing, Review and
Blocked counts, and only populated active lanes render (an empty stage is a rail chip; selecting it
opens a short empty lane). **Backlog** is a full-width band above the active flow and **Done** is a
band below it when toggled (`Backlog 7`, `Done 6` set `?show=backlog`, `?show=done` or
`?show=backlog,done`); each band lays cards in a 3-column grid on wide screens (2 ≤1100px, 1 on
phones). This keeps the lifecycle readable top-to-bottom and never squeezes or clips seven equal
columns. The URL wins over stored state, and reloads restore the choice; search (`?q=…`), project
(`?project=…`) and view (`?view=list`) follow the same URL-first rule. A search that only matches
hidden Backlog/Done tickets says so and offers to open that band; search and project filter Board and
List identically. On a phone the flow rail shows one active stage at a time; a toggled shelf band is
visible independently, not as a fake active stage.

The header holds the brand, Board/Second Brain links, **＋ Ticket**, a **More** menu (Adopt thread,
Register project, Check now, watcher heartbeat, time zone, Board legend, Guide) and the theme button.
The toolbar below it (inline on wide screens) holds search with a Clear button and match count, the
project filter, risk and priority filters, a sort selector (newest, priority, risk, project), the
Backlog/Done shelves and the Board/List switch. Sort/filter/archive state is URL-first (`q`, `project`,
`risk`, `priority`, `sort`, `archived`, `show`, `view`). The Backlog/Done shelves keep their counts and
`show` persists in the browser as before. **Done** is capped to the newest 6 cards (session-only
**Show all Done (N)** / **Show recent 6** button; no cap when a search/filter leaves 6 or fewer); archive
finished/parked work from a card's More actions or List actions. **More → Show archived** loads
`?archived=1`; archived cards carry an `archived` badge and can be unarchived the same way. Default
`/api/tickets` calls omit archived rows. Timestamps are stored and returned in
UTC; the **Time zone** selector only changes the display (UTC, WIB, WITA, WIT or the browser's zone) and is
remembered. A thread started by the watcher is titled `<ticket id> · <title>` (and
`<ticket id> · review · …` for the reviewer), so T3's own sidebar shows which threads belong to the
automation.

The **More** menu carries the watcher's heartbeat (`watcher: 12s ago`), written by every loop and by a
one-shot step. While a step runs it says `checking (Ns)` — a step may legitimately take the test timeout,
so that is not called stale until 2 000 seconds. Otherwise it turns amber with `(stale)` after three
intervals, and its tooltip carries the last message. **Check now** runs `watcher.py --once` immediately
(the claim is atomic, so it cannot double-start a ticket) and shows its last line.

A card shows the id, a two-line title, the project, p1/p2 priority and exceptions (blocked reason,
approval required/pending/approved, failed/rejected review, verification failure or missing project).
Done cards always show an outcome row (`review: … · verify: …`, plus `no thread recorded` when
applicable) and a Next-step row (active/completed follow-up, available kind or every unavailable
reason). Once merge/deploy observations exist, a compact ship line shows `merge: <state> · <short commit>`
and/or `deploy: <state> · exit <code>` (green for merged/deployed, red for closed/conflict/
checks_failed/blocked/failed/rolled_back) with details in its tooltip. The title opens the report; one contextual primary is visible: **Move** (allowed transitions),
**Retry** for blocked, **Live** while a thread runs, **Next step** for a real Done candidate/active run
(active labels its state), **History** only for Done with a thread and no Next step primary, or
**Report** for legacy Done without a thread. **More actions** holds the report, thread details, History
when Next step is primary, Edit on non-Done tickets, Move…/Force move… (Force move also on Done as the
recorded override), Archive/Unarchive for done/backlog tickets, Delete while not working, and metadata.
Done is final, so Edit is absent there. Delete is offered on backlog, ready, blocked and done tickets —
never while a stage holds the ticket — always keeps the report and a snapshot, and asks for confirmation. Every card still supports
drag-and-drop; the Move control is the keyboard/single-pointer alternative. Running cards carry a
stage line: `queued for the watcher`, `running repo-owned test command`, `running auto-discovered test
command (not auto-merge proof)`, `finding a test command in the thread…`, `reviewer running · …`,
`reviewer accepted — host verification pending`, or `thread running · command execution · 3s ago`. The
List view shows the same outcome and merge/deploy summary in a State column plus a Next step column for
Done; sort/risk/priority filters apply identically to Board and List.

The **List** switch shows the same filtered envelope as a table (id, title, status, priority, project,
state, next step, updated, actions), remembering the choice. Pending approvals stay on the card with Approve and
Reject. The live modal has a thread selector (implementation or review), merges that thread's steps and
messages in time order, and — when the thread is `waiting` — offers an answer box that sends the reply
and resumes the ticket without re-sending the prompt. A live modal follows the thread every five
seconds — the last turn items (what it is doing now) and messages (what it said) — stops when closed or
after three failures, pauses while the tab is hidden, and keeps a manual Refresh. The log is not an
`aria-live` region, so a poll does not re-announce the conversation; the status line announces the
change instead.

Loading shows a status line; a failed initial load shows an error banner with **Retry** instead of an
empty board. When Active has no tickets and no shelf is shown, a **Nothing in motion** panel reports the
Backlog/Done counts and offers **Show Backlog**, **Show Done** and **New ticket** instead of blank lanes.
An empty queue offers **New ticket**, a filtered miss offers **Clear filters**, and hidden search matches
offer the shelf that contains them. Blocked tickets also raise a short "needs a person"
row with a **Review blocked** button when the Blocked count is non-zero.

### Reading in the board

The **More** menu's **Board legend** button opens the legend: what each column means, what `p1…p5` are,
what the review badges say and what the move controls do — written for a phone, where hover does not
exist. `/#projects`, `/#legend`, `/#list` and `/#report-<id>` open those dialogs directly (used for
support links and screenshots).

- **report** (the card title or **Open report** in More actions) opens the **final report** reader: the whole record written at `done`, with a tab per section. The default tab is Summary; **Independent review** is the reviewer's verdict/findings, while **Evidence** holds the host's test proof — neither one is the whole report. The tabs are Summary, Test command, What was asked, Result, Deliverables, Evidence, Independent review and History; **Open full page** and **Open raw markdown** are one click away. A ticket deleted before sections existed still opens: the saved page's content is
  shown, or the markdown if that page is missing. On `done` a standalone
  HTML page is written next to the markdown and sent to Telegram as the report document — that page is
  the lightweight, proper report; a PDF would only add a renderer. A report written before the page
  existed (or a ticket deleted before it) still opens: the dialog takes the saved page's `<main>` content,
  and falls back to the markdown only when that page is missing.
- **thread** (in **More actions** when the ticket has a thread) opens the thread's details — title, project, status, created time and the raw id — from
  T3's own list, with a copy button. The board mirrors a thread; it does not own it.
- **Drop one or more files** onto the attachment zone to copy them here (up to 20 MB each,
  token-guarded). Newly uploaded images show a thumbnail; saved paths show the file name and size. Every
  row has **Open** and **Remove**: Open fetches a file in the board's attachments folder with the board
  token. Images and text open in an in-app preview dialog; PDFs open in a new tab; other files
  download. Arbitrary paths outside that folder remain metadata for the agent and are not served.
  Remove drops it from the ticket. The list is restored when the ticket is
  edited. The picker offers the same path insertion.
- **Second Brain graph**: hover a node for a context card (toggle **Hover info**), open **?** for an
  explanation of every option, choose **Preview** or **Raw Markdown**, and scroll the Backlinks column
  independently. Backlinks has its own filter and shows 25 at a time with **Show more**, so a project
  with hundreds of backlinks stays usable; the count and a Clear control are always visible. The header
  theme button cycles system → light → dark and remembers the choice.
- **Theme** applies to the board and the graph. System follows the OS; light/dark override it.
- **Browse…** next to an attachment or a project path opens a folder picker that reads this machine,
  starting at your home directory. It lists names only, refuses `/proc`, `/sys`, `/dev`, `/root`,
  `/boot`, `/run` and hidden directories, and requires the board token; pick a file for an attachment,
  or a folder for a project.

### Waiting, and what an error looks like

Every request moves a thin progress bar at the top of the page, and the control that started it shows a
spinner and disables itself, so a slow call never looks like a dead button. Errors that belong to a
dialog appear **inside it** and leave the form intact (registering a folder that is already a T3 project
says which project owns it, instead of a raw CLI error). A failed board load shows an error banner with
**Retry** above the board area; it never masquerades as an empty queue.

### The test command, and when it can wait

The test command is the proof: the watcher runs it on the host and only the exit code decides. With
automatic discovery, the agent may add or update tests in the dev thread, but it must return one
`TEST COMMAND:` line; the host runs that command separately. A missing line blocks the ticket with an
explicit reason, and a failing command follows the normal bounded repair loop.

The project detector still reads a `Makefile` target `check`/`test`, `go.mod`, `package.json` scripts,
`Cargo.toml`, pytest configuration and `tests/`. It is a **suggestion** shown when you enable the custom
field, not a default. A command flagged as needing setup (Docker, database, browser, watch process) is
shown but never auto-filled. You can also set `projects.<title>.test_cmd` in config; that remains a
suggestion for board tickets and a default for the CLI.

The dev, verifier and test-discovery prompts ask the agent to check installed skills, read the relevant
`SKILL.md`, use only skills that exist and fit, and name them (or say none fits). They also require
project files or official documentation for external facts, so a review is not performed in isolation
or from invented sources.

## 5. Walkthrough: adopt a running thread

```
1. Board → Adopt thread → pick "cve-injector · Fix image size [running]"
2. Profile: fast · Context: "Selesaikan perubahan ukuran gambar, tambahkan test." · Test: make check
3. Ticket T-0007 appears in Ready with the thread attached.
4. Watcher: sends that prompt to the thread (event: continued).
5. Thread finishes → watcher moves T-0007 to Testing.
6. Watcher runs make check → exit 0 → Review.
7. Release pushes ticket/t-0007-… and writes the report; T-0007 is Done.
```

If the thread fails instead, the watcher moves the ticket to `blocked` and the note says
`thread failed`. Move it back to `in-progress` after fixing the cause.

### Deleting on one side, and what the board shows

The board and T3 are not a mirror that copies deletions; they own different things.

| You do this | Ticket | Board / T3 |
|---|---|---|
| Delete a thread in T3 | kept, with report and events | the watcher blocks it with `thread … no longer exists in T3` instead of waiting |
| Remove a project in T3 | kept, with report and events | the card shows a **project missing** badge |
| Delete a ticket (board, `cli delete --yes`, API with `confirm: true`) | row removed after a `deleted` snapshot; report file kept | the T3 thread is **not** deleted — it is work history T3 owns |
| Remove a project from the board | tickets kept; their cards show **project missing**; reports kept | the project **and all of its threads** are deleted (`t3 project remove --force`) |
| Delete a report file by hand | kept | `/api/report/<id>` no longer serves it |

Deleting a ticket cannot remove its T3 thread: the CLI has no per-thread delete (`t3 thread --help` lists
only `list|start|send|show`). The only thread deletion available from here is project-wide: **Register
project → Existing projects → Remove…**, which asks you to type the project title and then runs
`t3 project remove --force`. That is why the mirror is one-way for tickets, and why removing a project is a
deliberate, typed confirmation.

A usage limit is retried automatically: the ticket blocks with a time, and the watcher returns it to
`ready` after `retry.quotaBackoffMinutes` (default 60) until `retry.maxQuotaAttempts` (default 3) windows
are spent — then it waits for you. Any other blocked ticket is retried from its card: **Move → Ready**.

## 6. Second Brain

The header's **Second Brain** tab (`/#brain`, bookmarkable) opens the read-only view of the `~/brain`
vault. It is a separate destination, not a dialog: the ticket toolbar is hidden, the brand and Guide
link stay, and **Board** returns to the queue without losing the selected list or board view.

The data comes from the brain CLI (`brain list`, `brain graph`, `brain get`), proxied by the board.
The board does not parse wikilinks or Markdown links, and it never writes to the vault. The notes,
links and degree values are exactly what `brain graph --json` reports, so a broken link is fixed in
brain, once, and both views agree.

**Desktop** shows the note list on the left and the graph on the right. **Mobile** offers List and
Graph tabs, list first; the graph tab scrolls the graph into view. The list is the text alternative to
the canvas graph (WCAG 2.2 SC 1.1.1), so every note can be reached and opened with a keyboard and a
screen reader without touching the graph.

- **List**: search by title, path, project, zone or type; filter by zone, type and project; sort by
  title, type, project, zone, modified date or size. Enter or Space on a title opens the note. On a
  phone the table shows title and project; the other columns remain on wider screens and in the note
  detail.
- **Graph**: node size follows `degree`; colour groups follow the project inside `10 Projects` and the
  zone elsewhere by default, or the note type when the **Colour** control is set to Type. Colouring
  the whole `10 Projects` zone would paint almost every note the same colour. Drag to pan, wheel or
  the **− / +** buttons to zoom, **Fit** to frame the visible nodes, **Reset view** to return to
  100%, **Re-layout** to run the force layout again.
- **Filters** drive both views at once: the same search, zone, type, project and orphan choice hides
  notes in the list and nodes in the graph. **Local graph** keeps the selected note and its neighbours
  at depth 1 or 2; **Global graph** is the same checkbox off. Hover highlights neighbours; click a node
  to select it and open its detail.
- **Note detail** shows the title, path, frontmatter as a definition list, outlinks and backlinks
  (computed from the loaded graph, no extra request), with counts. **Preview** uses the server's
  escaped Markdown renderer; **Raw Markdown** is a read-only `<pre>` for copy/paste, and **Copy path**
  is available when a deep link cannot open. Note HTML never becomes executable. **Open in Obsidian**
  is a convenience; it is not the only way to read the note.
- **Refresh** asks the board to bypass its 10-second cache (`?refresh=1`). Loading and failure are
  visible; the list stays usable when the graph library or the CLI fails, and a retry control is
  offered.

Limits: notes and `[[wikilinks]]` only — attachments and tags are not nodes; no editing, no full-text
search, and no clustering for a vault of tens of thousands of notes. The board host must be able to
run the brain CLI and read the vault. All `/api/brain/*` routes need the board token, including note
bodies; `GET /api/brain/note` validates every path and refuses traversal and symlinks. The vault must
remain clean: this view never calls `brain put`.

## 7. FAQ

**Does everything happen on the same thread?**
The agent's work does. Tests run outside the thread by design, and the release is git, not an agent
task. One ticket never gets a second thread.

**Can the watcher change the thread's status?**
No. T3 owns thread state; the watcher only reads it (`thread show`) and moves the ticket accordingly.

**What if the agent asks me something mid-thread?**
T3 reports the thread as waiting. The watcher leaves the ticket alone, and the card's live modal shows
an answer box for the waiting thread: send the reply there and the ticket returns to `ready` and is
claimed without re-sending the ticket prompt. Approval requests inside a run are not answered from
Telegram (the CLI has no such command).

**Why did my ticket go back to `in-progress`?**
The test failed. The output tail is in the ticket's proof and in the report. Fix, then move it to
`testing` again (or let the watcher pick it up after you push a fix into the thread).

**Can I edit a ticket?**
Yes, from the card (`edit`) or `tickets/cli.py edit T-0001 --title … --test …`, while the ticket is not
finished. A ticket a stage is working on needs `--force` (the board sends it), and a `done` ticket is
final: its report is the record. Deleting asks for confirmation, keeps the report on disk, and writes a
`deleted` event with a snapshot of the row, so history is not lost.

**Why is the priority a dropdown and not a checkbox?**
A checkbox only carries two levels. Five levels let the queue stay meaningful; the labels in the
dialog spell out what each one means.

**Why are there two dropdowns instead of one?**
A harness (provider instance) hosts many models, so the choice is two steps: pick the harness, then
the model it offers. Both lists come from T3's cache, which is why a harness you disabled in T3 simply
does not appear.

**Can I let it run unattended?**
Yes, within the limits: `watcher.maxConcurrent` keeps one ticket in flight, and
`limits.maxInProgressMinutes` moves a stuck ticket to `blocked`. Push is automatic to a ticket branch;
with `release.pullRequest.enabled` and `release.autoMerge.enabled` (plus a protected base branch) the
watcher requests and then polls GitHub's merge. Deployment runs only when you explicitly enable
`deploy.enabled` and configure project commands (see below).

## 8. Do and do not

- **Do** write a test command that fails before the change and passes after it.
- **Do** adopt a thread instead of duplicating work.
- **Do** use approval for tickets that touch credentials, money or production configuration.
- **Do** keep one ticket for one deliverable; split large work into several tickets.
- **Do not** put secrets in the ticket body: it is stored in SQLite and echoed in reports.
- **Do not** expect merge or deploy without opt-in configuration: PR creation, auto-merge requests, merge polling and host verification exist, but auto-merge flags and `deploy.enabled` default to `false`; ruleset provisioning and deploy targets/secrets are operator-owned. Use the explicit **Next step** action for an owner-triggered reapply or validated integration.
- **Do not** run the systemd watcher and the compose watcher at the same time.

## Risk, trust, evidence and auto-merge (V1)

A ticket has `risk_tier` (`low|medium|high`, default `high`) and a `trust_level` snapshot
(`T0..T4`). Trust is configured per project in `trust.projects` with a safe `trust.default: T0`;
the ticket can lower but never raise it. Promotion is manual:

```bash
python3 tickets/cli.py trust --project t3-workflow --level T2 --reason "manual review"
python3 tickets/cli.py trust --project t3-workflow --level T2 --show
```

The command updates config atomically and appends a `trust_audit` row. PR/agent counts never
promote trust.

### Auto-merge matrix

| Risk | Minimum trust | Auto-merge |
|---|---|---|
| `low` | `T2` | only when all gates pass |
| `medium` | `T3` | only when all gates pass |
| `high` | any | **never** |

Protected paths (`.github/**`, `Dockerfile`, `docker-compose.yml`, `deploy/**`, `migrations/**`,
`auth/**`, `payment/**`, `**/.env*`, config/cloudbuild) force effective high risk. Override
`risk.protectedPaths` only when the operator accepts the blast radius.

`release.pullRequest.enabled` and `release.autoMerge.enabled` both default `false`. Auto-merge
needs all of: a PR, repo-owned `test_cmd` (not `TEST COMMAND:` auto-discovery), `[PASS]` host proof,
host-sourced verification result `PASS` anchored to the reviewed tree (`verify_result_source=host`
and `verify_result_baseline == verify_baseline`), reviewer `VERDICT: ACCEPT` anchored to the
run/tree, no approval/forced move, and a passing eval when `AGENTS.md`, `.agents/**`, `skills/**`, `prompts/**`, `docs/features/**`,
`evals/**` (or configured `evals.requiredPaths`) changed. The release
must have a recorded commit/change set; an unreadable base or missing capture cannot auto-merge. A release
that changes those paths also requires a recorded eval PASS even when auto-merge is off. It requests
GitHub's `gh pr merge --auto` and never pushes base.

```bash
python3 tickets/cli.py add "Low change" --project t3-workflow --profile fast \
  --risk-tier low --trust-level T2 --test "make check"
python3 tickets/cli.py verify-result T-0001 PASS --details "fixture + build match"
python3 tickets/cli.py artifact T-0001 --type screenshot --path ./shot.png --produced-by browser
python3 tickets/cli.py eval-result T-0001 --file eval.json
python3 tickets/cli.py evidence-manifest T-0001
```

- `verify-result` accepts `PASS|FAIL|BLOCKED`; `BLOCKED` is never PASS and `FAIL`/`BLOCKED` refuse
  release. This manual CLI path records source `manual` and is separate from reviewer
  `ACCEPT|REJECT`; auto-merge only accepts the watcher's host-sourced result anchored to the
  reviewed tree. The watcher records it automatically after reviewer `ACCEPT` (see above).
- `artifact` records a path and SHA-256 (an absent file gets no hash). Kinds include
  `feature-map`, `ci`, `scan`, `sast`, `dependency`, `sbom`, `perf`, `a11y`, `screenshot`, `trace`.
  The manifest lifts the first `feature-map` and `ci` artifacts into their own keys and keeps
  quality artifacts in `quality_artifacts`; attach them before release.
- `eval-result` runs the stdlib gate in `tickets/eval_gate.py` / `evals/run_eval.py`: broken FAIL,
  working PASS, missing BLOCKED, frozen holdout, rubric 0–2 (10/10 required), no hard failures,
  3 rounds/2 workers/30 minutes, different-model judge by default. 10/10 is evidence, not
  certification. The holdout key is read from `T3_EVAL_HOLDOUT_KEY` or
  `~/.config/t3-workflow/evals/holdout-key.json` (or `--key`); copy
  `evals/holdout/key.example.json` there and keep the real key outside the worker workspace.
  Without the key the gate returns `BLOCKED`.
- `evidence-manifest` rewrites `T3_EVIDENCE_DIR/T-xxxx.json` (default state `evidence/`); release
  does it automatically before `done`.
- `tickets/cli.py false-accept T-0001 --detail "..."` records a manually observed reviewer false
  accept for `/metrics`.

### Merge observation and opt-in deploy

After release, the watcher observes every `done` ticket with a PR URL whose merge state is empty or
`pending`. `release.mergePoll` defaults to `enabled: true`, `maxAttempts: 360`, `timeoutMinutes: 720`,
`maxErrors: 3`. It records `pending`, `merged` (with merge commit and timestamp), `closed`, `conflict`,
`checks_failed`, or `blocked` (attempt/timeout/observation-error budget spent). A merge request is never
treated as merged; the merge is recorded only when GitHub reports it. `conflict` and `checks_failed` keep
the ticket `done` and send one bounded feedback message into the dev thread naming the failing checks;
close fixes via Next step/reapply or a fresh ticket. Terminal observations are not polled again.

`deploy` is **off by default** (`enabled: false`, `minTrust: T3`). Enable only after the PR/merge path is
proven for a project and provide its own commands. The `deploy.projects` key must match the ticket's
`project` field (T3 project title or absolute path; exact then case-insensitive lookup):

```json
{
  "deploy": {
    "enabled": true,
    "minTrust": "T3",
    "timeoutSeconds": 600,
    "verifyTimeoutSeconds": 600,
    "rollbackTimeoutSeconds": 600,
    "projects": {
      "my-project": {
        "deployCmd": "./scripts/deploy.sh",
        "verifyCmd": "./scripts/verify-production.sh",
        "rollbackCmd": "./scripts/rollback.sh"
      }
    }
  }
}
```

Deploy runs only for a `done` ticket with an observed `merge_state=merged` (+ timestamp and commit),
effective risk not `high` (protected paths force high), trust at least `minTrust`, repo-owned `test_cmd`,
`[PASS]` proof, host verification `PASS` with source `host` anchored to the reviewed tree, reviewer
`ACCEPT` anchored to run/tree, no `requires_approval` or `forced` event, and eval `PASS` when relevant.
It runs `deployCmd` then mandatory `verifyCmd` in the project directory. Failure runs `rollbackCmd`
when configured (`rolled_back`), otherwise records `failed`; timeout/launch error is explicit. An
interrupted `running` deploy is marked `failed` with "not retried automatically" — the watcher never
re-runs a possibly half-applied deploy. Command, exit code, bounded sanitized tail, state and timestamps
go into the report and evidence manifest; open `/api/tickets` hides `deploy_command`/`deploy_output`.

## Next step for completed tickets (V1)

A `done` card shows **Next step** as its contextual primary action only when the backend computes a
real follow-up from the ticket store, report/evidence paths and the project's git state; otherwise it
keeps History. Clicking opens a token-guarded dialog (`GET/POST /api/tickets/<id>/next-steps`) with the
preview and an explicit confirmation; nothing runs on GET or while the dialog is open.

- **Reapply on clean base** appears when the recorded branch is stacked, based on older history or
  otherwise unsafe to integrate (for example a contaminated old ticket branch). Confirming creates one
  linked follow-up ticket in `ready` using the real parent description, report/evidence paths, source
  branch/commit and current base SHA; the parent stays `done` and links to the child. The watcher then
  runs the normal dev → host test → independent review → ticket-branch release pipeline, with copied
  project/test/profile/risk/trust fields and bounded retries.
- **Integrate** appears for a clean single ticket commit ahead of the current base. It runs in a clean
  temporary git worktree (the original checkout is not reset/stashed), starts an integration agent
  thread, runs the repo-owned `test_cmd`, then starts an independent reviewer anchored to the
  worktree/tree diff. Any test/review failure, conflict, missing verdict or moved base blocks with a
  report/evidence manifest and leaves the base untouched. On success the result lands through a
  configured PR/auto-merge path; if that is unavailable, direct base push is offered only when
  `nextStep.directBasePush` is `true` (default `false`) and the owner types the exact confirmation
  phrase. No force-push is used and integration evidence is written next to normal reports/evidence.
- The dialog uses real data only: candidate kind, base/source names and SHAs, reason and confirmation
  phrase are computed from the live ticket and repository. The card keeps its normal three-action
  contract; active/completed next-step state and follow-up links are shown inline. Candidates also
  revalidate at POST and again when the watcher dequeues the run. When a clean branch cannot be
  integrated because PR/auto-merge is off and `nextStep.directBasePush` is false, the card shows
  `Next step unavailable: …` with that visible reason instead of a dead button.
- Runs live in the separate `next_steps` table (`queued|in-progress|testing|review|done|blocked`) with
  base/source SHAs, follow-up/thread/reviewer links, proof, report/evidence paths, worktree/result SHA
  and confirmation; events on the parent record each transition. The parent's `verify_result` stays
  separate: an integration run uses its own host-test + independent-review evidence and does not
  fabricate a PASS for auto-merge policy. Reapply artifacts are `reports/T-xxxx.next-step-N.md` and
  `evidence/T-xxxx.next-step-N.json` (both manifest families are included in backups).

## Ticket isolation, test gate and blocked reports (V2)

- The board's **Test gate** is always visible. When a project has a configured command or a safe
  detected command it is prefilled with the source; choosing automatic discovery is explicit and
  says it is not repo-owned and cannot be used as auto-merge proof. An empty custom command is an
  inline validation error, not a "create anyway" confirmation.
- Before claiming a ready ticket in a git workspace, the watcher requires a clean `git status`.
  It records `start_sha` at claim; release refuses if HEAD moved, creates the branch from that base,
  stages only the workspace paths, and writes the ticket commit's own change set. A dirty workspace
  blocks the ticket (`workspace dirty...`) rather than inheriting the previous ticket's work.
- Blocked tickets get a persisted report and evidence manifest. Reviewer transport failures keep
  the sanitized T3 failure class/message and retry only within `verification.maxInfraAttempts`
  (default 2), then block; a missing/contradictory verdict or `VERDICT: REJECT` remains distinct.
- Reports show declared vs effective risk and protected-path reasons, verification result + source
  (`host`/`manual`) and command/exit/duration/baseline/time separately from reviewer verdict, start
  SHA, and ANSI-free test output. The board labels non-done reports as
  current, not final.
