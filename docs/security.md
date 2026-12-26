# Security and threat model

The board is a single-user control plane on a private tailnet. It has no accounts, cookies or
multi-tenant data. Security still matters: the board can read and write tickets, read the vault, open
attachments, and run a test command on this machine.

## Assets

| Asset | Why it matters |
|---|---|
| Board token (`board.env`) | Writes, filesystem listing, attachments, brain note bodies |
| T3 database and CLI | Project/thread history, ability to start agent runs |
| Ticket database and reports | Context, proof, review findings, local paths |
| Attachments folder | PRDs, screenshots, private files |
| `~/brain` vault and brain CLI | Private notes and links |
| Test and deploy execution | Arbitrary shell commands chosen by the ticket/agent or configured project owner |
| Telegram bot token and allowlist | Remote command channel |

## Trust boundaries

- **Tailnet HTTP**: the board binds the Tailscale interface, never `0.0.0.0`. Anyone on the tailnet can
  reach the read routes; the token protects mutations, filesystem, attachments and brain routes.
- **Browser → board**: the token is embedded in the page `<meta>` and sent as `X-Board-Token`; every
  changing request is token-checked. The page has no third-party scripts.
- **Board → T3**: T3's `statev2.sqlite` is opened read-only; T3 owns projects, threads and runs.
- **Board → brain**: the brain CLI is invoked with an argument vector, `shell=False`, a minimal
  environment, a timeout and a vault-containment check.
- **Browser → uploaded files**: attachment paths are untrusted; only files inside
  `T3_ATTACHMENTS_DIR` are served, with `nosniff` and a safe inline/download policy.
- **Ticket/agent output**: Markdown is escaped by the server before the preview; review findings use the
  same renderer. Raw Markdown is displayed as text.
- **Telegram**: only allowlisted chat ids are answered; Telegram content is untrusted input to the T3
  bridge.

## Controls in place

- Constant-time token comparison (`hmac.compare_digest`).
- Per-process rate limits for ticket answers (30/min), watcher runs (10/min) and attachment uploads
  (60/min per client address), returning `429` instead of running the expensive operation.
- Board scripts and styles run under a per-response CSP nonce; neither `script-src` nor `style-src`
  accepts `unsafe-inline`, and the pages carry no inline `style=` attributes. The static guide page
  carries the same nonce because it goes through the same HTML path. `style-src` is nonce plus one
  exact vendor stylesheet hash (`sha256-pgvDUBa4IjFA2yuSJ2cqcyxmNYJMborsd0ORcRv9vw8=`): the pinned
  Cytoscape 3.35.0 runtime injects `.__________cytoscape_container { position: relative; }` into
  `<head>` with no hook for a nonce, so that one text is allowed by hash instead of loosening the
  directive. Any other inline style is still blocked.
- Security headers on every response: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, a restrictive `Content-Security-Policy` (self-hosted scripts/styles,
  no framing, no object/embed), and a permissions policy.
- No CORS headers; the page is same-origin only.
- Attachments: 20 MB upload cap, 50 MB read cap, filename sanitisation, containment and symlink-escape
  checks, HTML/XML/SVG never inline, `Content-Disposition`, `nosniff`, Unicode filename encoding.
- Attachments open in an in-app preview dialog for images and text; PDFs use a new tab and other files
  download. HTML is never rendered on the board origin.
- Brain: token required even when the board is otherwise tokenless, path traversal/symlink rejection,
  argument-vector invocation, timeout, minimal environment.
- Markdown: server-side escaping before any HTML preview; no client `innerHTML` for note bodies.
- The board is read-only against T3 and the vault; deletion keeps reports and audit events.
- Secrets stay in mode-600 files outside the repository; tests use temp paths and fake CLIs.

## Residual risks and rules

1. **Tokenless mode is for local development only.** When no token is configured, the board treats
   requests as authorized, including attachments. Never expose a tokenless board on a tailnet/LAN.
2. **Read routes are tailnet-readable.** Do not put the board on a public interface. Tailscale is the
   access boundary; the token is not an authentication system for reads.
3. **Test commands are shell execution by design, with host-wide reach.** `test_cmd` and automatic
   discovery (the `TEST COMMAND:` line a dev thread returns) run through `shell=True` in the project
   directory as the user that owns `t3-watcher`, with no sandbox, no privilege drop and no namespace.
   Concretely, a ticket's test command can:
   - **touch any file that user can**: not just the project, but SSH keys, `board.env`, the ticket
     database, the vault and the other checkouts;
   - **reach every process that user owns**: the command is a child of the watcher, so it can signal or
     replace the board and the bridge. The 1800 s `TEST_TIMEOUT` bounds wall time and kills the shell,
     not necessarily its grandchildren;
   - **consume the whole host**: CPU, memory, `/tmp` and the uplink are shared with the board and the
     watcher, so one runaway test can make the control plane unresponsive or the disk full. Nothing
     limits its size;
   - **read the watcher's environment**, so any secret exported into that unit is visible to it.
   Treat `test_cmd` exactly like `ssh` access as this user. Only use trusted projects and agents, keep
   the board token private, and use approval gates for sensitive work.

   **Opt-in deploy commands have the same shell reach.** When `deploy.enabled=true`, `deployCmd`,
   `verifyCmd` and `rollbackCmd` from the owner's config run through a shell in the project directory
   as the watcher user, with the same files/process/network access as the watcher. Deploy defaults off,
   high-risk/protected paths never deploy, and the commands must be owner-trusted scripts. Their
   bounded/sanitized output is stored in the report and evidence manifest (and reports are readable on
   the tailnet), so deploy commands must never print secrets; secrets belong in the service environment
   or an owner-managed secret mechanism, not in config or logs. The open `/api/tickets` API hides
   `deploy_command`/`deploy_output`, but that does not make report files public-safe.

   **Optional resource limits — documented, not implemented.** The watcher applies no resource limit and
   nothing in this repository wraps `test_cmd`; the command runs as written. If you want a ceiling, put
   it in the ticket's own command as a transient scope:

   ```bash
   systemd-run --user --scope -p MemoryMax=4G -p CPUQuota=200% -p TasksMax=512 -- make test
   ```

   `--scope` matters: the command runs in a transient unit but stays in the caller's process tree, so
   `subprocess.run` still sees the real exit code and the test stage keeps deciding from exit codes. A
   transient *service* (`systemd-run` without `--scope`) returns as soon as the job is queued, which
   would make every test look like a pass. `MemoryMax` kills the scope at the limit (exit 137, so the
   ticket blocks instead of passing), `CPUQuota` only throttles, and `TasksMax` caps forks. This is a
   guard rail against accidents, not a sandbox: the command still runs as your user with your files.
4. **Rate limits are per process and per client address.** They are a guard rail, not a shared store.
   A token holder can still trigger expensive work; do not share the token. Stop automation if the
   host is compromised.
5. **Attachment previews are plaintext on disk.** The state folder is protected by the OS account, not
   encryption at rest. Do not store secrets in attachments.
6. **HTTP on the tailnet.** Tailscale encrypts transport; do not port-forward the board to the public
   internet. HSTS is not set because the board is HTTP.
7. **Images and text use the in-app preview dialog; PDFs and arbitrary files leave the page.** Images and
   plain text are rendered by the board from a safe blob, PDFs open in a new browser tab, and any other
   type downloads. Obsidian URIs depend on the local handler.
8. **No multi-user authorization model.** The board is intentionally single-user; there is no per-user
   ownership check.

## Verification

- `tests/test_board.py` covers token `401`, attachment containment/symlink/Unicode/HTML download, header
  presence, brain path rejection and proxy failures.
- `tests/test_docs.py` checks the public setup links.
- Manual checks: `curl` a write route without the token, attempt traversal, upload an HTML file, and
  inspect response headers. Browser E2E checks that CSP does not break the board, graph, reports or
  attachments.
