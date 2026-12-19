# E2E testing the current t3-workflow setup

Status: research note, read-only. Measured at `41a2076`: host has no `gh`; live config has PR/auto-merge off, risk default `high`, trust `T0`; `make check` is 389+27 tests; T3 shape test is opt-in; browser smoke passed 9/9. GitHub docs were fetched live during this research.

## 1. Existing coverage vs. unproven

- **Unit/integration:** `make check` is hermetic: fake T3, `FakeGitHub`, local bare remote. Release against a bare remote (`tests/test_release.py`) proves branch-only push and policy refusals, not a live GitHub merge.
- **Local E2E (UI only):** `tests/browser/smoke.js` drives real Chromium across board/report/brain at 3 widths, but sends no writes and is outside CI. It does not exercise a ticket lifecycle. The opt-in `T3_INTEGRATION=1` test only checks CLI version and thread-list shape.
- **Historical:** pre-V1 `T-0004` ran a throwaway T3 project plus bare remote and found a real watcher bug; it never covered PR/ruleset/auto-merge/eval.
- **Unproven:** live `gh` auth/scopes, PR creation, ruleset required-check enforcement, asynchronous auto-merge and observed merge, protected-path skip on a real release, live reviewer repeatability, and the real eval gate with a frozen holdout.

## 2. Recommendation and order

**Run one disposable GitHub repo only — skip the local bare remote.** The bare remote is a subset already proven by hermetically tested push/compare and `T-0004`; it cannot prove live PR/ruleset/auto-merge. Do not run both.

Budget ~1–1.5 h: 10 min freeze/preflight, 15 min repo/`gh`/ruleset/T3 setup, 30–45 min P1–P4, 15–20 min E1.

1. Freeze code in a detached worktree at `41a2076` (`git worktree add --detach /tmp/t3w-e2e 41a2076`); keep it clean. Leave production state/config/services untouched.
2. Install/authenticate `gh`; create a **public synthetic** repo (no secrets) with trivial tests and `.github/workflows/check.yml` job `check`; enable “Allow auto-merge”. Add a `main` ruleset requiring a PR and status check `check`, blocking force-push/deletion, with **no bypass**. Official behavior: rulesets can require PRs/status checks and block force pushes; auto-merge waits for required reviews/checks; [`gh pr merge --auto`](https://cli.github.com/manual/gh_pr_merge) requests merge only after requirements pass. Sources: [about rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets), [available rules](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets), [auto-merge](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/incorporating-changes-from-a-pull-request/automatically-merging-a-pull-request).
3. Register with `t3 project add /abs/path --title <disposable>`.
4. Use isolated pilot config/state: a copied config with `release.enabled`, `pullRequest.enabled`, `autoMerge.enabled` true and `trust.projects.<disposable>="T2"`; launch the pilot watcher with `--config`/`--db` and set `T3_REPORTS_DIR`/`T3_EVIDENCE_DIR` for the watcher **and every** CLI call. Leave production config at PR/auto-merge off and `T0`; this validates the opt-in path, not production enablement (that stays T-0010).

## 3. Ticket cases

| Case | Setup | Acceptance | Evidence |
|---|---|---|---|
| **P1** low T2 | Low-risk ticket with repo-owned `test_cmd` | `[PASS]`, verification `PASS`, reviewer `VERDICT: ACCEPT` anchored to run/tree, branch push, PR, `auto_merge_status=requested`; `gh pr view` shows `check` green and `mergedAt`/merge commit. Repeat once from a clean ticket. | Report, manifest, PR URL/number/head/base, ruleset ID, check conclusion, merge observation, verify/verdict/run/tree |
| **P2** protected/high | Low-labelled ticket changing `.github/**` or `config*.json` | Effective risk high; PR may exist but stays unmerged; `auto_merge_status=skipped`, detail “high risk”; no `gh pr merge` call. | Policy detail, manifest, PR state |
| **P3** failing test | Deliberately wrong assertion | Test exit non-zero; findings sent to dev; bounded retry then `blocked`; no release/PR. | Proof `[FAIL]`, retry/blocked events, report |
| **P4** BLOCKED | Record `verify-result … BLOCKED` on an isolated-review ticket (or missing fixture precondition) | Release refuses, no push/PR, ticket never `done` or counted `PASS`. | `verify-result` event, refusal output, ticket state |
| **E1** eval set | Run `broken`/`working`/`missing` + frozen holdout with a real different-model judge; key stays outside workspace; submit one negative report expecting FAIL/BLOCKED. Record `eval-result PASS` on a ticket touching `AGENTS.md`/`evals/**`; verify no PASS blocks release. | Good report PASS; negative FAIL/BLOCKED; eval-gated release requires PASS. `10/10` is not certification. | Eval JSON, execution logs, worker/judge models, key path, eval event |

**Stop/fail on:** any production config/state/ticket touched; dirty frozen worktree; agent edits tests/CI/`test_cmd`; ruleset missing/bypass; merge while `check` pending/failing; base-branch push; forced move; missing manifest; hand-edited evidence; secrets in repo. Preserve logs, mark blocked, fix separately.

## 4. Invalid targets and non-proof

Testing `t3-workflow` itself is dogfooding: `project` selects the workspace where dev/test/review/release all run, so T-0012’s own report/PR is not external evidence and may edit the gate under test. `T-0008..T-0011` are control-plane ops, not external validation. `monid` is clean but has no remote (release refuses); adding/pushing a real project is not disposable. `personal-web-go` is dirty, protected and off-limits.

**Not E2E proof:** 389+27 hermetic tests, the T3 shape test, browser smoke 9/9, fake adapter, bare-remote push/compare link, PR creation or `requested` alone, one happy demo, PR counts, eval `10/10`, T-0012 reports, ruleset without required `check`/with bypass, or merge while `check` is pending/failing.
