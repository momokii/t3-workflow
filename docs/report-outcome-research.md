# The report–outcome gap on T-0001 / T-0002

Read-only investigation, measured 2026-12-05 against the live state. Sources: `tickets.sqlite`
opened with `mode=ro`, the two report files, both project checkouts, `t3 thread show --json`, and the
code that writes and renders reports. No code or state was changed.

## 1. Current behaviour

### 1.1 The two rows

| ticket | project | branch / compare URL | verdict | report |
|---|---|---|---|---|
| T-0001 | cve-injector | `ticket/t-0001-v5-features-research` · `github.com/momokii/kevelry/compare/main...ticket/t-0001-…` | ACCEPT (attempt 2) | 12,126 chars |
| T-0002 | boxbox-replay | `ticket/t-0002-v5-features-research` · `github.com/momokii/boxbox-replay/compare/main...ticket/t-0002-…` | ACCEPT (first attempt) | 14,751 chars |

Both rows are `done`, both have `pr_url` and `pr_body_path` set, and both `note` columns hold only
`release: pushed ticket/… to origin` (read-only query of `tickets`). No column holds the work summary,
a file list, a commit SHA or a diff.

### 1.2 What the report files contain

Measured by section boundary (`## ` headings) in `~/.local/state/t3-workflow/reports/T-000*.md`:

| section | T-0001 | T-0002 | author |
|---|---|---|---|
| header facts | 518 | 295 | ticket row |
| Test command | 58 | 48 | ticket row |
| Description | 832 | 832 | the human request |
| Evidence and notes | 707 | 3,477 | `note` + `proof` (host) |
| Independent review | 3,173 | 6,295 | the reviewer model |
| History | 6,838 | 3,804 | event table |

Zero characters come from the thread that did the work. The "Evidence and notes" body is the release
line plus the test output; neither ticket ever wrote a dev-stage note, and `move()` overwrites `note`
on every transition (`tickets/store.py:407-412`), so the last transition always wins. History is a
transition log (moved/proof/verify), not a description of the work.

### 1.3 What is missing, concretely

- **No branch/PR/commit.** `report_facts()` builds six base facts plus Thread/Attachments and reads
  only `status, project, model_profile, priority, created_at, updated_at, thread_id, attachments`
  (`tickets/store.py:822-836`). `branch` and `pr_url` are stored (`tickets/store.py:697-703`) but
  neither renderer reads them. In T-0001.md the branch appears once, as an incidental History event
  detail (`T-0001.md:130`); the compare URL appears nowhere.
- **No outcome.** The only narrative field is `note` (`tickets/store.py:890, 958`), which is the
  release line.
- **No file list.** Measured against the branches: T-0001 changes 16 files (+792/−56), T-0002 changes
  17 (+1,370/−72). The report names 11 and 14 of them respectively, all inside reviewer prose; five
  (T-0001) and three (T-0002) are absent entirely. None is a link: the standalone HTML has only the
  six table-of-contents anchors. Research deliverables are reduced to objects of the reviewer's
  critique (`T-0001.md:61`, `T-0002.md:86-106`), not listed as outputs.
- **No thread link.** `report()` accepts `t3_link` (`tickets/store.py:873, 881-882`) but no caller
  passes it, so T3's `thread.link` is discarded; the report shows only the opaque `mcp:…` id.
- **Attachments are inert.** T-0001 lists two absolute input paths in the Summary `<dl>`
  (`tickets/store.py:834-835`). The board has a token-guarded reader at `/api/attachments?path=`
  (`board/server.py:905-910`) and even computes `attachments_openable` (`board/server.py:997-999`),
  but the report renders plain text, not links.
- **A dead parameter with the same gap.** `write_pr_body()` promises "what changed, the test evidence,
  and the link" (`tickets/store.py:490`) yet writes no change set and never uses its `remote_url`
  argument (`tickets/store.py:489-527`). Nothing links `pr_body_path` from the report.

### 1.4 The render path

Board dialog (`board/static/index.html:847-856`) → `GET /api/report/<id>?format=json`
(`board/server.py:1029-1033`) → `report_sections()` (`tickets/store.py:930-995`). The six sections
are Summary, Test command, What was asked, Evidence, Independent review, History. Markdown
(`tickets/store.py:873-903`) and HTML (`tickets/store.py:997-1031`) are two renderings of the same
list; a new fact must be added to both or to the shared list.

## 2. Root cause

The final report is a projection of the `tickets` row and the `events` table. The two things a reader
needs — what the agent concluded, and what changed — are written to neither.

1. **The dev thread's final message is never read.** `sync_threads()` calls
   `thread_show(..., messages=1)` and consumes only `thread.status` / `latestRunId`
   (`watcher.py:147, 156-165`); `send_dev_text()` does the same (`watcher.py:355`). The only dev-thread
   text ever parsed is the `TEST COMMAND:` line during discovery (`watcher.py:966-976, 973-974`).
   `verifier_reply()`, which correctly selects the last assistant message of a given run
   (`watcher.py:709-731`), is used only for the reviewer (`watcher.py:867-868`).
2. **Release never records the change set.** `release()` runs `git add -A`, commits, pushes, then
   stores only branch and compare URL (`watcher.py:532-556`). There is no `rev-parse`, no
   `diff --stat`, no `show --name-status`. The reviewer prompt does compute `git status` and
   `git diff HEAD` (`watcher.py:757-759, 603-639`), but that text is sent and discarded, not stored.
3. **The prior fix was documentation-only.** Commit `fb3375f docs: explain the final report and its
   review section` added `docs/report-structure.md` and rewrote only the HTML lead paragraph in
   `store.py`; it added no capture. The spec encodes the same limit: `report-structure.md:21` lists the
   same Summary facts and `:24` defines Evidence as the host note. That is why the docs now
   call the report the "whole final record" (`docs/usage.md:62-63, 302-305`;
   `docs/report-structure.md:4-5`) while it still lacks the outcome.
4. **The documented backfill path does not write the report.** `docs/report-structure.md:51-52` says to
   regenerate with `tickets/cli.py report T-xxxx`; that command only prints to stdout or `--out` and
   never updates `report_path` or the `.html` page (`tickets/cli.py:261-268`).

Measured source material that was dropped: T-0001 run 1 final assistant message is 9,891 chars and
contains `## Ringkasan`, the audit table, and the v5 recommendation; run 6 adds 2,862 chars of review
fixes. T-0002 run 1 is 7,007 chars (audit table `SEC-01…DATA-01`, v5 recommendation); run 3 adds 751
chars. `grep -c 'Ringkasan'` and `grep -c 'SEC-01'` are 0 in both reports.

## 3. Research vs code tickets

- A code ticket has a substitute signal: the reviewer read the same tree and its findings cite files,
  and the test proof is meaningful. The report still cannot navigate to the branch, but the artifact
  is code and the proof is behavioural.
- A research ticket's artifact is prose on the branch: T-0001 adds `docs/research/V5_SCOPE.md`
  (228 lines); T-0002 adds `docs/V5_RESEARCH.md` (230), `docs/V5_PLAN.md` (339) and
  `docs/V5_SECURITY_AUDIT.md` (307). The test command proves nothing about them (T-0002's proof is
  116 pytest + 109 vitest, unrelated to the research). The conclusion is only in the dropped message,
  and the report's review section reads as a critique of work it never presents.
- Degenerate case: research output that lives only in the thread with no file change makes release
  store "nothing to push", so there is no branch, no file and no summary — the report becomes the
  request, a test result and a verdict.

## 4. Candidate changes

| change | seam | trade-off |
|---|---|---|
| Render stored facts: Branch, compare/PR link, T3 `thread.link` | `report_facts()` (`store.py:822`) + `report(t3_link=…)`; pass the link where `thread show` is already read | No schema change and fixes navigation now; still no files or outcome; `pr_url` is empty for non-HTTP remotes (`tests/test_release.py:85-101`) |
| Capture the dev outcome at `in-progress → testing` | `sync_threads()` (`watcher.py:147`), reuse `verifier_reply()`; new `outcome` column (`MIGRATIONS`, `store.py:86-111`) + `outcome` event; render as a labelled "agent's own summary" section before Evidence | Agent text is not evidence (invariant 6) and can be wrong: T-0001 claimed 1,267 tests, the reviewer corrected to 1,274; cap like `proof` (4,000) / `findings` (8,000) (`store.py:569, 680`). Capturing only the last dev turn loses the deliverable once a rejection adds a fix turn — store per-turn outcomes and render the last, with earlier ones in History |
| Capture the change set at release | `release()` (`watcher.py:532-556`): `git diff --name-status HEAD`, `--stat`, `rev-parse HEAD`; new `changed_files`/`commit_sha`; render "What changed" with counts + branch link | New columns + migration; `git add -A` makes the list honest but may include unrelated dirty files; truncate large diffs; a "nothing to push" release must still record an explicit empty result |
| Backfill T-0001/T-0002 | a CLI that reads the thread read-only, writes `outcome`, then `write_report()`; record a `backfilled` event | Depends on T3 retention and a live thread (T-0001's first thread was already deleted, `T-0001.md:92`); rewrites evidence Telegram already delivered (`bridge/t3_bridge.py:691-696`); the CLI must be fixed to write the canonical markdown + HTML first. Append a section/event rather than silently regenerating |
| Align the PR body | `write_pr_body()` (`store.py:489-527`): use `remote_url`, include the same change set | Same data seam as the report; otherwise two artifacts disagree |

## 5. Acceptance / verification

- `make test` (bridge + tickets/board/watcher) and `make check` — the repo's own gate.
- `tests/test_flow.py`: extend the fake `thread show` payload (today it returns only
  `{"thread":{"status":"completed"}}`, `tests/test_flow.py:257-258`) with `messages[]` carrying
  `role`/`runId`; run `sync_threads`; assert `outcome`, the event, and that `report()` /
  `report_sections()` contain the escaped text.
- `tests/test_release.py`: after release in its temp repo, assert `changed_files`/`commit_sha` and a
  "changes" section with branch + compare URL; extend `tests/test_board.py:1095-1101` for the new
  section id and escaping.
- Live read-only check: `t3 thread show mcp:7ac711ab-6217-424d-ad9d-b011a221e8ab --json --messages 20`
  confirms the source text; `python3 tickets/cli.py report T-0001` (after the CLI fix) or
  `curl -s 'http://<tailnet-ip>:8787/api/report/T-0001?format=json'` shows the new section.
- Regression for this note: `grep -c 'Ringkasan\|SEC-01' ~/.local/state/t3-workflow/reports/T-000{1,2}.md`
  is 0 today and should be ≥1 after backfill.

Not testable: the faithfulness of a captured message (agent prose has no exit-code equivalent); T3
retention/retrieval guarantees (a deleted thread is unrecoverable); the merit of the research or the
recommendation (human judgement, model reviewer); real Telegram delivery of a changed page (needs a
bot token; the bridge test can only assert the path); whether a backfilled report equals what a fresh
run would have produced.
