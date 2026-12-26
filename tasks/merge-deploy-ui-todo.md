# Todo — merge polling, opt-in deploy, and queue-scale UI

- [x] `tickets/github_merge.py` normalization/classification/feedback + tests
- [x] `GhAdapter.view_pull_request` + `FakeGitHub.view_pull_request` + tests
- [x] additive merge/deploy/archive store columns and methods + evidence/report blocks
- [x] `tickets/prod_release.py` gate/executor + pure tests
- [x] `watcher.poll_merges` / `watcher.process_deployments` + `step()` maintenance hook
- [x] `GET /api/tickets?archived=1`, `POST /api/tickets/<id>/archive` token gate + tests
- [x] board queue scale controls, Done cap/Show all, archive UI, ship line + tests
- [x] `config.example.json` mergePoll/deploy defaults off + docs test
- [x] specs, plan, README, API/architecture/usage/operations/e2e/guide/flow-e2e updates
- [x] full verification + browser smoke policy
- [ ] live enablement (owner decision): configure real deploy commands and
      `release.pullRequest`/`release.autoMerge`/`release.mergePoll` after pilot evidence
