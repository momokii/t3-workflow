# Production readiness: what remains after the hardening pass

Research note, 2026-11-30. Checkout `df9d92a`, clean tree. This is the follow-up question to
`docs/security-hardening-plan.md`: after the nonce CSP, the in-memory rate limits and the attachment
preview, **is “nothing left” a defensible answer?**

Short answer: **for running the board on the owner’s private tailnet, no runtime blocker remains. For
the public repository as a release, no — three release-hygiene items and two durability items are still
material.** The repository is already public and its CI is green; the remaining work is mostly legal,
data-durability and public-release work, not a failing test.

## 1. What was measured

| Check | Evidence | Result |
|---|---|---|
| Working tree | `git status --short` | clean at `df9d92a` |
| Tests | `make check` | 235 tests OK (2 skipped) + 27 bridge tests OK |
| CI | GitHub Actions API, runs for `df9d92a` | `check` completed `success` |
| Board | `/healthz` | `{"status":"ok", ...}` |
| Repository | GitHub API | **public**, `license: null` (measured at `df9d92a`; the MIT license was added later — see §3.1) |
| History | `git log --all --diff-filter=D --name-only` | `HANDOFF.md` and `REVIEW.md` were still reachable in history at `df9d92a`; rewritten 2026-12-03, see §3.2 |
| Hard-coded secrets | history-wide grep for common token shapes | none found in that scoped search (not proof no secret ever existed) |
| Browser tests in repo | `find` for `*e2e*` / `*playwright*` | none; browser checks were manual scripts outside the repo |

The board still uses Python's standard-library server directly: `ThreadingHTTPServer` at
`board/server.py:31` and `board/server.py:1221`. Its documented security posture is a single-user
tailnet control plane (`docs/security.md:58-75`), not an internet-facing service.

## 2. Already closed

These should not be re-opened as “work remaining”:

- Inline scripts use a per-response nonce; `script-src` no longer permits `unsafe-inline`
  (`board/server.py:409-428`, `tests/test_board.py` CSP test).
- Expensive mutations have per-process limits and return `429`
  (`board/server.py:399-400,559-567`); the test covers `200 → 429`.
- Images/text use the in-app preview dialog; PDFs use a tab; HTML cannot render on the board origin
  (`board/static/index.html:2046-2135`, `docs/security.md:46-49`).
- Constant-time token comparison, security headers, attachment containment, brain path validation and
  the review-run anchor are present (`docs/security.md:35-54`; `watcher.py:841-866`).
- CI runs `make check` on push and pull request (`.github/workflows/check.yml:1-16`) and is green.
- The independent-verification run anchor that was a real gap in
  `docs/verification-assumptions.md` §3.1 is now enforced in code; the stale paragraph is a
  **documentation** defect, discussed in §3.9.

## 3. Remaining findings

Priorities are for **public release**, not for the current private tailnet use. “P0” here means “do not
announce a public release without a decision”; it does not mean the running board is broken.

### 3.1 P0 — The repository has no license (resolved: MIT)

> **Resolved.** `LICENSE` now holds the MIT text ("Copyright (c) 2026 Kelana Chandra Helyandika"),
> `README.md` has a `## License` section and `SECURITY.md` is linked, and `tests/test_docs.py` asserts
> the MIT permission text, so `make check` fails if the license is removed. The finding below records the
> state at `df9d92a` and why the decision was needed; the public-release procedure is in
> [public-release.md](public-release.md).

`find` and the GitHub API both show no project license: the API returns `license: null` `[S8]`. The
vendored Cytoscape copy has its own MIT text (`board/static/vendor/cytoscape.LICENSE`), and T3 Code is
MIT `[S9]`, but neither licenses **this repository's** code.

GitHub's documentation states that without a license the default copyright rules apply: others may not
reproduce, distribute or create derivative works `[S4]`. A public repository without a `LICENSE` is
therefore source-available, not open source, even though the install docs invite cloning.

**Smallest action:** the owner chooses a license and commits it with a README license line. MIT is the
smallest option and is compatible with T3 Code and Cytoscape (both MIT); Apache-2.0 is the alternative
if an explicit patent grant matters. This is a legal choice, not an engineering one, so it should not be
picked silently by an agent. No dependency or destructive operation is involved.

### 3.2 P1 — Public history still exposes the old internal handoff and review (resolved: rewritten 2026-12-03)

> **Resolved.** The owner authorized and ran the rewrite on **2026-12-03** with the procedure in
> [public-release.md](public-release.md): `git filter-repo` in a fresh mirror clone, then
> `git push --force --mirror origin`. `origin` now serves `b51c76f` for both `main` and
> `hardening/production-readiness` (the tip was rewritten from `fb6bbd2`), and the tags `v0.1.0` and
> `v0.1.1` were rewritten too — new tag objects, new target commits — because both carried
> `REVIEW.md`. A fresh `git clone` of the public repository, checked at that time, heads `b51c76f`,
> lists both tags, and prints nothing for `git log --all --oneline -- HANDOFF.md REVIEW.md`.
>
> What the rewrite does **not** do: the local T3 checkpoint refs
> (`refs/t3/orchestration-v2/checkpoints/…`) were left in place — the runbook's preferred option, since
> T3 owns them — so this checkout still holds the old objects (**237** refs, **97** trees with
> `HANDOFF.md` and **98** with `REVIEW.md`). Its `refs/tags/*` also still resolve to the pre-rewrite tag
> objects until a forced tag fetch updates them. And nothing here recalls a copy: GitHub can keep
> pre-rewrite objects reachable for a while, and forks, old clones, cached pages and pasted SHAs keep
> their own. This is context/privacy hygiene, not secret removal; rotate the board and Telegram tokens
> if either was ever captured. The measurement below records the state at `df9d92a`.

`HANDOFF.md` and `REVIEW.md` were deleted from `HEAD` but both stayed reachable in the public history.
The first historical copy of `HANDOFF.md` contains real machine details such as `/home/kelanach`, the
tailnet address `100.124.184.116` and ticket ids `T-0001`–`T-0003` (measured with `git show`).
`REVIEW.md` contains the internal review record. The current screenshots under `board/static/shots/`
are public too; audit them for private project names before an announcement.

A scoped history grep found no token-shaped strings, so the immediate secret exposure is not
demonstrated. That is not a guarantee: if the board token or a Telegram token was ever in a terminal
paste captured in history, rotate it. The stronger finding is privacy/context exposure, not a leaked
credential.

**Action taken:** rewrite the public history with `git filter-repo` (or GitHub's documented procedure),
force-push all branches and tags, then tell collaborators to reclone. The rewrite had to cover the tags
`v0.1.0` and `v0.1.1`, and the local T3 checkpoint refs (`refs/t3/orchestration-v2/...`) are a second
copy of the old objects that a filter operation in this checkout does not clean. GitHub's docs warn
that the rewrite is irreversible and that the cleanup ends with `git push --force --mirror origin`
`[S5]`. The backup mirror, bundle and `commit-map` from the executed run are kept under
`~/releases/t3-workflow-backup-<UTC stamp>/`; the evidence list is in
[public-release.md](public-release.md#execution-record).

### 3.3 P1 — Backups omit attachments and the audit log, and live on the same disk

`tickets/cli.py:185-204` backs up the SQLite database and copies `reports/`; it does not copy
`attachments/` or `audit.jsonl`. `docs/operations.md:97-123` documents only the database/reports
restore. `README.md:276-282` lists all four state paths, but the backup section does not claim the other
two are copied.

Consequences:

- restoring a database leaves every ticket's `attachments` paths pointing at files that were not in the
  snapshot (`tickets/store.py:92`, `tickets/store.py:122-153`);
- the audit evidence is lost even though the database and reports survive;
- the whole backup set is under `~/.local/state/t3-workflow/backups/`, so a disk failure loses the
  primary and the backup together.

`tests/test_backup.py` tests only that the database copy is readable and does not touch the source; it
does not test reports, attachments, audit or restore.

**Smallest action:** include `attachments/` and `audit.jsonl` in the snapshot; add a restore test that
checks the attachment paths resolve; add an off-host copy (rsync/scp to another machine or a
Tailscale-reachable host) with a documented retention rule. No Python dependency is needed.

### 3.4 P1 — No public security policy

The repository has no `SECURITY.md`. GitHub's community profile documentation describes a security
policy as the place to tell people how to report vulnerabilities `[S6]`. On a public repository, the
absence pushes reports toward public issues or ad-hoc email.

**Smallest action:** add `SECURITY.md` pointing to GitHub private vulnerability reporting (or an owner
contact) and state that the board is a single-user tailnet tool, not a hosted service. Do not put a
personal address in the repo if the owner does not want it public; a GitHub Security Advisory link is
enough.

### 3.5 P1 (conditional) — Automatic test discovery crosses the agent → host shell boundary

When `test_cmd` is empty, the watcher asks the dev thread for one `TEST COMMAND:` line
(`watcher.py:901-944`), then the host runs that string with `shell=True` in the project directory
(`watcher.py:1015-1018`). The security doc calls this arbitrary shell execution by design and says to
use only trusted projects/agents (`docs/security.md:62-64`).

That is acceptable for the current single-user/trusted-repo setup, but it is a real privilege boundary:
a model or project that is sandboxed inside T3 can choose a command that the host executes outside that
sandbox. The board token already allows the same capability, so it is not an escalation for the token
holder; it is an escalation **from the agent's runtime to the host user**.

**Smallest action (before sharing the board or accepting untrusted projects):** require an explicit
human approval for a newly discovered command, or make automatic discovery opt-in and keep a
host-owned allowlist. Do not treat the current “trusted repos” warning as sufficient for public use.

### 3.6 P2 — The HTTP server is explicitly not a production server

Python 3.12's own documentation says: “`http.server` is not recommended for production. It only
implements basic security checks.” `[S1]` The board uses `ThreadingHTTPServer` `[S2]`, has no TLS and
no explicit request timeout or thread cap. This is mitigated by the tailnet boundary and the token, but
it is a poor fit if the board is ever exposed beyond Tailscale or shared with untrusted tailnet users.

**Smallest action:** keep the documented tailnet-only deployment and, if HTTPS is wanted, front it with
something that terminates TLS rather than exposing the board directly `[S12]`. For defense in depth,
set a handler timeout and cap JSON request bodies; see §3.10. Replacing the stdlib server would add a
dependency and is not required for this single-user design.

### 3.7 P2 — CI has no browser coverage and no least-privilege permissions (partly resolved)

> **Partly resolved.** `.github/workflows/check.yml` now sets `permissions: contents: read` and
> `timeout-minutes: 15`, so the job cannot write to the repository by default. Browser coverage in CI
> stays a recorded ruling: it would add a Node/Playwright stack to a stdlib-only, vendored-browser
> runtime, and the browser smoke is run manually. The measurements below are the state at `df9d92a`.

The workflow runs only `make check` (`.github/workflows/check.yml:15-16`). The recent UI changes (nonce
CSP, modal preview, responsive/report flows) are covered by tests for server contracts, but the browser
scripts used during development are not in the repository. A front-end regression can therefore merge
with all checks green.

The workflow also has no `permissions:` block. GitHub documents `permissions` as the way to restrict
`GITHUB_TOKEN` `[S7]`; for a checkout-and-test job, `contents: read` is enough. The actions are pinned
to moving major tags (`checkout@v4`, `setup-python@v5`) rather than commit SHAs; pinning is a smaller
supply-chain improvement.

**Smallest action:** add a committed browser smoke suite (Playwright or a small CDP harness) covering
the board, Second Brain, report tabs and attachment preview; run it after `make check` on pushes to
`main` only if runtime cost matters. Add `permissions: contents: read` and `timeout-minutes` now. A new
Node test dependency is the only non-stdlib cost; keep it optional and outside the runtime image.

### 3.8 P2 — No metrics and no off-host dead-man signal

`/healthz` returns ticket counts (`board/server.py:611-618`), and systemd `OnFailure` sends a Telegram
alert. There are no counters for queue age, watcher last-success, failed test commands, rate-limit
rejections or backup age; the README lists this as a known limitation (`README.md:383`). If the watcher
is alive but stuck on a long run, `OnFailure` does not fire.

**Smallest action:** write a small JSON snapshot (heartbeat age, ready/in-progress counts, last backup
mtime) to the existing state directory and alert when a threshold is crossed. `audit.jsonl` is
append-only and has no rotation (`docs/operations.md:157`); add a size-based rotation if the host is
long-lived. This is observability, not a release blocker for one user.

### 3.9 P2 — Two docs now contradict the code (resolved)

> **Resolved.** Both passages now describe the code: `docs/security.md` residual item 7 says images and
> text use the in-app dialog while PDFs open a tab, and `docs/verification-assumptions.md` §3.1 documents
> the enforced run-id and run-count checks (`watcher.py:841-866`). The finding below is the record of what
> was stale at `df9d92a`.

- `docs/security.md:72` still says “PDF/image previews use browser viewers in a new tab.” Images now
  open in the in-app dialog; only PDFs use a tab (`docs/security.md:48-49`).
- `docs/verification-assumptions.md:328-332` says `verify_run_id` is “read nowhere” and the run check
  is “documented but not implemented.” The code now reads it and blocks a stale run
  (`watcher.py:841-866`), and the file's own header at lines 2-7 says all six gaps are closed. A
  maintainer reading §3.1 would try to fix a bug that no longer exists.

**Smallest action:** update the two passages; no runtime change. A link checker (`make check`) will not
catch semantic staleness, so the review has to be manual.

### 3.10 P2 — Request bodies and connections are not bounded

`_payload()` reads exactly `Content-Length` with no application-level cap (`board/server.py:546-552`);
only the attachment route has a 20 MB cap (`board/server.py:397`). `ThreadingHTTPServer` is
thread-per-request and the standard library does not apply a concurrency or body-size limit for this
handler. A token holder (or a tokenless local process) can send a very large JSON body or open many
connections.

**Smallest action:** cap JSON bodies at a small value (for example 1 MB), reject negative or missing
lengths, and set a handler timeout; optionally cap concurrent watcher runs with a process lock. This is
a resource-exhaustion guard, not an authentication change.

### 3.11 P2 — Test commands have no resource isolation

`TEST_TIMEOUT` bounds wall-clock time, and discovery has `limits.maxTestDiscoveryMinutes`
(`docs/security-hardening-plan.md`; `watcher.py:1015-1018`). There is no CPU/memory cap or cgroup
around the shell command. A trusted but runaway test can pin the machine for the timeout window.

**Smallest action:** run the command under `systemd-run --scope` with `MemoryMax`/`CPUQuota`, or at
least document the host-wide impact. This is optional for a single-user box.

### 3.12 P3 — CSP style exception (resolved)

> **Resolved.** `style-src` is now `'self' 'nonce-…' 'sha256-pgvDUBa4IjFA2yuSJ2cqcyxmNYJMborsd0ORcRv9vw8='`;
> the four inline `style=` attributes became named classes (`.hint.board-note`, `.dialog-note`,
> `.chip.approvals`) and the `<style>` block, like every `<script>`, carries the response nonce. The
> one hash is the exact text of the stylesheet the pinned Cytoscape 3.35.0 runtime injects into `<head>`
> (`.__________cytoscape_container { position: relative; }`), which has no hook to receive a nonce.
> `tests/test_board.py` fails on any `unsafe-inline`, any `style=` attribute in a served page, or any
> `sha256-` source in `style-src` other than that one vendor hash. The measurements below are the state
> at `df9d92a`.

`style-src` still permits `unsafe-inline` (`docs/security.md:40-41`), and the page has four inline
`style=` attributes plus its main `<style>` block. The W3C CSP specification recommends avoiding
`unsafe-inline` because it enables injection `[S3]`. The board escapes user prose and never inserts raw
HTML, so this is low risk; removing it means moving four attributes to classes and nonce-ing the style
block. Not worth a release hold.

### 3.13 P3 — PDF tab, monolithic JS, in-memory limits

These are deliberate trade-offs, not defects: PDFs use a tab instead of a modal; `index.html` is 2,772
lines and `brain.js` is 1,184 lines (`wc -l`); rate limits reset when the single board process
restarts. They are maintainability/UX debt, not correctness or security blockers.

## 4. What is not a problem

- **No stale “verification gap” in runtime code.** The run anchor is enforced; only the old research
  note is stale.
- **No hard-coded board/Telegram token found** in the scoped history search. Absence in a grep is not
  proof; rotate if there is any doubt.
- **No missing CI.** `check.yml` exists, runs on push and PR, and is green at `df9d92a`.
- **No unsafe HTML preview.** Attachments and Markdown are escaped/safe-blob paths; the image/text
  dialog never renders arbitrary HTML on the board origin.
- **No unlicensed third-party JavaScript.** Cytoscape has its MIT license next to the vendored file
  (`board/static/vendor/cytoscape.LICENSE`).

## 5. Recommended order

1. ~~**Owner decision: license.** Add `LICENSE` and a README line. This is the only P0 for a public
   release and cannot be chosen by an agent.~~ **Done:** MIT is committed — see §3.1.
2. ~~**Owner decision: history.** Back up the checkout, rewrite `main` and tags, force-push, and handle
   the local T3 checkpoint refs. Rotate the board token if there is any uncertainty.~~ **Done:** the
   owner authorized and executed the rewrite on 2026-12-03; the public clone is clean and the local T3
   checkpoint refs are retained by design — see §3.2 and
   [public-release.md](public-release.md#execution-record).
3. **No-regret public-release work:** add `SECURITY.md`, fix the two stale docs, add
   `permissions: contents: read` and a timeout to CI. **Done:** all four (see §3.7 and §3.9).
4. **Durability:** add attachments + audit to backups, test a restore, and copy snapshots off the
   board host.
5. **Only before sharing/untrusted use:** test-command approval or sandbox, JSON/connection bounds,
   browser E2E in CI, and metrics.
6. **Polish:** style nonce, PDF modal, split `index.html`; none of these are launch blockers.

## Sources

- **[S1]** Python 3.12, `http.server` — “not recommended for production. It only implements basic
  security checks.” <https://docs.python.org/3.12/library/http.server.html>
- **[S2]** Python 3.12, `ThreadingHTTPServer` — thread-per-request via `ThreadingMixIn`.
  <https://docs.python.org/3.12/library/http.server.html#http.server.ThreadingHTTPServer> and
  <https://docs.python.org/3.12/library/socketserver.html#socketserver.ThreadingMixIn>
- **[S3]** W3C, Content Security Policy Level 3 — nonce sources and the warning against
  `unsafe-inline`. <https://www.w3.org/TR/CSP3/#nonce-source>,
  <https://www.w3.org/TR/CSP3/#directive-style-src>
- **[S4]** GitHub Docs, “Licensing a repository” — without a license, default copyright applies and
  others may not reproduce/distribute/derive. <https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository>
- **[S5]** GitHub Docs, “Removing sensitive data from a repository” — rewrite is irreversible and ends
  with a force-push/mirror. <https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository>
- **[S6]** GitHub Docs, community profiles — create a security policy so people know how to report
  vulnerabilities. <https://docs.github.com/en/communities/setting-up-your-project-for-healthy-contributions/about-community-profiles-for-public-repositories>
- **[S7]** GitHub Docs, workflow syntax — `permissions` restricts `GITHUB_TOKEN`.
  <https://docs.github.com/en/actions/writing-workflows/workflow-syntax-for-github-actions#permissions>
- **[S8]** GitHub REST API, measured repository metadata (`public`, `license: null`).
  <https://api.github.com/repos/momokii/t3-workflow>
- **[S9]** T3 Code repository and MIT license. <https://github.com/pingdotgg/t3code>
- **[S10]** Cytoscape.js repository and MIT license. <https://github.com/cytoscape/cytoscape.js>
- **[S11]** Open Source Guides, “Which open source license is appropriate for my project?”
  <https://opensource.guide/legal/#which-open-source-license-is-appropriate-for-my-project>
- **[S12]** Tailscale, `tailscale serve` (HTTPS fronting for a tailnet service).
  <https://tailscale.com/docs/reference/tailscale-cli/serve>
