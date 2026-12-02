# Hardening plan: production follow-up

This is the bounded follow-up to `docs/security.md` and the “Recommendations now” review. It is
deliberately limited to controls that improve the running board without changing the ticket model.

## Scope

### 1. Nonce-based CSP

- The board page keeps inline scripts, so replace `script-src 'unsafe-inline'` with a per-response
  nonce while keeping `style-src 'unsafe-inline'` for the existing inline styles.
  > **Superseded:** the production-readiness branch (Task 6) removed the style exception too — `style-src`
  > is now `'self' 'nonce-…'` as well. See `docs/security.md`.
- The page, JSON, static JS and attachments all keep the same security headers.
- Acceptance: the page response contains a CSP with a nonce, every board `<script>` carries it, the
  board and graph still load in a browser, and no console CSP errors appear.

### 2. Bounded in-memory rate limits

- Limit expensive mutation routes per client: ticket answers, watcher runs and attachment uploads.
- The limiter is per process (the board is one process) and keyed by client address; a rejected request
  gets `429` and does not run the expensive operation.
- Acceptance: a configured low limit returns `429` on the next request, tests reset the limiter, and
  the normal board flow is unaffected.

### 3. Attachment preview dialog

- Images and text open in an in-app dialog with `alt`/`<pre>` and a close button; PDFs keep a new-tab
  viewer; arbitrary files download. No HTML is rendered in the board origin.
- Acceptance: uploaded text/image previews open and close, focus returns, HTML still downloads, and
  the dialog is responsive at 320/390/768/1440.

## Out of scope

- History rewrite/force-push.
- A shared rate-limit store or multi-user authorization.
- Modal PDF viewing.
- Splitting the single-page board JS.
- Live model-driven discovery in CI.

## Test plan

- `tests/test_board.py`:
  - CSP nonce is present, `unsafe-inline` is absent from `script-src`, and every inline script has the
    nonce.
  - A low `Handler.rate_limits` value returns `429` for a repeated attachment upload, and the limiter
    can be cleared.
  - Existing headers, token, attachment containment, Unicode filename, HTML download and report tests
    stay green.
- Browser E2E (manual in this environment):
  - board, Second Brain, graph, report and attachment preview with the nonce CSP;
  - text/image preview dialog, close/focus;
  - responsive widths 320/390/768/1024/1440.
- `make check` and a fresh clone are the release gate.

## Acceptance

All controls in scope are implemented, tests pass, docs (`security.md`, `usage.md`, `guide.html`) are
updated, and the changes are committed and pushed. No forced history operation is performed.
