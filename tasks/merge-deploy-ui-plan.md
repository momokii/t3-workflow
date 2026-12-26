# Plan — merge polling, opt-in deploy, and queue-scale UI

Status: completed
Specs: `spec/SPEC-github-merge.md`, `spec/SPEC-prod-release.md`, `spec/SPEC-ui-queue.md`
Capability map: `spec/capability-map-autonomy.md`

## Slices

1. **Pure merge helpers (`tickets/github_merge.py`)**
   - `merge_poll_settings`, `normalise_checks`, `checks_summary`, `failed_checks`,
     `classify_observation`, `feedback_message`.
   - Tests: `tests/test_github_merge.py`.
2. **GitHub adapter observation (`tickets/github.py`)**
   - `GhAdapter.view_pull_request` using `gh pr view --json` (supported on gh 2.108.0);
     `FakeGitHub.view_pull_request` supports fixture result/error.
3. **Store, evidence, reports**
   - Additive columns for merge/deploy/archive; `record_merge_observation`,
     `record_deploy_state`, `set_archived`; public projection hides private command/
     output/poll-internal fields; evidence manifest merge/deploy blocks; report summaries
     and tooltips; archive event.
4. **Pure deploy gate/executor (`tickets/prod_release.py`)**
   - Risk/trust/host-PASS/review/merge/proof/eval/approval/forced gates; bounded shell
     deploy → verify → rollback; sanitized bounded output.
   - Tests: `tests/test_prod_release.py`.
5. **Watcher integration (`watcher.py`)**
   - `poll_merges`, `process_deployments`; maintenance at start of `step()`; optional
     injected GitHub adapter; terminal/interrupted handling.
   - Tests: `tests/test_merge_deploy.py`.
6. **Board API and UI (`board/server.py`, `board/static/index.html`)**
   - `?archived=1`, token-gated archive endpoint; toolbar sort/risk/priority/archived;
     Done cap + Show all (sessionStorage); archived badge/actions; ship-line; List update.
   - Tests: `tests/test_board.py`.
7. **Config and documentation**
   - `config.example.json` mergePoll + deploy defaults off; English specs/tasks; README,
     `docs/api.md`, `docs/architecture.md`, `docs/usage.md`, `docs/operations.md`,
     `docs/e2e-flow.md`, `board/static/guide.html`, flow-e2e SVG caption/text; update
     capability map.
8. **Verification**
   - `make check` green; JS syntax check; live service restart and browser smoke when
     available.

## Verification checklist

- [x] Pure tests for merge classification/feedback/settings.
- [x] Pure tests for deploy gate and execution/rollback/timeout/blocked.
- [x] Store/API/UI static tests for archive token, default exclusion, archived optional,
      private field hiding, merge/deploy visibility, toolbar/queue scale markers.
- [x] Watcher integration tests for polling, bounded retries, dev feedback, deploy once,
      interrupted recovery, step maintenance.
- [x] `make check` (full suite + bridge) green.
- [x] Browser smoke on live board after service restart (report exact result).
- [ ] Optional: live controlled verify-gate → auto-merge → deploy pilot (requires owner
      enablement and real project deploy commands; stays off by default).
