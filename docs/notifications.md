# Notifications and failure alerts

There are two independent notification paths. The **Telegram bridge** tells the owner what the
ticket queue is doing; **systemd `OnFailure`** sends one message when a long-running unit fails. The
bridge is optional; the systemd alert is part of the unit installation.

## Telegram bridge

The bridge is the two-way channel to the ticket queue. It uses long polling, so it needs no public
webhook, and it accepts only chat ids in `telegram.allowChatIds`
(`bridge/t3_bridge.py:54-112`, `docs/installation.md#8-optional-telegram-bridge`).

Configuration:

- primary: `~/.config/t3-bridge/config.json` (mode `600`), copied from
  `bridge/config.example.json`;
- **failure-alert notifier**: `~/.config/t3-wa-notify/config.json` with
  `{"telegram":{"botToken":"…","chatId":"…"}}`; the bridge can fall back to this file when its own
  token is empty, and `scripts/alert.py` always reads it. Create it with mode `600`:
  ```bash
  install -d -m 700 "$HOME/.config/t3-wa-notify"
  printf '%s\n' '{"telegram":{"botToken":"<BOT_TOKEN>","chatId":"<CHAT_ID>"}}' \
    > "$HOME/.config/t3-wa-notify/config.json"
  chmod 600 "$HOME/.config/t3-wa-notify/config.json"
  ```
- fallback credentials: `~/.config/t3-wa-notify/config.json`, read only when the bridge config has no
  bot token (`bridge/t3_bridge.py:95-108`);
- the same fallback is what `scripts/alert.py` uses, so one credential file can serve both.

What it sends:

- **Ticket approvals**: a new pending approval is announced once per approval id
  (`bridge/t3_bridge.py:565-589`). `/approve <id>` and `/reject <id>` decide the **ticket** approval;
  the decision is recorded in the store and audit log (`:355-377`).
- **State changes**: a ticket that starts work, a review verdict, and a finished ticket are announced;
  a finished ticket sends its readable report page as a Telegram document when it is readable
  (`bridge/t3_bridge.py:644-700`).
- **Reports**: `/report <ticket>` uploads the saved report; a missing or unreadable report is logged
  as `report not sent: …`, never silently treated as delivered.
- **Audit**: every command and decision is appended to
  `~/.local/state/t3-bridge/audit.jsonl` (`bridge/t3_bridge.py:88-93`).

The bridge does **not** answer T3's own approval requests. T3 0.1.9 has no CLI for that, so those
requests stay in the T3 UI; the bridge only notifies (`bridge/t3_bridge.py:16-17`).

Commands are listed in [README.md](../README.md#from-telegram) and
[docs/usage.md](usage.md). Start it with the systemd unit (`systemctl --user enable --now t3-bridge`)
or the compose `automation` profile; never run both against the same bot token.

## Unit-failure alerts

Every long-running unit sets `OnFailure=t3-alert@%N.service` in the `[Unit]` section
(`deploy/t3-board.service.in`, `deploy/t3-watcher.service.in`, `deploy/t3-bridge.service.in`). The
template runs `scripts/alert.py <unit>`, which reads the bot token and chat id from
`~/.config/t3-wa-notify/config.json` and sends:

```text
⚠️ <unit> failed. Check: journalctl --user -u <unit> -n 50
```

`OnFailure` must be in `[Unit]`; systemd ignores it under `[Service]`. The backup service and timer
carry the same alert, so a failed snapshot is visible too.

Verify the wiring without waiting for a crash:

```bash
systemctl --user show t3-board -p OnFailure
systemctl --user list-units 't3-alert@*' --all
test -r ~/.config/t3-wa-notify/config.json && echo "notifier config: OK"
python3 scripts/alert.py t3-board        # sends one real test message
```

The last command is a live notification; use it deliberately. The alert script never retries or
restarts anything.

## Docker

The compose deployment does **not** run systemd `OnFailure` alerts. Compose restarts a failed
container (`restart: unless-stopped`), but no process sends a Telegram message for that restart, and
`t3-alert@.service` is not part of the image. What still works in Docker:

- the bridge, when the `automation` profile is running, sends ticket approvals, state changes and
  reports;
- the bridge config and its state/audit directory are mounted into the container
  (`~/.config/t3-bridge` read-only, `~/.local/state/t3-bridge` read-write), so `/approve`, the audit
  log and `tickets/cli.py backup` see the same data as the host;
- `docker compose ps` and `curl /healthz` are the liveness checks.

For crash alerts, either run the systemd deployment instead, or monitor the container from the host
(for example a systemd timer that checks `docker compose ps --status running` and calls
`scripts/alert.py`). Do not run the compose and systemd watcher/bridge at the same time.

## If no alert arrives

| Symptom | Check | Fix |
|---|---|---|
| `t3-alert@…` failed, `notifier config is missing` | `test -r ~/.config/t3-wa-notify/config.json` | create it with the schema above and mode `600` |
| `send failed: Temporary failure in name resolution` | `getent hosts api.telegram.org` | restore host DNS/network and re-run the failed unit; the alert script does not retry |
| `t3-alert@…` did not fire at all | `systemctl --user show <unit> -p OnFailure` | `OnFailure` must be in `[Unit]`; re-render the units with `deploy/install.sh` |
| Docker crash produced no message | `docker compose ps` | compose has no `OnFailure`; use the systemd path or a host monitor (see [docker.md](docker.md#notifications)) |

## Verification

```bash
# bridge can parse commands without touching Telegram
python3 bridge/t3_bridge.py --selftest

# the unit has the alert hook
systemctl --user show t3-watcher -p OnFailure

# the audit is readable and append-only
tail -n 5 ~/.local/state/t3-bridge/audit.jsonl
```

For Docker, after `docker compose up -d --profile automation`:

```bash
docker compose ps
docker compose exec t3-bridge python3 bridge/t3_bridge.py --selftest
docker compose exec t3-bridge sh -c 'tail -n 5 ~/.local/state/t3-bridge/audit.jsonl'
```

A missing bridge config or notifier config is a setup error, not a queue failure: the board and
watcher keep running, and the error is logged. See [operations.md](operations.md#services-at-a-glance)
for the unit checks and [docker.md](docker.md#notifications) for the container caveat.
