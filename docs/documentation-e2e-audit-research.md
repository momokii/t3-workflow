# Public documentation and E2E audit (2026-12-26)

Question: is the public documentation — above all `README.md` — current and clear enough for a new
human or agent to understand the whole system, its end-to-end flow, and how the related parts
(T3 Code, project repositories, GitHub, Telegram bridge, Second Brain/t3-brain, systemd/Docker)
fit together?

Method: read-only audit of the tracked docs against the implementation owners and tests, followed
by documentation updates in this branch. Primary sources: `README.md`, `docs/*.md`, `spec/*.md`,
`AGENTS.md`, `config.example.json`, `tests/test_docs.py`, `tests/test_language.py`,
`board/static/guide.html`, `board/static/shots/*`, `tickets/store.py`, `watcher.py`,
`tickets/{verify_gate,github_merge,github,prod_release,evidence,next_step,policy}.py`,
`docs/installation.md`, `docs/agent-setup.md`, `docs/e2e-flow.md`, and live read-only state.

## 1. Measured gaps before this update

1. **README stopped at the earlier bot/board model.** `README.md:42-52` lists only store, watcher,
   bridge, board and alert script; it omits the host verification gate (`tickets/verify_gate.py`,
   `watcher.py:1315`), merge observation (`tickets/github_merge.py`, `watcher.py:748`), opt-in deploy
   (`tickets/prod_release.py`, `watcher.py:845`), Next step (`tickets/next_step.py`) and eval gate
   (`tickets/eval_gate.py`). Its opening diagram ends at `done (+push)` and does not show the
   host-review/host-verification/PR/merge/deploy loop that the implementation now owns.
2. **README board/queue sections were stale.** `README.md:168-190` described only search/project and
   Backlog/Done toggles; it omitted queue sort/risk/priority filters, Done cap 6 + Show all, archive,
   the merge/deploy ship line, the card state/action contract now in `spec/SPEC-card-state-truth.md`,
   and `spec/SPEC-ui-queue.md`. It also omitted the `Board legend`/archived controls.
3. **README did not explain the other parts or their setup.** The Second Brain/t3-brain repository
   and `brain` CLI appeared only as one board bullet and a security note; there was no summary of
   the separate `t3-brain` vault repo, the Telegram bridge's separate config, `gh`/GitHub rulesets
   and required checks, optional deploy commands, or the distinction between required and optional
   components. `docs/installation.md` already covers T3/bridge/Second Brain/Docker, but it had no
   optional GitHub/PR/auto-merge/deploy/eval setup section and `docs/agent-setup.md` had no matching
   phase or fields.
4. **README config/docs tables lagged behind the tree.** The configuration snippet omitted
   `projects`, `verification`, `nextStep` and full `deploy` fields (`config.example.json` is the
   authoritative safe template). The docs table omitted
   `docs/readiness-live-pilot-research.md`, `docs/t0024-preflight-research.md`, this audit, and did
   not separate current guides from historical point-in-time research notes; several newer specs
   were listed without their plan/task context.
5. **Other active docs had stale claims.**
   - `docs/autonomy.md:49-52,127-131` said nothing is deployed / auto-deploy does not exist and
     listed merge polling/post-merge verification/deploy pipelines as out of scope, contradicting
     `spec/SPEC-github-merge.md` and `spec/SPEC-prod-release.md`.
   - `docs/architecture.md:8-25` component diagram omitted GitHub/`gh`, project worktrees, deploy
     commands and the eval gate, while its owners table said merge/deploy exist. It had no explicit
     map of sibling repositories/optional services.
   - `docs/e2e-flow.md:236-246` still recorded live PR/auto-merge flags as off and legacy done rows
     as legacy-empty, while the live preflight evidence in `docs/readiness-live-pilot-research.md`
     and `docs/t0024-preflight-research.md` records T-0023 host PASS, PR #5 merged and deploy marker,
     and live flags on with audited trust tiers.
   - `docs/usage.md:32-48` ASCII “what runs where” stopped before review/host verification, merge
     observation, deploy and Next step.
   - `CHANGELOG.md`’s `[Unreleased]` section predates verify-gate, risk/trust/evidence/eval,
     merge/deploy, Next-step, board-state truth and queue-scale UI.
   - `docs/security.md:67-84` discusses `test_cmd` shell reach but not the opt-in project-owned
     `deployCmd`/`verifyCmd`/`rollbackCmd` reach or the report/evidence visibility of bounded output.
6. **Missing cross-part orientation for newcomers.** There was no single README-level table saying
   which parts are required (T3 Code + agents, project git repo, this repo), optional (Telegram
   bridge, `gh`/GitHub PR & auto-merge, t3-brain/Second Brain vault, deploy commands, Docker) and
   where each one is set up. There were no architecture/E2E diagrams at the top of README, and no
   documentation index explaining which notes are current guides versus historical research.

## 2. Documentation contract used for the update

- **Root `README.md` is the public front door.** It must state what the repository is, what it owns
  versus T3 Code/projects/other repos, who it is for, a map of related parts with required/optional
  and setup links, the end-to-end diagram, quick start, services, usage, configuration, security,
  testing, repository layout, grouped documentation map and truthful limitations.
- **`docs/README.md` is the complete documentation index.** Every tracked doc/spec gets one
  categorized entry, with current guides distinguished from historical research notes.
- **`docs/installation.md` and `docs/agent-setup.md` own the fresh-machine procedure.** They keep
  the existing T3-required gate and add the optional GitHub/PR/auto-merge/deploy/eval path with
  safe defaults and verification checkpoints.
- **`docs/architecture.md` and `docs/e2e-flow.md` are the canonical mechanics/flow references.**
  Their diagrams and status tables must match the current code/live evidence; historical numbers
  stay only where clearly dated.
- **No dependency on external renderers.** Mermaid is used for GitHub-friendly overview diagrams;
  canonical SVG flow diagrams remain in `board/static/shots/` and the board guide.
- **Invariants preserved:** English prose (`tests/test_language.py`), no duplicate `##` headings,
  every relative link resolves (`tests/test_docs.py`), no secrets/live personal paths added to
  public docs beyond already-documented local state conventions, and no claim treated as shipped
  before its tests/evidence exist.

## 3. Files updated in this branch

- `README.md` — rebuilt public front door with architecture/E2E diagrams, related-parts setup map,
  updated board/queue/merge/deploy/next-step/evidence sections, accurate config snippet and grouped
  documentation links.
- `docs/README.md` — new complete documentation index (current guides vs historical research).
- `docs/architecture.md` — expanded system diagram and related external services/owners.
- `docs/installation.md` and `docs/agent-setup.md` — optional GitHub/PR/auto-merge/deploy/eval
  setup, safety gates and verification fields; preserved existing mandatory T3 checkpoints.
- `docs/autonomy.md`, `docs/usage.md`, `docs/e2e-flow.md`, `docs/security.md` — removed stale
  no-deploy/no-polling claims, updated live-status rows and deploy shell trust boundary.
- `CHANGELOG.md` — Unreleased section updated for the implemented autonomy/board/docs work.
- `docs/documentation-e2e-audit-research.md` — this audit.

## 4. Verification (after edits)

- `python3 -m unittest tests.test_docs tests.test_language` — documentation/link/language guards.
- `make check` — compile + full Python/bridge suites.
- Link check and Markdown heading contract enforced by `tests/test_docs.py`.

Sources for the audit findings: tracked docs at base `257bf4d`; implementation symbols cited above;
`tests/test_docs.py` and `tests/test_language.py`; live evidence summarized in
`docs/readiness-live-pilot-research.md` and `docs/t0024-preflight-research.md`.
