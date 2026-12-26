# Documentation proper-audit research (2026-12-26)

Question: after the public README/docs refresh (PR #8, `a868593`), is the documentation really
proper and renderable, with no remaining factual drift against the implementation?

Method: second-pass audit against primary sources: the implementation (`tickets/policy.py`,
`tickets/prod_release.py`, `tickets/eval_gate.py`, `watcher.py`), the documentation/language guard
tests (`tests/test_docs.py`, `tests/test_language.py`), local Markdown link anchors, and an actual
Mermaid parser run on every fenced `mermaid` block in `README.md` and `docs/*.md`.

## 1. Findings and fixes

1. **Four Mermaid diagrams did not parse.** Validating all 11 fenced Mermaid blocks with the
   local `mermaid` package parser (Node, outside CI) initially failed in:
   - `docs/architecture.md` review sequence: semicolons inside a message split the statement
     (`git status ... ; git diff ...`) and broke parsing.
   - `docs/architecture.md` release sequence: `verify HEAD == start_sha; explicit paths only` had
     the same semicolon issue.
   - `docs/e2e-flow.md` state diagram: hyphenated state ids (`in-progress`) are not valid
     `stateDiagram-v2` ids; token labels were normalized to `in_progress` and other simple ids.
   - `docs/independent-verification.md` sequence: semicolon-separated shell commands in a message.
   Fix: replace sequence-message semicolons with commas, rename state ids to valid identifiers, and
   re-validate. Result: **11/11 Mermaid blocks parse cleanly**.
2. **Eval-required path descriptions were incomplete.** `tickets/policy.py:42-49` defines
   `DEFAULT_EVAL_PATHS = (AGENTS.md, .agents/**, skills/**, prompts/**, docs/features/**, evals/**)`
   (and `eval_required_paths` allows `evals.requiredPaths`). README, usage, e2e-flow, autonomy,
   ADR-001 and `spec/SPEC-risk-trust-v1.md` previously summarized this as
   “skills/rules/prompts/feature-map/evals”. Updated those active docs to name the exact paths and
   the config override.
3. **Deploy project key ambiguity.** `tickets/prod_release.py:58-67` (`project_deploy`) looks up
   `deploy.projects` by the ticket's `project` value exactly, then case-insensitively. The JSON
   examples used `/abs/path/to/repo` without saying that a T3-title ticket must use that title as the
   key. README, installation and usage now state the key must match the ticket's project field
   (T3 title or absolute path), and the examples use a project title.
4. **Link anchors and doc index.** A local Markdown anchor checker resolved every relative
   `file.md#anchor` link across README and docs (0 suspicious anchors). The docs index guard in
   `tests/test_docs.py` requires every tracked doc/spec/evidence Markdown file to be linked from
   `docs/README.md`; this note is added there.

## 2. Verification

- Mermaid: all 11 blocks parsed by the local `mermaid` parser (Node/jsdom; optional validation, not
  a CI dependency because the repository stays Node-free).
- Docs/language guards: `python3 -m unittest tests.test_docs tests.test_language` — 29 tests OK.
- Full local suite after the fixes: `make check` — 492 tests OK (skipped=2) + 27 bridge tests OK.
- GitHub PR check `check` runs `make check` on the PR.

## 3. Residual scope

Historical research notes under `docs/` remain dated point-in-time records; `docs/README.md`
labels them so readers know to check current guides. Mermaid parsing is not enforced by `make
check` because CI intentionally has no Node runtime; future diagram edits should be re-checked with a
local render/parse or the guard tests extended if a pure-Python validation is added.

Sources: `README.md`, `docs/*.md`, `spec/*.md`, `tests/test_docs.py`, `tests/test_language.py`,
`tickets/policy.py:42-49,210-215`, `tickets/prod_release.py:58-67`, PR #8 (`a868593`), and the local
Mermaid parser run recorded above.
