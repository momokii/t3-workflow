# SPEC — Queue scale UI and merge/deploy visibility (ui-queue)

Status: implemented
Module: `ui-queue` (capability map `spec/capability-map-autonomy.md`)

## Problem

With many tickets, opening Done rendered every finished card in a full-width band; there
was no cap, no "show all", no sort/filter by risk or priority, no archive, and merge/
deploy outcomes (checks failed, conflict, merged commit, deploy failure/rollback) had no
place on cards or the List table.

## Required behavior

1. **Recent-Done cap.** Done shows at most the newest 6 cards (`RECENT_DONE_CAP=6`) when
   not expanded. The shelf count still shows the full Done count. A `Show all Done (N)`
   button expands to all cards; expanded state is session-only (`sessionStorage
   boardDoneAll`) and toggles back to `Show recent 6`. The Done hint explains
   `Showing 6 of N newest`.
2. **Sorting.** Toolbar `#sort` supports `newest` (default, URL omitted), `priority`,
   `risk`, and `project`; ties preserve recency then ticket id. Sorting applies to both
   Board and List, before the Done cap slices.
3. **Filters.** Toolbar adds `#risk-filter` (high/medium/low) and `#priority-filter`
   (p1–p5) alongside search and project; all combine (AND). State round-trips through URL
   query `risk`, `priority`, `sort`.
4. **Archive.** `POST /api/tickets/<id>/archive` requires `X-Board-Token`; body
   `{"archived": true}` (default true) archives, false unarchives. Only `done` or
   `backlog` tickets can be archived (409 otherwise). Archiving sets `archived_at` and an
   `archived`/`unarchived` event without changing status or deleting evidence.
   `GET /api/tickets` excludes archived tickets by default; `?archived=1` includes them.
   UI has a **Show archived** menu toggle (`?archived=1`), an `archived` badge on cards,
   and Archive/Unarchive actions in the More menu and List actions. Default loads omit
   archived rows.
5. **Merge/deploy ship line.** Tickets with `merge_state` or `deploy_state` render a
   `.ship-line` on the card (class `ok` for merged/deployed, `bad` for closed, conflict,
   checks_failed, blocked, failed, rolled_back) showing state and short merge commit /
   deploy exit code; detail/check tooltip comes from merge_detail, merge_checks,
   deploy_detail. The List State cell appends the same delivery summary. Open API hides
   deploy command/output and merge poll internal fields.
6. **Preserve contract.** Active-first default, counted shelves, URL-first `show`, card
   state contract (Done outcome + Next-step row, no Edit on Done), keyboard/More access,
   and token-gated mutations remain unchanged. No new Python/browser dependencies.

## Non-goals

- No pagination/virtualization, no server-side filtering, no changing ticket status on
  archive, no real-time merge log streaming.
