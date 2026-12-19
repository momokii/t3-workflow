# Testing solidity: evidence plan for t3-workflow V1

Status: research note, read-only on code/config. Measured 2026-12-16 at `41a2076`: host has no `gh`; `~/.config/t3-workflow/config.json:56-60` has no `pullRequest`/`autoMerge` blocks; missing `risk`/`trust` keys fall back to `high`/`T0` (`tickets/policy.py:88-104`, `config.example.json:19-25,36-41`). Backlog rows `T-0008..T-0011` are in `~/.local/state/t3-workflow/tickets.sqlite`.

## What the existing pyramid proves

- `make check` compiles all modules and runs both suites (`Makefile:3-9`). At `41a2076` that is 389 tests under `tests/` plus 27 under `bridge/tests/` (counted by `grep -c 'def test_'`); by rule they are hermetic with no network, real Telegram, or real T3 calls (`AGENTS.md:70-76`, `README.md:384-388`).
- The matrix is tested: defaults off, low T2/medium T3, high/protected never auto-merge, every evidence refusal (`tests/test_policy.py:128-193`). Release tests use a local bare remote and `FakeGitHub`, proving branch-only push, PR creation, eligible auto-merge request, high/protected skip, BLOCKED refusal and eval rejection (`tests/test_release.py:45-57,159-242`).
- Review is tested for line-anchored ACCEPT/REJECT parsing, missing-verdict/failed/tree-change blocks (`tests/test_verify.py:115-137,190-243`), and test failures bounce to dev with bounded attempts (`tests/test_flow.py:111-144`).
- Evidence and eval are tested for manifest fields, real SHA-256, missing-file empty hash, report separation (`tests/test_evidence.py:53-98`), broken FAIL / working PASS / missing BLOCKED, frozen holdout, rubric, budget and judge model (`tests/test_eval_gate.py:51-125`, `tests/test_eval_runner.py:44-49`). Metrics aggregation and false-accept count are tested (`tests/test_board.py:1610-1629`).
- Authored limitations are explicit: 10/10 is evidence for those cases, not certification (`evals/README.md:10-11`); the optional browser smoke never mutates and is not in CI (`docs/browser-smoke.md:117-129`); the opt-in T3 test checks only version and list shape (`tests/test_integration_t3.py:1-39`).

## What it cannot prove

Hermetic tests do not prove live `gh` auth/scopes, GitHub PR creation, ruleset enforcement, or actual auto-merge (the adapter is faked: `tests/test_github.py:18-44`; GitHub merges only when requirements are met and auto-merge is asynchronous: https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/incorporating-changes-from-a-pull-request/automatically-merging-a-pull-request, https://cli.github.com/manual/gh_pr_merge). They do not prove real T3 thread/model behavior beyond the shape probe, reviewer judgement quality, or repeatability under live models. The pre-V1 `T-0004` run found a real watcher bug hermetic tests missed (`docs/autonomy.md:53-68`). Nor do they prove operational backup of manifests: snapshots still cover only DB/reports/attachments/audit, not `evidence/` (`docs/operations.md:125-132`).

## Minimal high-signal test plan

Use a disposable GitHub repo with a ruleset requiring PR + status check `check`, and keep the real holdout key outside the worker workspace. Record each ticket's report path, `~/.local/state/t3-workflow/evidence/T-xxxx.json`, verify result/verdict/tree/run, branch/commit/files, PR URL/number, `auto_merge_status`/detail, ruleset ID/required-check result, `/metrics` delta, config/trust audit, and eval report.

1. **Base**: fresh `make check`; repeat it twice for flake signal. Optional browser smoke on the running board.
2. **P1 happy path**: low risk, T2, repo-owned `test_cmd`, real T3 dev→test→review. Expect `[PASS]`, verification PASS, reviewer ACCEPT anchored to run/tree, ticket branch push, PR, and auto-merge request; with ruleset, observe the merge only after `check` passes. Run twice from clean tickets to compare repeatability.
3. **P2 protected/high**: ticket marked low but changes `.github/**` or `config*.json` (`tickets/policy.py:25-37`). Expect effective high and `auto_merge_status=skipped` with “high risk”; no `gh pr merge` call.
4. **P3 failing test**: deliberately wrong assertion. Expect non-zero test exit, findings into dev thread, bounded retry then block; no release.
5. **P4 BLOCKED**: missing fixture/precondition or reviewer without a `VERDICT` line. Expect BLOCKED/missing verdict, release refused; never counted PASS.
6. **E1 small eval set**: run existing `broken`/`working`/`missing` plus frozen holdout with a real different-model judge; also submit one negative report (wrong verdict, hard failure, same-model judge, or missing key) expecting FAIL/BLOCKED (`tickets/eval_gate.py:21-30,112-150`). Record `eval-result PASS` on an eval-gated ticket touching `AGENTS.md`/`evals/**`.

## What is not proof

Passing 389+27 hermetic tests, a fake adapter call, a local bare-remote push, a compare link, one happy-path demo, PR count, a requested auto-merge, `10/10`, or browser smoke alone. Auto-merge is a request, not a merge; the repo does not poll merge state (`README.md:456-457`). Metrics are counts and can show eligibility/refusal or retries, not that the gate is correct by themselves (`docs/operations.md:375-377`). A low label never overrides protected paths, and an eval score is not certification.

## Recommendation

Run **both**: one disposable-repo pilot bundle first, then a small real eval set before production enablement.

- **T-0011** (evidence in backup/restore): close only after backup includes the manifest family, restore copies it, retention is bounded, and hermetic tests cover all three.
- **T-0008** (gh + live PR/auto-merge): close only after `gh` is installed/authenticated; P1 records a live PR URL, `auto_merge_status=requested`, manifest and report; P2 is skipped; P3/P4 refuse. T-0009 supplies the ruleset proof if the disposable repo lacks one.
- **T-0009** (main ruleset): close only after ruleset/required `check` is active on `main`, force-push/deletion blocked, and a probe branch/PR stays unmerged while the check is failing/pending; record ruleset URL/settings.
- **E1**: do before **T-0010**; record a passing real eval and a rejected negative report.
- **T-0010** last: enable PR then auto-merge flags, promote trust via `tickets/cli.py trust` with a reason and `trust_audit` row (`docs/usage.md:494-495`), run one real acceptance ticket, and observe required check + merge. Close only when report, manifest, PR URL, metrics delta, and audit row exist. Never enable on PR counts or before T-0009/T-0011.
