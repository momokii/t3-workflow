# Security policy

`t3-workflow` is a single-user control plane for [T3 Code](https://github.com/pingdotgg/t3code): it
owns a ticket queue, runs a test command, starts agent threads and pushes a release branch. The board
can read and write tickets, read the vault, open attachments and execute a test command on the host,
so a security report about it is taken seriously. The threat model, the assets and the controls
already in place are in [docs/security.md](docs/security.md).

## Supported versions

Only the latest commit on `main` receives security fixes. There are no maintained release branches,
no backports, and no fixed support window; a fork or a locally modified checkout is the fork owner's
responsibility.

| Version | Supported |
|---|---|
| `main` (latest commit) | Yes |
| Older commits, tags, forks and local modifications | No |

## Reporting a vulnerability

Report privately through GitHub Security Advisories:

<https://github.com/momokii/t3-workflow/security/advisories/new>

That form is the only reporting channel. **Do not** open a public issue, pull request, discussion or
social-media thread for a suspected vulnerability, and do not post exploit details in one. This
project has no security email address and no personal address is published for reports.

A useful report contains:

- the affected route, file or module, and the commit you tested;
- what an attacker gains (read tickets, reports, attachments or vault notes; write to the database;
  start a thread; run a command; bypass the board token);
- the reproduction steps and the expected versus observed behaviour;
- for board findings, the request and the relevant response headers.

Redact board tokens, Telegram bot tokens and chat ids, note bodies and absolute personal paths.

There is no bug bounty and no paid program.

## Scope

In scope:

- `board/server.py` and the board UI: token checking on writes, attachment containment, Second Brain
  path validation, CSP and security headers, rate limits, the Markdown renderer.
- `bridge/t3_bridge.py`: the Telegram allowlist, command parsing and the ticket commands it exposes.
- `tickets/`, `watcher.py` and `scripts/`: transitions, approvals, report generation, release and test
  execution, where they cross a trust boundary.
- This repository's deployment files: `deploy/`, `Dockerfile`, `docker-compose.yml` and the CI
  workflow.

## Out of scope

These are documented trust assumptions, not vulnerabilities. A report is in scope only if it shows
those assumptions being broken.

1. **A tokenless board on a shared network.** Running without `T3_BOARD_TOKEN` is a local-development
   mode; it is never supported on a tailnet, LAN or public interface.
2. **Read routes are reachable from the tailnet.** That is the access boundary. "A tailnet peer can
   read `GET /api/tickets`" is by design; "a tailnet peer can write without the token" is a finding.
3. **Arbitrary command execution from a ticket.** `test_cmd` and automatic test discovery run through
   a shell as the service user on purpose. Creating such a ticket, or directing an agent to create
   one, is an authorized action, not an escalation.
4. **A compromised trusted dependency or account.** T3 Code, the Telegram bot token, the brain CLI and
   vault, the OS account, the tailnet itself and the git remote are trusted. Their compromise, and
   anything that already requires the board token or local shell access, is out of scope.
5. **Denial of service by an authorized user.** Rate limits are a per-process guard rail; a token
   holder can still trigger expensive work.
6. **Transport and hosting.** The board is HTTP on the tailnet and is not meant for the public
   internet; missing HSTS, a missing TLS certificate or a port-forward to the board is a deployment
   mistake, not a bug in this repository.
7. **Third-party services.** Issues in GitHub, Telegram, Tailscale or T3 Code belong with those
   projects. The vendored `board/static/vendor/cytoscape.min.js` (MIT, version pinned) is reported
   here, but upstream findings should also go to Cytoscape.js.
8. **Requests that are not security reports.** Feature requests, license questions, dependency-version
   bumps and general bugs belong in the normal issue tracker.

## Response

This is a single-maintainer project: responses are best effort, with no service-level agreement and
no guaranteed deadline. Every advisory report is read and acknowledged as soon as practical, and a
confirmed issue is fixed on `main` and described in the advisory. Please allow reasonable time for a
fix before publishing details, and coordinate the disclosure date in the advisory thread.

If a report is declined as out of scope, the reason references the list above.
