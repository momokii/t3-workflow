# Cross-repo validation: is executing T-0008..T-0012 on `t3-workflow` valid evidence?

Status: research note, read-only on code/config/tickets. Measured 2026-12-17 at `41a2076`:
`T-0008..T-0012` are `backlog`, `project=t3-workflow`, `test_cmd=make check`, risk `high`, trust
`T0`; config lacks `release.pullRequest`/`autoMerge` (off), `risk`/`trust` unset (default
`high`/`T0`), `gh` absent, `trust_audit`/`evidence` empty. Pre-existing uncommitted files were
untouched.

## 1. Self-repo execution: dogfooding, not independent validation

**No.** A ticket's `project` selects the workspace: `project_path()` resolves the T3 title to
`projection_projects.workspace_root` (`watcher.py:82-99`; `docs/architecture.md:62`), and
dev/test/review/release all run there (`watcher.py:441,575,873,1132`). Running T-0012 with
`project=t3-workflow` runs the dev thread, `make check` proof, reviewer and release inside this
repo, writes T-0012's report/manifest for this repo, and may push a `t3-workflow` branch. Its body
asking for a disposable-repo pilot does not change that target: T-0012's own report cannot be
external pilot evidence, and the work risks editing the gate/tests it must validate.

Dogfooding is valid for operating the control plane. `RESEARCH.md:175` "Pilot on `t3-workflow`"
was the phase-1, zero-risk loop proof (T-0001, report only, pre-V1). T-0004 on a throwaway T3
project with a local bare remote found a real watcher bug (`docs/autonomy.md:53-68`) but had no
GitHub PR/ruleset/auto-merge. That does not validate the V1 PR/auto-merge/eval gate on an
independent target.

`T-0008..T-0011` are control-plane/ops: install `gh`, protect main with a ruleset, enable
production flags/promote trust, add `evidence/` to backup. Their reports are dogfooding evidence.
External validation needs tickets executed in a separate T3 project (T3 owns projects via
`t3 project add`; invariant 9, `README.md:51,86`) with that repo's own tests, remote, CI and
ruleset.

## 2. External target

- **Disposable synthetic GitHub repo — recommended.** New repo with trivial synthetic code/tests,
  independent repo-owned `test_cmd`, CI job `check`, ruleset on `main` requiring PR + `check`,
  blocking force-push/deletion, no bypass, and "Allow auto-merge" enabled. Register with
  `t3 project add <path> --title <name>` (`docs/installation.md:70`). Exercises live GitHub
  auto-merge without risking an owner repo; use a public synthetic repo (no secrets) if
  private-repo rulesets need a paid plan. Official references:
  [rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets),
  [auto-merge](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/incorporating-changes-from-a-pull-request/automatically-merging-a-pull-request),
  [`gh pr merge`](https://cli.github.com/manual/gh_pr_merge). Network fetch timed out here, so
  these URLs were not downloaded.
- **`monid-tiktok-research` — not first.** Clean, T3-registered, CI runs ruff + `uv run pytest -q`,
  but has **no git remote**. Release refuses without a remote (`watcher.py:577-582`, invariant 7);
  PR/auto-merge would need adding a remote/pushing a real project (approval, not disposable).
- **`personal-web-go` — excluded.** Uncommitted work present (read-only: 14 porcelain entries
  incl. untracked), real repo with protected infra, owner said do not touch. Other registered
  projects are likewise real.

## 3. Minimal cross-repo plan

1. **Setup:** install/auth `gh`; create disposable repo with base commit, tests,
   `.github/workflows/check.yml` (job `check`), ruleset, allow-auto-merge; register project in T3;
   keep eval holdout key outside workspace; freeze gate at `41a2076`; record base commit,
   `test_cmd`, check name, ruleset ID/settings.
2. **Isolate pilot config/state.** T-0012 says "before enabling auto-merge" yet P1 needs an
   auto-merge request; flags are global and off. Use a copied config + state via the watcher's
   `--config`/`--db` flags and `T3_WORKFLOW_CONFIG`, `T3_TICKETS_DB`, `T3_REPORTS_DIR`,
   `T3_EVIDENCE_DIR`
   (`docs/operations.md:88-111`), or record a temporary production change and revert. Production
   enablement stays in T-0010 after evidence.
3. **File real tickets in the disposable project** (not T-0012):
   - **P1 twice:** low T2, repo-owned `test_cmd`; expect `[PASS]`, verification `PASS`, reviewer
     `ACCEPT` anchored to run/tree, PR, `auto_merge_status=requested`, and actual merge only after
     `check` passes—observe `mergedAt`/merge commit via `gh pr view`/API (`auto_merge_status` is
     only a request, `README.md:456-457`).
   - **P2:** low ticket touching `.github/**`/`config*.json` → effective high, `skipped`, no
     `gh pr merge`.
   - **P3:** wrong assertion → non-zero exit, findings into dev, bounded retry then `blocked`, no
     release/PR.
   - **P4:** missing fixture/verdict or `verify-result BLOCKED` → release refused, never `PASS`.
   - **E1:** execute broken/working/missing + frozen holdout with a real different-model judge,
     plus one negative report (FAIL/BLOCKED); record report and an eval-gated ticket (include
     `AGENTS.md`/`evals` path). `run_eval.py` only validates recorded JSON, so keep execution
     logs/artifacts and judge identity.
4. **Record per ticket:** report path, manifest path, verify result/verdict/run/tree,
   branch/commit/files, PR URL/number, ruleset ID/check result, metrics delta, `trust_audit` +
   config diff, eval report/result, external merge observation, config/state paths.
5. **Dogfooding-only:** T-0008 (host `gh`), T-0009 (ruleset on `t3-workflow`; disposable repo needs
   its own), T-0010 (production flags/trust), T-0011 (backup code). Label them control-plane, not
   external validation.
6. **Fix T-0012 wording without mutating tickets now:** make it an owner-run umbrella checklist,
   not a dev ticket; split P1-P4/E1 into tickets under the disposable project. Suggested
   replacement: *"Ops runbook (owner-run; do not execute in `t3-workflow`). Prepare a disposable
   GitHub repo, register it with `t3 project add`, create P1-P4/E1 tickets there, run them with a
   pilot config copy, and close by linking external ticket IDs, PR URLs, manifests, ruleset ID,
   `mergedAt` observations and eval report. This ticket's report is not pilot evidence."* Add to
   T-0008..T-0011: *"Control-plane/dogfooding evidence only; external validation lives in
   disposable-project tickets."*

## 4. What invalidates the evidence

- Counting T-0012 or any `t3-workflow` ticket report/PR/merge as external pilot evidence.
- Gate/config/tests changed during the pilot; executing agent chooses/writes `test_cmd`/CI/tests
  (auto-discovery is already refused); tests only assert the agent's new code; fixture edits.
- Fake adapter/unit tests, local bare remote, compare link, PR creation, or `requested` counted as
  merge proof; ruleset missing/wrong, `check` not required, bypass enabled, or merge while `check`
  failing/pending.
- Eval `10/10` alone, self-authored PASS JSON without executions/logs, same-model judge, exposed
  holdout key, no negative case.
- Skipping P2/P3/P4 refusals; hand-edited reports/manifests; deleted failed tickets; trust/config
  changes without audit; touching `personal-web-go` or another dirty repo; secrets in the
  disposable repo.
