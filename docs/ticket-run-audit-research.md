# Ticket-run audit: T-0013 / T-0014 (BoxBox)

Read-only audit, 2026-12-19. Sources: `~/.local/state/t3-workflow/{tickets.sqlite,reports,evidence}` (SQLite `mode=ro`), `~/.t3/userdata/statev2.sqlite` (read-only), `boxbox-replay` git, and live board `GET /api/report/T-0013`.

## 1. Root causes (with evidence)

- **Shared dirty working tree.** T-0013 `[PASS]` at 16:01:36, blocked 16:05:38; T-0014 claimed 16:07:38 in the same checkout (`events` 206–211). T3's T-0013 review prompt records **11 dirty files** (`analysis.py`, `api/main.py`, `data_loader.py`, `tests/test_analysis.py`, `tests/test_api.py`, `docs/V5_PLAN.md`, `docs/V5_SECURITY_AUDIT.md`, state docs, two TSX files); T-0014's review prompt records **18 dirty files** combining both tickets. Nothing cleaned T-0013's workspace on block or before T-0014. Reviewer runs in the project folder by design (`watcher.py:873-877`, `docs/autonomy.md:24`); `release()` accepts any dirty tree (`watcher.py:581-597`).
- **Branch from current HEAD, not base.** `watcher.py:599-606` creates `ticket/t-0014-…` from current HEAD, which was T-0002's branch tip `be3314e`, so `ba9c656` is stacked on T-0002.
- **Blanket `git add -A`.** `watcher.py:608` stages everything and `:620` commits it. `ba9c656` therefore contains T-0013's 7 DATA-01 files (`analysis.py`, `api/main.py`, `tests/test_analysis.py`, `tests/test_api.py`, `docs/V5_PLAN.md`, two TSX files) alongside SEC-12 work. T-0014's Result claim "Implemented SEC-12 on the current branch without touching unrelated work" (`T-0014.md:41`) is false.
- **Conflated attribution.** `watcher.py:631` calls `git_change_set(path, "HEAD", "main")`, which runs `git diff main...HEAD` (`tickets/outcomes.py:114-137`). Report says **22 files / 1895 insertions** (`T-0014.md:13`), but commit `ba9c656` changes **18 files / 570 insertions**; the extra 4 are T-0002's `be3314e` (`SECURITY.md`, `docs/V5_RESEARCH.md`, `scripts/test.sh`, `DriverDetails.tsx`). The compare URL (`main...ticket/t-0014`) would bring all of T-0002 into a merge.
- **Reviewer infra failure treated as failed verdict.** T-0013's review thread `mcp:cce6d9d0…` run 1 has one T3 error turn item: `failure.class="provider_error"`, `"Request timed out.: Connect Timeout Error (attempted address: opencode.ai:443, timeout: 10000ms) (UND_ERR_CONNECT_TIMEOUT)"`, retry 3/3, no assistant reply/verdict. `watcher.py:947-950` records generic `verify_verdict="FAILED"`, note `"review thread status: failed"`, and blocks immediately; it never calls `thread_failure()` (`watcher.py:251-295`) which already reads this cause, and `maxAttempts` retry applies only to REJECT (`watcher.py:990`), not infra failure.
- **No blocked report/evidence.** `store.move()` writes a report only on `done` (`tickets/store.py:537-538`) and `write_manifest()` runs only in release (`watcher.py:594,669`). T-0013 has `report_path=""`, `evidence_path=""`, no `reports/T-0013.*` and no `evidence/T-0013.json`.
- **Risk contradiction.** Report header and PR body use static `ticket.risk_tier` = `medium` (`tickets/store.py:1294,641`), while the manifest uses `policy.effective_risk()` = `high`, reason "protected path .env.example matches **/.env*" (`tickets/evidence.py:89-90`, `tickets/policy.py:25-37,187-200`). The report renders `high / T0` (`T-0014.md:181`) but never `risk_reasons` (`tickets/store.py:1463-1483`).
- **Raw ANSI test output.** `store.attach_proof()` stores raw output, truncated at 4000 chars (`tickets/store.py:717-720`); Markdown, HTML and PR body render it verbatim (`tickets/store.py:1461-1462,628-658`), including ESC sequences and vitest "Isolate … faster" tips, with no strip/compaction.
- **`verify_result` never auto-recorded.** Nothing in `watcher.py` calls `set_verification_result()` (only `tickets/cli.py:322`); release only refuses `FAIL`/`BLOCKED`, so empty passes (`watcher.py:570-574`). Report honestly says `Verification result: not recorded` (`T-0014.md:185`).

## 2. Report quality, trust, T-0013 inspectability

Misleading/hard to read: `T-0014.md:13` 22-file headline vs 18-file commit; `:41` "without touching unrelated work"; `:7` `Risk tier: medium` vs `:181` `high / T0`; `:185` "not recorded" beside Test PASS and Reviewer ACCEPT; raw ANSI block; manifest `ticket.status="review"` (written before `done`); reviewer at `:213` says "The diff also carries V5-DATA1 work … unrelated to SEC-12 … should be kept with their own ticket" yet returns ACCEPT.

Trustworthy: `[PASS]` with 125 pytest + 109 vitest counts, commit SHA `ba9c656`, reviewer ACCEPT anchored to run/tree fingerprint, manifest effective risk/reason, host event history. Do not trust Result prose as scope evidence; `ruff`/`git diff --check` claims are unhosted.

T-0013 is inspectable only live: `GET /api/report/T-0013` renders dynamically from the ticket row (`board/server.py:1087-1089`) with Result run 2, proof, `FAILED` review, history, and Deliverables "No release change set was recorded for this ticket." It is **not persisted**; no report/manifest/commit/diff exists for T-0013, and its code can only be recovered from T-0014's commit.

## 3. Future process/design

**t3-workflow (P0):**
1. Isolate each ticket: clean worktree/branch created from a recorded base SHA before dev; claim refuses a non-empty shared project tree; blocked tickets preserve their diff as a patch and workspace is cleaned, never auto-reset unowned edits.
2. Commit ticket work before review and run the reviewer in a worktree at that commit (`docs/independent-verification.md:452-472`, `docs/readonly-verifier.md` G2). Verify branch base/start SHA at release; stop `git add -A` (`watcher.py:608`); fail on unrelated dirty paths.
3. Record per-ticket change set from the release commit (`git diff-tree`/parent..HEAD), separate from `base...HEAD`; fix `git_change_set` conflation (`tickets/outcomes.py:114-137`).
4. Write report + evidence manifest on every terminal status, including blocked; record full failure cause via `thread_failure()`.
5. Split reviewer infra/transport failure from `REJECT`/`FAILED` verdict; bounded retry per `retry`/`verification.maxAttempts` budget, blocking with the provider error only when exhausted.
6. Report effective risk + reasons in header/PR; strip ANSI and compact test output (pass/fail summary + tail; full log as SHA-256 artifact); require an explicit `verify_result` before done/release and render it separately from reviewer verdict.

**boxbox docs/tasks:** remove ticket instructions "currently checked out at ticket/t-0002… clean; work on current HEAD, do not reset or switch away" (false and anti-isolation), scope each ticket to its base branch/SHA, fix `docs/V5_SECURITY_AUDIT.md:314` 121-vs-125 count, and mark V5-DATA1 not done on main. Rerun T-0013/T-0014 from clean bases.

## 4. "Solid setup" verdict

Not yet. The harness has real strengths (exit-code test gate, anchored verdict/fingerprint, evidence manifest, event history), but shared workspace + blanket commit destroys single-ticket attribution, blocked failures hide their cause and evidence, and the report contradicts its own risk/verification facts. T-0014 is a contaminated isolation artifact, not pilot evidence of a solid setup.

Priority/backlog: **P0** file tickets for worktree/base-SHA isolation, release attribution/no `add -A`, blocked report+manifest and reviewer-infra classification/retry; quarantine T-0014's branch/push. **P1** report honesty: effective risk + reasons, ANSI/compact output, required verify result. **P2** regression tests (dirty-tree refusal, base equality, blocked report, ANSI bytes, risk reason) and clean-base rerun before any external pilot claim.
