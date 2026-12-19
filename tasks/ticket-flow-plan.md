# Implementation Plan: Ticket isolation, blocked reports and board flow (V2)

Spec: `spec/SPEC-ticket-flow-e2e.md`; incident: `docs/ticket-run-audit-research.md`.

1. Add `tickets/text.py` ANSI sanitizer + tests.
2. Store: `start_sha`, infra-retry counter, blocked report/evidence, effective-risk facts,
   ANSI-free proof, review heading demotion; tests.
3. Watcher: clean-tree claim gate, start SHA, release from base with explicit staging and
   ticket-owned diff, reviewer infra classification/retry; tests.
4. Board: visible test gate with project default/detected prefill and inline validation; honest
   auto-discovery/auto-merge and blocked/current-report wording; verification/risk summaries;
   accessibility/dark select styles; tests + browser smoke.
5. Docs/ADR, full `make check`, T3 integration, browser smoke, review.
