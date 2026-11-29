# Backlink UX and safe attachment opening

Research for the 268 px note sidebar and `/api/attachments`; the shipped view uses a filter + 25-item
window + `Show more`, a token-guarded attachment route, and a new-tab/download preview.

## 1. Hundreds of backlinks: filter + "Show more"

**Recommendation: filter field + a fixed window of 25–50 + "Show more". Not pagination, not
virtualization.**

- Obsidian's Backlinks plugin reduces with a filter field, collapsible groups and sort order, and
  documents no page controls (Obsidian Help, *Backlinks* → "Show backlinks").
- Pagination spends chrome on page numbers in a 268 px column and drops scroll position; with ≤400
  items in `state.graph` it buys nothing.
- Virtualization is the costly option: once the set is not fully in the DOM, items need
  `aria-setsize`/`aria-posinset` (WAI-ARIA 1.2, *aria-setsize*), plus manual focus handling, and
  off-screen rows vanish from browser find. 400 rows is not a DOM problem.
- DOM order must equal visual order so sequential focus preserves meaning (WCAG 2.2 SC 2.4.3
  *Focus Order*); after "Show more", focus the first new link, or the appended rows sit before the
  focused button and Tab skips them.
- Use `<input type="search">` with a real `<label>`. `incremental` is a WebKit/Blink extension and
  `search` events are rate-limited, so listen to `input` (MDN *`<input type=search>`* → incremental;
  §Differences between search and text types).
- Escape and the native × are browser-specific ("some browsers show a cross icon … in Chrome this
  action is also triggered when pressing escape"), so keep a visible **Clear** control (MDN, same §).
- Rows are ~16 px tall with 3 px gaps, so 24 px circles overlap and the spacing exception does not
  apply; give each `min-height: 24px` (WCAG 2.2 SC 2.5.8 *Target Size (Minimum)*, Spacing).
- Put the count in `role="status"` — WCAG's example is "5 results returned" (SC 4.1.3 *Status
  Messages*, Examples). Keep the heading count (`Backlinks (12)`) static so it is not announced twice.

## 2. List, listbox, or table

**A `<ul>` of buttons/links, as built.** APG: a listbox "does not provide an accessible way to
present a list of interactive elements, such as links, buttons, or checkboxes" (WAI-ARIA APG,
*Listbox Pattern*, About). A `<table>` "represents tabular data … rows and columns of cells
containing data" (MDN *`<table>`*); backlinks have one column and no headers, so a table invents
relationships that do not exist (SC 1.3.1 *Info and Relationships*).

## 3. Attachments: open, don't execute

**Serve a whitelist; never render attacker-controlled HTML/SVG/JS.**

- `Content-Disposition: inline` only for `application/pdf`, `text/plain`, png/jpeg/gif/webp;
  `attachment` for everything else, quotes stripped from `filename` (MDN *Content-Disposition* →
  Syntax, filename). `_send_attachment` already does this.
- Always send `X-Content-Type-Options: nosniff` with a declared type: `text/plain` + nosniff is not
  reinterpreted as HTML (MDN *X-Content-Type-Options* → nosniff).
- **Token + XSS.** `X-Board-Token` rides only on `fetch`, not `<a href>`/`<img src>`, which is why
  `openAttachment` fetches then navigates. But a blob URL carries its creator's origin
  (`blob:<origin>/<uuid>`, MDN *Blob URL* → Syntax), and `window.open('', '_blank')` without
  `noopener` leaves `window.opener` reachable (MDN *`Window.open`* → noopener). `fetch` ignores
  `Content-Disposition`, so an uploaded `.html` becomes a same-origin document that can read the
  injected `<meta name="board-token">` and call the API. Fix: build preview blobs with a forced safe
  type (`text/plain;charset=utf-8` or an allowlisted image/PDF type), pass `noopener`, and for other
  files use `new Blob([data], {type: 'application/octet-stream'})` with `<a download>` (honoured for
  same-origin and `blob:` URLs, MDN *`<a>`* → download) or a short-lived signed URL.
- **Modal vs tab.** `<dialog>` for images and text: focus contained, no new origin, `alt` names the
  image (SC 1.1.1), body in `<pre>` via `textContent` with `tabindex="0"`, truncated. PDFs in a new
  tab — the browser viewer needs width and keeps zoom/print. Copy the note dialog's return-focus-on-
  close. Keep the absolute-path + `T3_ATTACHMENTS_DIR` containment check already in
  `_send_attachment`.

**Implemented note:** the board opens allowlisted images, PDF and plain text in a fetched new tab with
`opener` cleared; arbitrary files are downloaded. A `<dialog>` preview for images/text is the next
refinement, not a requirement for safe opening.

## 4. Copy and states

| State | Copy | Notes |
|---|---|---|
| Count | `Showing 25 of 312 backlinks.` | `role="status"`, polite |
| Filtered | `Showing 25 of 47 matching (312 total).` | reset window per keystroke |
| Empty filter | `No backlinks match "foo".` + **Clear filter** | never a dead end |
| No backlinks | `No backlinks` | current string, keep |
| More | `Show 25 more` / `Show 22 more` | `hidden` when exhausted |
| Loading | `Loading note…` | status region, stable height |
| Error | `Could not load this note: <message>.` + **Retry** | `role="alert"` |

The filter label `Search backlinks` is visually hidden (SC 3.3.2 *Labels or Instructions*); the clear
control is labelled, not icon-only (1.1.1); counts are real text.

## Sources

- Obsidian Help, *Backlinks*: https://help.obsidian.md/plugins/backlinks (§Show backlinks)
- MDN, *`<input type=search>`*: https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/input/search
- MDN, *Content-Disposition*: https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Disposition
- MDN, *X-Content-Type-Options*: https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/X-Content-Type-Options
- MDN, *Blob URL*: https://developer.mozilla.org/en-US/docs/Web/URI/Reference/Schemes/blob
- MDN, *`Window.open`*: https://developer.mozilla.org/en-US/docs/Web/API/Window/open
- MDN, *`<a>`*: https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/a
- MDN, *`<table>`*: https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/table
- W3C WAI-ARIA 1.2, *aria-setsize*: https://www.w3.org/TR/wai-aria-1.2/#aria-setsize
- W3C APG, *Listbox Pattern*: https://www.w3.org/WAI/ARIA/apg/patterns/listbox/
- WCAG 2.2 Understanding: 1.1.1 https://www.w3.org/WAI/WCAG22/Understanding/non-text-content.html ·
  1.3.1 https://www.w3.org/WAI/WCAG22/Understanding/info-and-relationships.html ·
  2.4.3 https://www.w3.org/WAI/WCAG22/Understanding/focus-order.html ·
  2.5.8 https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html ·
  3.3.2 https://www.w3.org/WAI/WCAG22/Understanding/labels-or-instructions.html ·
  4.1.3 https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html
