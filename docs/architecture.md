# Architecture

How the pieces fit together, what each one owns, and where the boundaries are. The canonical
operator flow with diagrams is [docs/e2e-flow.md](e2e-flow.md).

## Components

```mermaid
flowchart LR
    subgraph EXT["External parts (owned separately)"]
        TG[Telegram bot]
        GH[GitHub + gh CLI<br/>PR / checks / auto-merge]
        BRAIN[brain CLI]
        VAULT[(~/brain vault<br/>read only)]
        PROJ[Target project git repos<br/>test_cmd + deploy commands]
        T3DB[(T3 statev2.sqlite<br/>read only)]
        SERVER[T3 Code server]
    end
    subgraph HOST["t3-workflow on one host"]
        WEB[Browser on the tailnet] <--> BD[board/server.py + UI]
        TG <--> BR[bridge/t3_bridge.py]
        WT[watcher.py]
        ST[(tickets.sqlite)]
        REP[reports/ + evidence/ + backups/]
        EV[evals/ + tickets/eval_gate.py]
    end
    T3[t3 CLI] --> SERVER
    SERVER --> T3DB
    BR --> ST
    BD --> ST
    WT --> ST
    WT --> T3
    BR --> T3
    BD --> T3DB
    BD --> BRAIN
    BRAIN --> VAULT
    ST --> REP
    WT -.-> GH
    WT -.-> PROJ
    EV --> ST
```

The sibling repositories/services and their setup links are summarized in
[the README related-parts table](../README.md#related-parts-and-setup): T3 Code (required), target
project repos, GitHub/`gh`, Telegram, the separate [`t3-brain`](https://github.com/momokii/t3-brain)
vault/CLI, project deploy commands and the eval harness all remain outside this repository's
ownership.

| Component | Owns | Never does |
|---|---|---|
| `tickets/store.py` | the state machine, atomic claim, approvals, proofs, reports, `next_steps` side table and evidence artifacts | call T3 or the network |
| `tickets/next_step.py` | compute real Next step candidates from branches/reports and build reapply/integration prompts/artifacts | mutate live tickets or run T3 from candidate reads |
| `tickets/verify_gate.py` | host verification command eligibility, bounded execution, sanitized tail and PASS/FAIL/BLOCKED classification | fabricate PASS, run auto-discovered commands, or touch network/T3 |
| `tickets/eval_gate.py` + `evals/` | stdlib eval gate over broken/working/missing fixtures, frozen holdout, independent judge and budget | treat 10/10 as certification or run without the holdout key |
| `tickets/github_merge.py` + `tickets/github.py` | normalize `gh pr view` check roll-ups, classify merge/closed/conflict/checks_failed/pending, build dev feedback | treat an auto-merge request as merged |
| `tickets/prod_release.py` | opt-in post-merge deploy gate, bounded deploy → verify → rollback execution, sanitized output | run when disabled/high risk, fabricate verification, or retry an interrupted deploy automatically |
| `watcher.py` | dev, test, review/release stages, merge polling and deploy processing; drains queued Next step runs (reapply follow-up or temporary-worktree integration) | invent a model profile; push the base branch automatically |
| `bridge/t3_bridge.py` | Telegram commands, audit log, approval notices, plan/verdict/report delivery | answer a T3 approval request itself |
| `board/static/index.html` | queue, dialogs, live thread view, watcher heartbeat, attachments | write a ticket outside the store API |
| `board/server.py` + `index.html` | HTTP API and the single-page board | write a ticket outside `store.move`/`store.add` |
| `board/static/brain.js` + `/api/brain/*` | the read-only Second Brain list, graph and note detail | parse wikilinks, write to `~/brain`, or serve a note path without validation |
| `scripts/alert.py` | one Telegram alert per failing unit | retry, restart, or decide anything |

T3 remains the owner of projects, threads and runs. This repository reads `statev2.sqlite` read-only
(`mode=ro`; the live run/turn queries also set `query_only`) for three things: the project list, recent
threads, and the latest run and turn item per thread so a card can say what is happening now. Nothing is
ever written to it.

![End-to-end ticket flow](../board/static/shots/flow-e2e.svg)

![Ticket and next-step state model](../board/static/shots/flow-states.svg)

## Second Brain seam

The board's **Second Brain** destination reads the vault through the brain CLI, not through its own
parser. `GET /api/brain/notes` and `/api/brain/graph` proxy `brain list --json` and `brain graph --json`
with a 10-second in-process cache; `GET /api/brain/note?path=…` proxies `brain get`. All three are
token-guarded. A note path is validated against traversal, non-`.md` suffixes and symlink components
before the CLI sees it, and the CLI runs with an argument vector, `shell=False`, a 10-second timeout and
`BRAIN_VAULT` in its environment.

This keeps one definition of a link (brain's), keeps the board free of a second Markdown parser, and
keeps the vault immutable from this side: the view never calls `brain put`. The browser holds the list
as the text alternative to the canvas graph; Cytoscape.js 3.35.0 is vendored, so there is no runtime CDN
and no build step. Details and limits: [second-brain.md](second-brain.md).

## Data model

`tickets`

| Column | Type | Meaning |
|---|---|---|
| `id` | text | `T-0001`, assigned from a monotonic sequence; deleted ids are never reused |
| `title`, `body` | text | what to do |
| `status` | text | one of the seven states |
| `priority` | integer | 1 (highest) … 5 |
| `project` | text | T3 project title or absolute path |
| `model_profile` | text | key into `config.models`; empty means `defaults.profile` |
| `test_cmd` | text | command the test stage runs in the project directory; empty means automatic discovery |
| `attachments` | text | ordered JSON list of absolute paths; `attachment_path` remains the legacy first path |
| `test_discovery` | integer | 0 not asked, 1 waiting for the dev thread's `TEST COMMAND:` line, 2 command selected |
| `requires_approval` | integer | 0/1; 1 makes the dev stage wait for an approval |
| `thread_id` | text | T3 thread, filled by the dev stage or by adoption |
| `branch`, `pr_url` | text | filled by the release stage |
| `claimed_at`, `claimed_by` | text | set by the atomic claim |
| `proof` | text | exit status plus output tail from the test stage |
| `report_path`, `pr_body_path` | text | the markdown report's path (its `.html` page is written beside it) and the PR body |
| `commit_sha`, `changed_files`, `change_stat`, `change_recorded` | text/integer | release commit and ticket-owned name-status/diffstat; `change_recorded=1` means the release/backfill captured the set, `0` means no release change set is known |
| `start_sha` | text | git HEAD recorded at claim; release must still match it and uses it as the ticket diff base |
| `verify_infra_attempts` | integer | bounded retry count for reviewer transport failures |
| `risk_tier`, `trust_level` | text | `low|medium|high` (default `high`) and `T0..T4` snapshot; protected paths can raise risk, project config clamps trust |
| `verify_result`, `verify_result_detail` | text | `PASS|FAIL|BLOCKED` verification result and detail, separate from the reviewer verdict |
| `verify_result_source` | text | `host` (watcher gate) or `manual` (`tickets/cli.py verify-result`); legacy empty rows are not host-verified |
| `verify_result_baseline` | text | reviewed tree fingerprint the host result is anchored to; policy requires equality with `verify_baseline` |
| `verify_result_at` | text | UTC timestamp the result was recorded |
| `verify_result_command` | text | repo-owned command the host gate ran (empty for manual results) |
| `verify_result_exit_code`, `verify_result_duration_ms` | integer | host command exit code and duration; `-1` means not recorded/unavailable |
| `verify_result_output` | text | sanitized, bounded tail of the host verification command |
| `verify_gate_attempts` | integer | dedicated host-gate `FAIL` budget counter; survives thread/test resets, resets on host `PASS` or a return to `backlog`/`ready` |
| `eval_result`, `eval_report_path` | text | eval gate result and report path for skill/rule/feature-map changes |
| `evidence_path` | text | structured evidence manifest path |
| `pull_request_url`, `pull_request_number` | text/integer | PR created through `gh` when enabled |
| `auto_merge_status`, `auto_merge_detail` | text | `requested|skipped`, with the policy reasons |
| `merge_state`, `merge_detail`, `merge_checks` | text | observed PR state (`pending|merged|closed|conflict|checks_failed|blocked`), detail and normalized check summary |
| `merged_at`, `merge_commit`, `merge_checked_at` | text | merge observation timestamp, GitHub merge commit oid and last observation time |
| `merge_poll_started_at`, `merge_poll_attempts`, `merge_poll_errors` | text/integer | bounded polling start, total attempts and consecutive observation errors (internal fields hidden from public API) |
| `deploy_state`, `deploy_detail` | text | `running|deployed|failed|rolled_back|blocked` and detail |
| `deploy_command`, `deploy_output` | text | operator deploy command and sanitized bounded output (hidden from public API) |
| `deploy_commit`, `deploy_started_at`, `deploy_finished_at` | text | observed merge commit deployed and timestamps |
| `deploy_exit_code`, `deploy_attempts` | integer | last deploy/rollback exit (`-1` unavailable/blocked) and attempts |
| `archived_at` | text | UTC timestamp when a `done`/`backlog` ticket is archived; empty when active |
| `verify_thread_id`, `verify_run_id` | text | the reviewer thread and run of the current attempt |
| `verify_provider`, `verify_model`, `verify_attempt` | text, integer | who reviews, and how many attempts were used |
| `verify_verdict`, `verify_findings` | text | `ACCEPT`/`REJECT`/`FAILED`/`TIMEOUT`, and the reviewer's words |
| `verify_started_at`, `verify_finished_at`, `verify_baseline` | text | budget, and the tree fingerprint the verdict belongs to |
| `dev_attempts`, `test_attempts` | integer | retry budgets: thread failures and failing tests |
| `dev_run_id` | text | resume anchor: the run the dev thread was on when findings were sent |
| `retry_after`, `quota_attempts` | text, integer | when a quota-blocked ticket may try again, and how many windows it used |
| `note` | text | last human or stage note |
| `created_at`, `updated_at` | text | ISO-8601 UTC |

`events` — append-only history: `created`, `moved`, `forced`, `claimed` (detail may include `base=<sha>`), `thread`, `continued`, `test-discovery`, `dev-outcome`, `dev-outcome-error`, `dev-outcome-truncated`, `changes`, `proof`, `approval-requested`, `approval-decided`, `branch`, `report`, `pr-body`, `edited`, `deleted`, `archived`, `unarchived`, `verify-started`, `verify-accept`, `verify-reject`, `verify-failed`, `verify-timeout`, `verify-result`, `eval`, `artifact`, `evidence`, `pull-request`, `auto-merge`, `merge-<state>`, `deploy-<state>`, `metrics`, `false-accept`.

`dev_outcomes` — one row per dev run: `ticket_id`, `run_id`, `ordinal`, the final assistant `text`
(bounded) and `created_at`. The key is `(ticket_id, run_id)`, so a later review/fix run adds a row and
cannot replace the original research conclusion. The report renders these before the host proof.

`approvals` — `approval_id`, `ticket_id`, `question`, `status` (`pending`/`approved`/`rejected`), `created_at`, `decided_at`, `decided_by`, `note`.

`sequences` — a monotonic ticket counter. The next id is higher than every live ticket and every
`deleted` event snapshot, so deleting a ticket never lets a new ticket reuse its id or its stored
`dev_outcomes` rows.

`evidence_artifacts` — per-ticket artifact pointers: `kind`, `path`, `sha256`, `produced_by`,
`build_sha`, `created_at`. Missing files have an empty hash, never invented bytes.

`trust_audit` — manual project trust promotions: `at`, `project`, `trust_level`, `reason`.

`next_steps` — owner-confirmed side runs linked to a ticket: `next_step_id`, `ticket_id`, `kind`
(`integrate|reapply`), `state` (`queued|in-progress|testing|review|done|blocked`), base/source
branch and SHA, follow-up ticket id, integration/review thread ids, verify verdict/attempt/baseline,
proof, test attempts, report/evidence paths, temporary worktree path, result SHA, PR URL,
confirmation and timestamps. These runs never change the parent ticket's status; the parent records
`next-step-*` events and a compact summary (`next_step`, `next_step_available`, `next_step_kind`,
`next_step_reason`) appears in the ticket payload.

Migrations run on open (`MIGRATIONS` in `store.py`); a column is added with `alter table` when missing, so an older database keeps working.

A deleted ticket is removed from `tickets` after the report is written and a `deleted` event stores a
snapshot of the row; its events stay in the append-only history and `GET /api/report/<id>` serves the
file, so deletion is auditable and the evidence outlives the row. If the report cannot be written,
deletion fails closed and keeps the ticket and its outcomes instead of destroying the only copy. `store.update()` edits the
human-owned fields, refuses a `done` ticket, and needs `force` while a stage is working on it.

## State machine

```
backlog  → ready, blocked
ready    → in-progress, backlog, blocked
in-progress → testing, ready, blocked
testing  → review, in-progress, blocked
review   → done, in-progress, blocked
blocked  → ready, backlog
done     → (terminal)
```

`store.move()` refuses anything else. `force=True` is the human override and is recorded as `forced` so the report distinguishes a decision from a transition. The watcher never forces: every stage move it makes is one of the allowed transitions above.

## Stages

### Dev stage

```mermaid
sequenceDiagram
    participant W as watcher
    participant S as store
    participant T as t3 CLI
    W->>S: next_ready()
    W->>S: approval_state() (when the ticket requires it)
    W->>S: claim(id, worker)  %% UPDATE … WHERE status='ready'
    alt ticket carries a thread_id (adopted or continued)
        W->>T: thread send <threadId> - --json
        W->>S: record_event(continued)
    else
        W->>T: thread start <project> - --provider … --model … --json
        T-->>W: {"threadId": …}
        W->>S: attach_thread(id, threadId)
    end
```

The claim is a single conditional `UPDATE`; a second worker gets `rowcount = 0` and reports the current status instead of starting a duplicate thread.

### Sync stage

Every loop starts by reconciling tickets with the threads they point at:

| Thread status | Ticket move |
|---|---|
| `completed`, `idle` | capture the run outcomes, then `testing`; a capture failure stays `in-progress` and is bounded by `retry.maxThreadAttempts` before `blocked` |
| `failed`, `cancelled`, `interrupted` | `blocked` with the thread status in the note |
| `running`, `waiting`, unknown | left alone |

This is what makes adoption work: the agent finishes inside its own thread and the watcher advances
the ticket from that status rather than from a guess.

### Test stage

```mermaid
sequenceDiagram
    participant W as watcher
    participant P as project directory
    participant S as store
    W->>P: sh -c <test_cmd or discovered command>
    P-->>W: exit code + output
    W->>S: attach_proof(id, ok, tail)
    alt exit code 0
        W->>S: move(id, review)
    else
        W->>S: move(id, in-progress) with the failure in the note
    end
```

A ticket without `test_cmd` asks its dev thread for one explicit `TEST COMMAND:` line (adding tests is allowed), then runs that command and judges its exit code. A missing line blocks; prose is never accepted as proof.

### Retry and resume

A failure that a second attempt can plausibly fix goes back into the queue, counted on the ticket:

| Failure | Action | Limit |
|---|---|---|
| `thread start`/`send` raised or returned rc≠0, or its JSON was unusable | `in-progress → ready` with `retry` event | `retry.maxThreadAttempts` |
| Dev thread reported `failed`/`cancelled`/`interrupted`/`rolled_back` | same retry | `retry.maxThreadAttempts` |
| Completed thread had no readable outcome | stays `in-progress`, then `blocked`; never enters testing | `retry.maxThreadAttempts` |
| Test failed (or timed out) | output tail sent into the dev thread, `in-progress`, findings event | `retry.maxTestAttempts` |
| Test command empty | `blocked` (a retry cannot fix a missing command) | — |
| Dev thread failed with a usage limit | `blocked` with `retry_after`; `release_due_retries()` in `step()` returns it to `ready` after the window | `retry.maxQuotaAttempts`, `retry.quotaBackoffMinutes` |
| Dev thread failed with a permanent cause (context overflow, removed model, provider mismatch) | `blocked` with the error message, no retry | — |

When findings are sent, the watcher stores the thread's current `latestRunId` as `dev_run_id`. The sync
stage refuses `completed`/`idle` → `testing` while the thread is still on that run, so the code that just
failed cannot be tested again before the agent has started working. A successful start or a passing test
resets both budgets (`reset_attempts`).

### Verification stage

`review` is where the work is judged before it is pushed. The stage starts a second thread — a fresh
context — and only a `VERDICT: ACCEPT` line lets `release()` run. It is not a new status: `review`
already exits to exactly `done`, `in-progress` or `blocked`.

```mermaid
sequenceDiagram
    participant W as watcher
    participant S as store
    participant G as git
    participant T as t3 CLI
    W->>G: git status --porcelain=v1 -uall ; git diff HEAD ; fingerprint
    W->>T: thread start <project> - --provider … --model … --json
    T-->>W: {"threadId": …, "runId": …}
    W->>S: attach_verifier(threadId, runId, provider, model, baseline)
    Note over S: ticket stays in review, verify_attempt += 1
    W->>T: thread show <reviewer> --json --messages 5
    alt last line is VERDICT: ACCEPT
        W->>S: record_verdict(ACCEPT)
        W->>G: release: branch + commit + push
    else VERDICT: REJECT and attempts left
        W->>T: thread send <dev thread> - (the findings)
        W->>S: record_verdict(REJECT) ; clear_verifier ; move(in-progress)
    else REJECT at max, no verdict, failure or timeout
        W->>S: move(blocked) with the reason in the note
    end
```

What the reviewer gets is built from the repository, not from the dev model's prose: the ticket row,
the recorded `proof`, `git status`, and `git diff HEAD`, capped by `verification.maxDiffBytes`. The
prompt tells it not to edit and to end with exactly one line, `VERDICT: ACCEPT` or `VERDICT: REJECT`.

Enforcement, in the order it happens:

| Check | Source | Consequence |
|---|---|---|
| A verdict exists | `parse_verdict()` | otherwise `blocked`, never a silent accept |
| The verdict is the runner's own line, not prose | one line that consists of the token only, after dropping list markers and markdown emphasis; contradicting lines are refused | prose is never read as a decision; a trailing `Skills:` line does not hide it |
| The verdict belongs to the verified run | reply message `runId` == `verify_run_id`, and `runCount == 1` | a stale or second run blocks the ticket |
| The reply is the reviewer's, not the prompt's | message `role == "assistant"` | a user message carrying the token cannot decide |
| The status is one this code knows | `thread show` → `completed`/`idle`; `failed`/`cancelled`/`interrupted`/`rolled_back` block; anything else blocks with its own note | a future status fails closed with the right reason |
| The project tree did not move during the review | `verify_baseline` fingerprint vs. now | `blocked`, the verdict is not evidence |
| The reviewer finished | `thread show` → `completed`/`idle` | `running` waits, `failed`/`cancelled` blocks |
| The review is inside its budget | `verify_started_at` + `verification.timeoutMinutes` | `blocked` |
| Attempts are bounded | `verify_attempt` vs. `verification.maxAttempts` | `blocked` with the last findings |

The reviewer's model is the owner's choice: by default the ticket's own selection (same harness, same
model, fresh context), or `verification.profile` when a different preset is wanted. `verification.enabled`
false restores the old behaviour: `review` releases directly.

#### Host verification gate (after ACCEPT)

After `VERDICT: ACCEPT` and before `release()`, the watcher runs one host verification pass with
`tickets/verify_gate.py`. It uses the ticket's repo-owned `test_cmd` (empty or auto-discovered
command is BLOCKED, never PASS), computes the tree fingerprint (HEAD, status names,
`git diff --binary HEAD` and SHA-256 of untracked file content; any git/read failure returns "")
before and after the command, and records one outcome with source `host`,
command, exit code, duration, output tail and the reviewer baseline:

| Outcome | Condition | Watcher action |
|---|---|---|
| `PASS` | exit 0, fingerprints equal to the reviewer baseline before and after | record `PASS (host)` and let `release()` run; auto-merge policy requires source `host` and result baseline == `verify_baseline` |
| `FAIL` | non-zero exit on the unchanged reviewed tree | record `FAIL (host)`, increment dedicated `verify_gate_attempts`; below `retry.maxTestAttempts` send the sanitized tail to the dev thread, clear stale reviewer/result state and move `in-progress`; at the budget block with report/evidence. The counter survives test/thread resets and resets only on host PASS or return to ready/backlog |
| `BLOCKED` | missing/auto-discovered command, missing reviewer ACCEPT/run/baseline, tree changed before or during the command, timeout or launch error | record `BLOCKED (host)` and block with report/evidence; never `PASS` |

An already recorded host `PASS` is reused only while the reviewed tree still matches the recorded
baseline; otherwise the gate runs again and blocks on a moved tree. Manual `verify-result` records
source `manual` (baseline empty, command/exit/duration empty/`-1`) and is never enough for auto-merge;
`verification.enabled=false` also makes any stale host PASS ineligible. `record_host_verification()`
rejects PASS with a non-zero exit or missing command, actual exit/duration, repo-owned command,
reviewer run anchor or matching baseline.
New reviewer starts, `clear_verifier`, claims and moves to `backlog|ready|in-progress|testing` clear
the current result and reviewer verdict while events keep the old `verify-result`/`verify-accept`
history. `verify_result_output` and `verify_result_baseline` stay internal; reports and the evidence
manifest expose them with the source/provenance.

A read-only runtime mode does not exist in T3 0.1.9, so "the reviewer cannot write" is enforced by the
fingerprint check rather than by a sandbox; see `docs/readonly-verifier.md` for the measurements.

### Release stage

```mermaid
sequenceDiagram
    participant W as watcher
    participant G as git
    participant S as store
    W->>S: proof must start with [PASS]
    W->>G: remote get-url origin (fail loudly when absent)
    W->>G: checkout -b ticket/T-xxxx-<slug>
    W->>G: add -A && commit
    W->>G: push -u origin <branch>
    W->>G: verify HEAD == start_sha; explicit paths only
    W->>S: set_branch + write_pr_body
    opt pullRequest.enabled
        W->>S: gh pr create → pull_request_url/number
    end
    opt autoMerge.enabled
        W->>S: policy decision (risk × trust × evidence)
        W->>S: eligible? gh pr merge --auto : skipped
    end
    W->>S: write evidence manifest + metrics event
    W->>S: move(id, done) → report + evidence manifest written
```

The base branch is never pushed. A clean-tree claim gate blocks a ticket before claiming when the
target git workspace has uncommitted changes; it never auto-resets user work. Auto-merge requires the
host-anchored verification PASS described above; a manual CLI result is never accepted. A blocked move also
writes the report and evidence manifest so failures remain inspectable. The release branch starts
from the recorded `start_sha`; committed changed files are the ticket's own delta, not earlier
branch commits. Reviewer transport failures are retried only within `verification.maxInfraAttempts`
and are reported separately from a REJECT verdict. `compare_url()` turns an HTTPS or SSH remote into a
`…/compare/<base>...<branch>?expand=1` link; a local path yields no link. PR and auto-merge are
opt-in (`release.pullRequest.enabled`, `release.autoMerge.enabled`); high-risk and protected paths
never auto-merge. See `docs/adr-001-risk-trust-v1.md`.

### Merge observation and opt-in deploy stage

Once a ticket is `done` with a PR URL, maintenance in the watcher polls GitHub and then evaluates
deploy in the same step, before active dev/test/review work:

```mermaid
sequenceDiagram
    participant W as watcher
    participant G as GitHub (gh pr view)
    participant S as store
    participant D as project deploy commands
    W->>G: view PR (state, mergeCommit, mergeable, checks)
    alt pending
        W->>S: merge_state=pending, attempts++, errors=0
    else merged / closed / conflict / checks_failed / blocked
        W->>S: terminal merge_state + commit/timestamps/checks
        opt conflict or checks_failed with dev thread
            W->>S: bounded feedback message into dev thread
        end
    end
    opt deploy.enabled and merge_state=merged
        W->>W: gate: risk != high, trust>=minTrust, repo test, proof, host PASS, reviewer ACCEPT, no forced/approval, eval, commands
        alt refused
            W->>S: deploy_state=blocked with every reason
        else allowed
            W->>S: deploy_state=running
            W->>D: deployCmd → verifyCmd (fail → optional rollbackCmd)
            W->>S: deploy_state=deployed|rolled_back|failed + exit/output/detail
        end
    end
```

Polling is bounded by `release.mergePoll.maxAttempts`/`timeoutMinutes` and consecutive
`maxErrors`; a merge request is never read as a merge. Failed checks/conflict stay `done` and send the
failure detail to the dev thread; closed is recorded without feedback. Terminal merge states are never
polled again. Deploy is off by default (`deploy.enabled=false`), refuses high risk/protected paths,
requires host-source `PASS` anchored to the reviewed tree plus reviewer `ACCEPT` anchored to run/tree
(and eval when relevant), and records command/output/exit in the evidence manifest and report while the
public API hides command/output. A `running` deploy found on restart becomes `failed` with an explicit
"not retried automatically" detail. Merge and deploy observations are stored in ticket columns and
additive report/evidence blocks, not in a new table.

### Next step stage

`done` tickets are intentionally terminal in the ticket state machine. An owner can still ask the
watcher to perform a real follow-up through the side table:

```mermaid
flowchart LR
    D[done ticket] --> R{real branch state}
    R -->|stacked / old / diverged| RA[reapply]
    R -->|single ticket commit ahead| IN[integrate]
    RA --> C[confirm in dialog] --> F[linked T-xxxx ready]
    F --> P[normal dev → test → review → release]
    IN --> W[clean temp worktree] --> A[integration agent]
    A --> T[host test_cmd] --> V[independent reviewer]
    V -->|ACCEPT + base SHA still matches| M[PR/auto-merge path or confirmed direct base push]
    V -->|failure / moved base / missing verdict| B[blocked with report + evidence; base untouched]
```

- Candidate computation (`tickets/next_step.py`) reads the real ticket row, report/evidence paths,
  clean workspace, configured remote, base branch/head and recorded branch/commit. It returns
  `integrate` only when the base is an ancestor of a single ticket commit matching `commit_sha`; a
  stacked/old/diverged branch becomes `reapply`; an already integrated branch returns no candidate.
  With PR/auto-merge off and `nextStep.directBasePush=false`, a clean branch reports why it cannot
  integrate instead of offering a dead action.
- Confirmation (`POST /api/tickets/<id>/next-steps`, token/rate-limited) revalidates and inserts a
  `queued` row; no long work runs in HTTP. The watcher only dequeues when no ticket stage is active,
  and only one active next step per ticket is allowed.
- `reapply` creates one linked follow-up ticket in `ready` with copied project/test/profile/risk/
  trust fields and a body built from the parent's real description, report/evidence paths, source
  branch/SHA and clean base SHA; the normal watcher pipeline handles the rest.
- `integrate` creates a clean temporary worktree under `<state>/next-step-worktrees/`, starts an
  T3 agent thread, runs the host test command, then an independent verifier anchored to the worktree
  diff/fingerprint. Failures, conflict, moved base, missing verdict or exhausted retry budgets write
  report/evidence and block with the base untouched and the worktree preserved. Success finalizes
  through configured PR/auto-merge or, only when enabled and typed-confirmed, a direct base push
  with the base SHA still equal to the recorded start; no force-push. Temporary worktrees are removed
  only after evidence paths are persisted.
- Artifacts: `T-xxxx.next-step-N.md` and `T-xxxx.next-step-N.json` in the reports/evidence
  directories. The `evidence-<stamp>/` backup family carries structured manifests alongside reports,
  attachments and audit.

## How the harness and model are chosen

```
ticket.provider + ticket.model      validated against ~/.t3/caches/<instanceId>.json
        ↓ if empty
ticket.model_profile (a preset)     from ~/.config/t3-workflow/config.json
        ↓ if empty
config.defaults.profile
```

The catalogue is T3's own provider cache: the same file the T3 UI reads, refreshed by the server
(`checkedAt`). A disabled harness or an unknown model is rejected when the ticket is created, so a
ticket cannot carry a choice that would fail later in the watcher.

Model options (`thinking`, `variant`, `effort`) are reported by the catalogue but **not applied**:
`t3 thread start` accepts `--provider` and `--model` only. The thread therefore uses the project's
default options. Applying per-ticket options would need a CLI flag that does not exist today.

## Concurrency and ordering

- `step()` drains `review` (reviewer verdict, then host verification gate, then release), then `testing`, then `ready`; a waiting test never competes with a new thread.
- `watcher.maxConcurrent` counts `in-progress` tickets; above the limit the stage returns "waiting" and does nothing.
- `limits.maxInProgressMinutes` sweeps stale `in-progress` tickets to `blocked` at the start of each step.
- The bridge and the board share the same store file; SQLite's locking handles it, and the claim is the only place that needs atomicity.

## Failure behaviour

| Failure | Result |
|---|---|
| T3 CLI missing or failing | ticket moves to `blocked` with the exit code and output |
| Output of `thread start` is not JSON | ticket moves to `blocked`, no thread recorded |
| Test command missing or timing out | proof records it, ticket returns to `in-progress` |
| No git remote | release raises; the ticket stays in `review` |
| Non-passing proof | release raises; only a human override moves it |
| Reviewer rejects | findings go into the dev thread, one attempt is spent, the ticket returns to `in-progress` |
| No verdict, reviewer failed, timed out, or the tree changed | ticket moves to `blocked`; nothing is accepted silently |
| Unit crash | systemd restarts it (`Restart=on-failure`) and `OnFailure=` sends one Telegram alert |

## Ownership and deletion

T3 owns projects and threads; this repository owns tickets, events and reports. There is no
foreign key between the two, and neither side deletes the other:

| You delete | Ticket store | T3 |
|---|---|---|
| a thread in T3 | the ticket stays, with its report and history | gone |
| a project in T3 | the ticket stays; the card shows **project missing** | gone |
| a ticket on the board / CLI | row removed after a `deleted` event snapshot; report file kept | threads untouched |
| a report file by hand | the ticket stays, `GET /api/report/<id>` fails | untouched |

The mirroring is therefore deliberately one-way and non-destructive. When T3 loses a thread that a
ticket points at, the watcher detects the CLI's "no longer available" answer and blocks the ticket with
that reason instead of waiting for its budget; when T3 loses a project, `GET /api/tickets` marks the
ticket `project_missing`. The board reflects reality; it never erases evidence because a thread was
deleted elsewhere. Deleting a ticket never deletes a thread: a thread is work history in T3, and the
`deleted` event plus the report are the ticket's own record.

## Why no daemon on the T3 side

The target of this tooling is the operator's machine, not a fleet. Every T3 interaction is a one-shot CLI call or a database read, which keeps the system readable and means a dead service never leaves a half-written state in T3: the worst case is a ticket that stays where it was.
