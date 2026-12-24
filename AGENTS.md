# AGENTS.md — t3-workflow

Rules for coding agents working in this repository. `README.md` explains usage,
`docs/` holds the architecture, HTTP API and operations runbook, and `RESEARCH.md`
records the design and the measured facts behind it. When behaviour changes, update the
document that owns it in the same commit: usage → `README.md`, endpoints → `docs/api.md`,
schema or state machine → `docs/architecture.md`, procedures → `docs/operations.md`.

## Read before changing behaviour

- `RESEARCH.md` §3–§6 for the lifecycle and what each stage is allowed to do.
- `tickets/store.py` for the state machine (`TRANSITIONS`) and the atomic claim.
- `watcher.py` for the dev, test and release stages, and `board/server.py` for the HTTP surface.
- `docs/architecture.md` for the data model and the sequences; `docs/api.md` for every endpoint.

## Invariants

1. **Status changes go through the store.** `move()` validates transitions; `force=True`
   is the human override and is recorded as a `forced` event, never silently.
2. **One ticket, one thread.** A ticket is claimed with a single conditional `UPDATE`;
   claim failures are expected and must be reported, not swallowed.
3. **The model profile comes from config.** A ticket names a profile; an unknown profile
   is rejected at creation and blocks the watcher. Never invent a provider or model.
4. **Approvals are one-shot.** `decide_approval()` refuses a second decision; the first
   answer wins across all channels.
5. **Test stage decides from exit codes**, not from prose. No output, no advance.
   A ticket claims only a clean git workspace; `start_sha` is recorded and release refuses if HEAD
   moved. The release commit contains only the ticket's own delta, never a previous blocked ticket's
   dirty files. A dirty workspace blocks the next claim instead of being auto-reset.
6. **Reports are evidence.** Do not hand-edit `~/.local/state/t3-workflow/reports/`;
   regenerate them from the ticket. A deleted ticket keeps its report file and a `deleted` event
   with a row snapshot; deletion never destroys evidence.
7. **Release pushes only a ticket branch.** The base branch is never pushed, and a ticket
   without a `[PASS]` proof is refused.
8. **Board writes need the token.** Every mutating `POST` passes through `X-Board-Token`, and so does
   `GET /api/fs`, which lists filenames from this machine, both attachment routes, and every
   `/api/brain/*` route, because note bodies and uploaded files are private. The two read-only `POST`
   aliases, `POST /healthz` and `POST /api/catalog`, are tokenless and write nothing. The rest of `GET`
   is open to the tailnet, which is the real boundary.
9. **T3 stays the owner of projects and threads.** Read `statev2.sqlite` read-only; create
   projects through `t3 project add` and remove them through `t3 project remove --force` (which
   deletes their threads), never by writing the database.
10. **Review before release.** `review` releases only on a `VERDICT: ACCEPT` line from the review
    thread. A rejection sends its findings into the dev thread; a missing verdict, a failed reviewer
    or a tree that changed during the review blocks the ticket — prose is never read as approval.
11. **Second Brain is a read-only proxy.** The board calls the brain CLI with an argument vector and
    `shell=False`, caches list/graph for 10 seconds, and never writes to `~/brain` or parses wikilinks
    itself. Every `/api/brain/*` route needs the token, and a note path is rejected for traversal,
    non-`.md` suffixes and symlink components before the CLI runs.
12. **Every response carries the security headers, and tokens are compared in constant time.** Do not
    remove the CSP, frame denial or `nosniff` to make a convenience feature fit; tighten them instead.
13. **Retries are bounded and only for transient failures.** A crashed `t3` call, a dead thread or a
    failing test goes back into the loop (findings into the dev thread) until `retry.maxThreadAttempts`
    / `retry.maxTestAttempts` is spent, then blocks. A usage limit schedules one bounded backoff
    (`retry.maxQuotaAttempts`, `retry.quotaBackoffMinutes`). A missing test command uses one bounded automatic-discovery request
    (the dev thread returns a `TEST COMMAND:` line); an unknown model, a missing remote and a review
    rejection never retry blindly.

14. **Risk × trust gates auto-merge, never auto-deploy.** High-risk/protected paths never auto-merge;
    low requires T2+, medium T3+; `release.autoMerge.enabled` is off by default. The gate also
    requires a repo-owned `test_cmd` (never auto-discovery), `[PASS]` proof, a recorded release
    commit/change set, host-sourced verification result `PASS` anchored to the reviewed tree,
    reviewer `VERDICT: ACCEPT` anchored to a run/tree, and eval PASS for skill/rule/feature-map
    changes. Auto-merge is requested through GitHub's own auto-merge (`gh pr merge --auto`), never a
    direct base push or local merge. There is no deploy step.
15. **Evidence is structured and honest.** The manifest records commit/files, proof, verification,
    reviewer, eval and artifact paths/hashes; missing artifacts get no hash, and prose agent stays
    in Result. Never hand-edit reports/evidence or claim a 10/10 eval is certification.
16. **Verification has three honest verdicts, recorded by the host gate.** After reviewer
    `VERDICT: ACCEPT` and before release, the watcher runs the repo-owned `test_cmd` once on the
    reviewed tree and records source `host`: `PASS` only for exit 0 with unchanged before/after
    tree fingerprints, `FAIL` for non-zero exit (bounced to dev within `retry.maxTestAttempts`),
    and `BLOCKED` for missing/auto-discovered commands, missing reviewer/anchor, changed tree,
    timeout or launch error. `BLOCKED` never counts as PASS; release refuses `FAIL`/`BLOCKED`.
    `FAIL` uses a dedicated gate budget limited by `retry.maxTestAttempts` (not erased by a
    passing test or thread sync); `verification.enabled=false` makes stale host PASS ineligible
    for auto-merge. The reviewer ACCEPT/REJECT verdict stays separate. Manual `tickets/cli.py
    verify-result` records source `manual` and is never enough for auto-merge; rework clears stale
    result and reviewer state.
17. **Blocked tickets keep their evidence.** A blocked move writes the report and evidence manifest;
    reviewer infrastructure failures preserve the sanitized T3 failure class/message and retry only
    within `verification.maxInfraAttempts`; they are never a code ACCEPT or PASS.

## Environment

- Tests: `make test` (bridge suite + tickets/board/watcher suite). Keep them hermetic:
  no network, no real Telegram, no real T3 calls, and `T3_REPORTS_DIR` pointed at a temp dir;
  tests that write evidence also set `T3_EVIDENCE_DIR` (or inherit the reports sibling).
- Python 3.12, standard library only. Do not add Python dependencies. The only browser dependency is
  the vendored MIT Cytoscape.js 3.35.0; no runtime CDN and no build step.
- The board binds the Tailscale interface; do not change it to `0.0.0.0`.
- `make check` compiles every module and runs both suites; it is what CI runs.
- Documentation is written in English. Quoted API messages stay verbatim even when the
  service returns them in another language.

## Git

- Conventional commits, one logical change per commit.
- **Pushes are automatic, on a branch.** The release stage pushes `ticket/T-xxxx-…`
  to `origin` and then finishes the ticket. It never pushes the base branch, and a
  repo without a remote makes release fail loudly instead of silently skipping.
