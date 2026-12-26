#!/usr/bin/env python3
"""Local Kanban board for the ticket store.

    python3 board/server.py [--host 127.0.0.1] [--port 8787] [--token SECRET]

Serves one page with drag-and-drop plus a per-card "move" control. The control is
not a fallback nicety: WCAG 2.2 SC 2.5.7 requires that any drag action also be
possible with a single pointer and no dragging.

Read endpoints are open on the bound interface; the move endpoint requires the
token when one is configured.
"""

from __future__ import annotations

import argparse
from collections import deque
import hmac
import html
import secrets
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from catalog import CatalogError, load_catalog_cached, resolve_selection  # noqa: E402
from project_test import detect_test_command_info  # noqa: E402
import workspace  # noqa: E402
import next_step as next_step_lib  # noqa: E402
from textutil import strip_control  # noqa: E402
from store import (  # noqa: E402
    CONFIG_PATH,
    DB_PATH,
    STATUSES,
    TRANSITIONS,
    TicketError,
    TicketStore,
    load_config,
    markdown_to_html,
    project_defaults,
)

STATIC = Path(__file__).resolve().parent / "static"


def public_next_step_reason(reason: str) -> str:
    """Sanitize a Done unavailable reason for the open GET /api/tickets projection.

    Reasons are computed from host workspace state; never leak absolute project paths or dirty
    workspace filenames (those remain available only through token-gated routes).
    """
    clean = strip_control(reason or "").strip()
    clean = re.sub(
        r"workspace dirty before claim \([^)]*\)",
        "workspace is dirty; clean it before Next step",
        clean,
        flags=re.IGNORECASE,
    )
    clean = re.sub(
        r"project directory is missing: [^;]+",
        "project directory is missing",
        clean,
        flags=re.IGNORECASE,
    )
    return clean[:400]

# The pinned Cytoscape 3.35.0 runtime injects one `<style>` element into <head> without any hook to
# add a nonce, so `style-src` allows that exact inline text by hash instead of `unsafe-inline`.
# Hash of `.__________cytoscape_container { position: relative; }` from
# board/static/vendor/cytoscape.min.js — regenerate if the vendored file is ever replaced.
CYTOSCAPE_STYLESHEET_HASH = "'sha256-pgvDUBa4IjFA2yuSJ2cqcyxmNYJMborsd0ORcRv9vw8='"

# The opening of an inline-able tag, and the CSP `nonce` attribute on its own (not
# `data-nonce=`). Matched as bytes: report bodies are whatever the store rendered.
_HTML_TAG_OPEN = re.compile(rb"<(?:script|style)")
_HTML_NONCE_ATTRIBUTE = re.compile(rb"(?<![\w-])nonce\s*=")


def tag_with_nonce(raw: bytes, nonce: str) -> bytes:
    """Insert `nonce="..."` into every `<script>` and `<style>` tag of an HTML body.

    Styles and scripts are nonce-only in the CSP, so each such tag needs the nonce of the
    response that carries it. A tag that already declares a `nonce` is left alone: a second
    attribute of the same name is a duplicate the browser drops, taking the element's other
    attributes with it, and would not match the nonce in the header either.
    """
    attribute = f' nonce="{nonce}"'.encode()
    insertions = []
    for match in _HTML_TAG_OPEN.finditer(raw):
        end = raw.find(b">", match.end())
        # A cut-off tag has no closing `>`, so it cannot already carry the attribute.
        if end != -1 and _HTML_NONCE_ATTRIBUTE.search(raw[match.end():end]):
            continue
        insertions.append(match.end())
    if not insertions:
        return raw
    parts, cursor = [], 0
    for position in insertions:
        parts.append(raw[cursor:position])
        parts.append(attribute)
        cursor = position
    parts.append(raw[cursor:])
    return b"".join(parts)


# Names only, token-guarded, and never these trees: virtual filesystems and the
# directories whose listing is nobody's business on a tailnet page.
FS_BLOCKED_ROOTS = ("/proc", "/sys", "/dev", "/root", "/boot", "/run")


T3_DB = Path.home() / ".t3/userdata/statev2.sqlite"
CATALOG_DIR = Path.home() / ".t3/caches"
BACKUPS_DIR = Path.home() / ".local/state/t3-workflow/backups"
METRICS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
BACKUP_STAMP_FORMAT = "%Y%m%d-%H%M%S"
STARTED_AT = time.monotonic()


def brain_vault_path(value: str | Path | None = None) -> Path:
    """An empty value must not turn into the current directory."""
    raw = str(value).strip() if value is not None else os.environ.get("BRAIN_VAULT", "").strip()
    return Path(raw).expanduser() if raw else Path.home() / "brain"


BRAIN_VAULT = brain_vault_path()
BRAIN_BIN = os.environ.get("BRAIN_BIN") or str(Path.home() / "brain/bin/brain")
BRAIN_CACHE_TTL = 10.0
BRAIN_REFRESH_MIN_SECONDS = 1.0
_BRAIN_CACHE: dict[str, tuple[float, dict | list]] = {}
_BRAIN_LAST_REFRESH: dict[str, float] = {}
_BRAIN_CACHE_LOCK = threading.Lock()


def project_test_command(config: dict, title: str, workspace_root: str) -> dict:
    """A project's configured default wins; otherwise read what the project declares."""
    configured = (project_defaults(config, title) or {}).get("test_cmd", "")
    if configured:
        return {"command": configured, "source": "project default", "needs_setup": False}
    return detect_test_command_info(Path(workspace_root))


def thread_snapshots(db_path: Path, thread_ids: list[str]) -> dict:
    """Latest run status and last turn item per thread, for the card's live line."""
    result: dict[str, dict] = {}
    ids = [thread_id for thread_id in thread_ids if thread_id]
    if not db_path.exists() or not ids:
        return result
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2)
        con.row_factory = sqlite3.Row
        try:
            con.execute("pragma query_only=ON")
            con.execute("pragma busy_timeout=200")
            unique = sorted(set(ids))
            subquery = " union all ".join("select ? as thread_id" for _ in unique)
            rows = con.execute(
                "select ids.thread_id as thread_id,"
                "  (select r.status from orchestration_v2_projection_runs r"
                "    where r.thread_id = ids.thread_id order by r.ordinal desc limit 1) as run_status,"
                "  (select t.type from orchestration_v2_projection_turn_items t"
                "    where t.thread_id = ids.thread_id order by t.ordinal desc limit 1) as last_type,"
                "  (select t.status from orchestration_v2_projection_turn_items t"
                "    where t.thread_id = ids.thread_id order by t.ordinal desc limit 1) as last_state,"
                "  (select t.updated_at from orchestration_v2_projection_turn_items t"
                "    where t.thread_id = ids.thread_id order by t.ordinal desc limit 1) as last_at"
                " from (" + subquery + ") ids",
                unique,
            ).fetchall()
            for row in rows:
                if row["run_status"] is None and row["last_type"] is None:
                    continue
                result[row["thread_id"]] = {
                    "status": row["run_status"] or "unknown",
                    "last_type": row["last_type"] or "",
                    "last_state": row["last_state"] or "",
                    "last_at": row["last_at"] or "",
                }
        finally:
            con.close()
    except sqlite3.Error:
        return result
    return result


def thread_log(db_path: Path, thread_id: str, messages: int = 12, activity: int = 20) -> dict:
    """The thread's recent messages and turn items, read through T3's indexes."""
    if not db_path.exists():
        return {"error": "the T3 database is missing"}
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2)
        con.row_factory = sqlite3.Row
        try:
            con.execute("pragma query_only=ON")
            con.execute("pragma busy_timeout=200")
            thread = con.execute(
                "select title, json_extract(payload_json,'$.modelSelection.model') as model"
                " from orchestration_v2_projection_threads where thread_id=?",
                (thread_id,),
            ).fetchone()
            if thread is None:
                return {"error": "the thread is not in T3"}
            run = con.execute(
                "select status from orchestration_v2_projection_runs"
                " where thread_id=? order by ordinal desc limit 1",
                (thread_id,),
            ).fetchone()
            run_count = con.execute(
                "select count(*) from orchestration_v2_projection_runs where thread_id=?",
                (thread_id,),
            ).fetchone()[0]
            rows = con.execute(
                "select role, created_at, json_extract(payload_json,'$.text') as text"
                " from orchestration_v2_projection_messages"
                " where thread_id=? order by created_at desc limit ?",
                (thread_id, messages),
            ).fetchall()
            items = con.execute(
                "select type, status, updated_at,"
                " json_extract(payload_json,'$.title') as title,"
                " json_extract(payload_json,'$.toolName') as tool"
                " from orchestration_v2_projection_turn_items"
                " where thread_id=? order by ordinal desc limit ?",
                (thread_id, activity),
            ).fetchall()
        finally:
            con.close()
    except sqlite3.Error as exc:
        return {"error": f"cannot read T3: {exc}"}
    return {
        "thread": {
            "title": thread["title"],
            "status": (run["status"] if run else "unknown"),
            "model": thread["model"] or "",
            "runCount": run_count,
        },
        "messages": [
            {"role": row["role"], "at": row["created_at"], "text": (row["text"] or "")[:4000]}
            for row in reversed(rows)
        ],
        "activity": [
            {"type": row["type"], "status": row["status"], "at": row["updated_at"],
             "title": row["title"] or "", "tool": row["tool"] or ""}
            for row in reversed(items)
        ],
    }


def brain_available(binary: str) -> tuple[bool, str]:
    resolved = binary if os.sep in binary else shutil.which(binary)
    if not resolved:
        return False, "the brain CLI is not executable"
    path = Path(resolved)
    if not path.exists() or not os.access(path, os.X_OK):
        return False, "the brain CLI is not executable"
    return True, ""


def brain_json(binary: str, vault: Path, args: list[str], timeout: float = 10.0) -> tuple[int, object]:
    """Run the brain CLI without a shell and return (status, payload).

    The board never imports brain internals and never parses wikilinks; this is the only seam.
    """
    ok, reason = brain_available(binary)
    if not ok:
        return 503, {"error": reason}
    env = {"BRAIN_VAULT": str(vault), "PATH": os.environ.get("PATH", "")}
    for key in ("HOME", "LANG", "LC_ALL", "TZ", "PYTHONUTF8", "PYTHONIOENCODING",
                "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        if key in os.environ:
            env[key] = os.environ[key]
    argv = [binary, *args]
    if "--json" not in args:
        argv.append("--json")
    try:
        proc = subprocess.run(
            argv,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env, shell=False,
        )
    except subprocess.TimeoutExpired:
        return 503, {"error": f"brain {args[0] if args else ''} timed out after {timeout:g}s"}
    except OSError as exc:
        return 503, {"error": f"brain unavailable: {type(exc).__name__}"}
    if proc.returncode != 0:
        detail = ((proc.stdout or "") + (proc.stderr or "")).strip().splitlines()
        message = detail[0] if detail else f"brain exited {proc.returncode}"
        # `brain get` uses exit 1 for a missing note and 2 for an ambiguous reference.
        # The path was validated first, so both mean "not a note the board can serve".
        not_found = bool(args) and args[0] == "get" and proc.returncode in (1, 2)
        return (404 if not_found else 503), {"error": message[:300]}
    try:
        return 200, json.loads(proc.stdout)
    except json.JSONDecodeError:
        return 503, {"error": f"brain {args[0] if args else ''} returned invalid JSON"}


def brain_cached(key: str, binary: str, vault: Path, args: list[str], refresh: bool,
                 timeout: float = 10.0) -> tuple[int, object]:
    key = f"{vault.resolve()}::{key}"
    now = time.monotonic()
    with _BRAIN_CACHE_LOCK:
        if refresh:
            last = _BRAIN_LAST_REFRESH.get(key, 0.0)
            if now - last < BRAIN_REFRESH_MIN_SECONDS:
                refresh = False
            else:
                _BRAIN_LAST_REFRESH[key] = now
        cached = _BRAIN_CACHE.get(key)
        if not refresh and cached and now - cached[0] < BRAIN_CACHE_TTL:
            return 200, cached[1]
    status, payload = brain_json(binary, vault, args, timeout=timeout)
    if status == 200:
        with _BRAIN_CACHE_LOCK:
            _BRAIN_CACHE[key] = (time.monotonic(), payload)
    return status, payload


def brain_note_path(vault: Path, raw: str) -> tuple[str, str]:
    """Validate a vault-relative note path; return (relative, error)."""
    if not raw or "\x00" in raw:
        return "", "empty note path"
    candidate = Path(raw)
    if candidate.is_absolute():
        return "", "absolute paths are not allowed"
    if any(part in ("..", ".") for part in raw.split("/")):
        return "", "path traversal is not allowed"
    parts = candidate.parts
    if any(part.startswith("-") for part in parts):
        return "", "note names may not start with a dash"
    if candidate.suffix.lower() != ".md":
        return "", "only .md notes are served"
    vault_resolved = vault.resolve()
    current = vault_resolved
    for part in parts:
        current = current / part
        if current.is_symlink():
            return "", "symbolic links are not served"
    try:
        resolved = (vault / candidate).resolve(strict=False)
    except OSError:
        return "", "invalid note path"
    if resolved != vault_resolved and vault_resolved not in resolved.parents:
        return "", "note path escapes the vault"
    return candidate.as_posix(), ""


def attachment_target(raw: str) -> Path | None:
    """Resolve a stored attachment and require it inside the attachment folder."""
    base = Path(os.environ.get("T3_ATTACHMENTS_DIR", Handler.attachment_dir)).expanduser().resolve()
    candidate = Path(raw).expanduser()
    if not raw or not candidate.is_absolute():
        return None
    try:
        resolved = candidate.resolve()
    except (OSError, ValueError):
        return None
    if resolved != base and base not in resolved.parents:
        return None
    return resolved if resolved.is_file() else None


def read_heartbeat(store_path: Path) -> dict | None:
    path = Path(store_path).with_name("watcher.json")
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        checked = datetime.fromisoformat(data["at"])
        # Parsed here, not after the guard: a malformed interval must not 500 the
        # health and metrics scraping paths.
        interval = int(data.get("interval") or 0)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, json.JSONDecodeError):
        return None
    if checked.tzinfo is None:
        # The watcher writes UTC; an old file without an offset is UTC too, not local time.
        checked = checked.replace(tzinfo=timezone.utc)
    age = max(0, int((datetime.now(timezone.utc) - checked).total_seconds()))
    data["ageSeconds"] = age
    if data.get("status") == "checking":
        data["stale"] = age > 2000
    else:
        data["stale"] = bool(interval and age > max(90, interval * 3))
    return data


def heartbeat_age_seconds(store_path: Path) -> int | None:
    heartbeat = read_heartbeat(store_path)
    return None if heartbeat is None else int(heartbeat["ageSeconds"])


def last_backup_age_seconds(directory: Path) -> int | None:
    """Age of the newest `tickets-<stamp>.sqlite`, or None when no snapshot exists.

    The stamp is UTC and carries no offset (the store writes it from
    `datetime.now(timezone.utc)`), so parse it as UTC instead of host local time.
    A name that does not carry the stamp is ignored, never guessed at.
    """
    try:
        names = list(Path(directory).glob("tickets-*.sqlite"))
    except OSError:
        return None
    newest = None
    for path in names:
        stamp = path.name[len("tickets-"):-len(".sqlite")]
        try:
            added = datetime.strptime(stamp, BACKUP_STAMP_FORMAT).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if newest is None or added > newest:
            newest = added
    if newest is None:
        return None
    return max(0, int((datetime.now(timezone.utc) - newest).total_seconds()))


@dataclass(frozen=True)
class BoardSnapshot:
    """One read of every aggregate `/healthz` and `/metrics` publish.

    Both endpoints render this same snapshot, so a number cannot reach one and go missing
    or stale in the other. Aggregates only: no path, title, prose or token.
    """

    status: str
    tickets: int
    summary: dict[str, int]
    heartbeat_age_seconds: int | None
    pending_approvals: int
    last_backup_age_seconds: int | None
    metrics: dict


def board_snapshot(store: TicketStore, store_path: Path, backup_dir: Path) -> BoardSnapshot:
    """The single aggregate read shared by `health_payload` and `metrics_text`."""
    summary = store.summary()
    return BoardSnapshot(
        status="ok",
        tickets=sum(int(count) for count in summary.values()),
        summary=summary,
        heartbeat_age_seconds=heartbeat_age_seconds(store_path),
        pending_approvals=len(store.pending_approvals()),
        last_backup_age_seconds=last_backup_age_seconds(backup_dir),
        metrics=store.metrics_summary(),
    )


def health_payload(store: TicketStore, store_path: Path, backup_dir: Path) -> dict:
    """The `/healthz` body, shared by GET and POST.

    Aggregate numbers only: the tailnet can read this route, so no path, title or
    token ever appears here. The key order is the documented JSON shape, so it is
    spelled out here rather than derived from the snapshot.
    """
    snapshot = board_snapshot(store, store_path, backup_dir)
    return {
        "status": snapshot.status,
        "tickets": snapshot.tickets,
        "summary": snapshot.summary,
        "heartbeat_age_seconds": snapshot.heartbeat_age_seconds,
        "pending_approvals": snapshot.pending_approvals,
        "last_backup_age_seconds": snapshot.last_backup_age_seconds,
    }


def _metric_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def metrics_text(store: TicketStore, store_path: Path, backup_dir: Path) -> str:
    """Prometheus exposition text: aggregate numbers only, never a path or a title.

    Same snapshot as `/healthz`, so the two routes cannot drift apart.
    """
    snapshot = board_snapshot(store, store_path, backup_dir)
    summary = snapshot.summary
    lines = [
        "# HELP t3_board_tickets Tickets in each lifecycle status.",
        "# TYPE t3_board_tickets gauge",
    ]
    for status in STATUSES:
        lines.append(
            f't3_board_tickets{{status="{_metric_label(status)}"}} {int(summary.get(status, 0))}'
        )
    for status in sorted(set(summary) - set(STATUSES)):
        lines.append(f't3_board_tickets{{status="{_metric_label(status)}"}} {int(summary[status])}')
    heartbeat = snapshot.heartbeat_age_seconds
    lines.extend((
        "# HELP t3_board_heartbeat_age_seconds Seconds since the watcher last wrote a heartbeat.",
        "# TYPE t3_board_heartbeat_age_seconds gauge",
    ))
    if heartbeat is not None:
        lines.append(f"t3_board_heartbeat_age_seconds {heartbeat}")
    lines.extend((
        "# HELP t3_board_pending_approvals Approvals still waiting for a decision.",
        "# TYPE t3_board_pending_approvals gauge",
        f"t3_board_pending_approvals {snapshot.pending_approvals}",
    ))
    backup = snapshot.last_backup_age_seconds
    lines.extend((
        "# HELP t3_board_last_backup_age_seconds Seconds since the newest ticket snapshot.",
        "# TYPE t3_board_last_backup_age_seconds gauge",
    ))
    if backup is not None:
        lines.append(f"t3_board_last_backup_age_seconds {backup}")
    metrics = snapshot.metrics
    lines.extend((
        "# HELP t3_workflow_events_total Lifecycle/stage events by kind.",
        "# TYPE t3_workflow_events_total counter",
    ))
    for kind, count in sorted((metrics.get("events") or {}).items()):
        lines.append(f't3_workflow_events_total{{kind="{_metric_label(kind)}"}} {int(count)}')
    lines.extend((
        "# HELP t3_workflow_eval_results Tickets by recorded eval result.",
        "# TYPE t3_workflow_eval_results gauge",
    ))
    for result, count in sorted((metrics.get("eval_results") or {}).items()):
        lines.append(f't3_workflow_eval_results{{result="{_metric_label(result)}"}} {int(count)}')
    lines.extend((
        "# HELP t3_workflow_auto_merge Tickets by auto-merge status.",
        "# TYPE t3_workflow_auto_merge gauge",
    ))
    for status, count in sorted((metrics.get("auto_merge") or {}).items()):
        lines.append(f't3_workflow_auto_merge{{status="{_metric_label(status)}"}} {int(count)}')
    lines.extend((
        "# HELP t3_workflow_reviewer_verdicts Reviewer verdicts by result.",
        "# TYPE t3_workflow_reviewer_verdicts gauge",
    ))
    for verdict, count in sorted((metrics.get("reviewer_verdicts") or {}).items()):
        lines.append(f't3_workflow_reviewer_verdicts{{verdict="{_metric_label(verdict)}"}} {int(count)}')
    lines.extend((
        "# HELP t3_workflow_retries_total Bounded retry events.",
        "# TYPE t3_workflow_retries_total counter",
        f"t3_workflow_retries_total {int(metrics.get('retry', 0))}",
        "# token/cost is not exposed by the current provider path; no value is exported.",
        "# HELP t3_workflow_blocked_tickets Tickets currently blocked.",
        "# TYPE t3_workflow_blocked_tickets gauge",
        f"t3_workflow_blocked_tickets {int(metrics.get('blocked', 0))}",
        "# HELP t3_workflow_attempts_total Attempt counters summed from tickets.",
        "# TYPE t3_workflow_attempts_total counter",
        f't3_workflow_attempts_total{{kind="dev"}} {int(metrics.get("dev_attempts_total", 0))}',
        f't3_workflow_attempts_total{{kind="test"}} {int(metrics.get("test_attempts_total", 0))}',
        "# HELP t3_workflow_wall_seconds_total Wall-clock seconds recorded at release.",
        "# TYPE t3_workflow_wall_seconds_total counter",
        f"t3_workflow_wall_seconds_total {int(metrics.get('wall_seconds_total', 0))}",
        "# HELP t3_workflow_false_accept_total Manual reviewer false-accept evidence.",
        "# TYPE t3_workflow_false_accept_total counter",
        f"t3_workflow_false_accept_total {int(metrics.get('false_accept', 0))}",
    ))
    uptime = max(0, int(time.monotonic() - STARTED_AT))
    lines.extend((
        "# HELP t3_board_uptime_seconds Seconds since this board process started.",
        "# TYPE t3_board_uptime_seconds gauge",
        f"t3_board_uptime_seconds {uptime}",
        "",
    ))
    return "\n".join(lines)


def t3_projects(db_path: Path) -> list[dict]:
    if not db_path.exists():
        return []
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "select project_id, title, workspace_root from projection_projects "
            "where deleted_at is null order by lower(title)"
        ).fetchall()
    finally:
        con.close()
    return [dict(row) for row in rows]


def t3_threads(db_path: Path, limit: int = 200) -> list[dict]:
    """The most recent T3 threads, so existing work can be adopted as a ticket."""
    if not db_path.exists():
        return []
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            """
            select t.thread_id, t.title, t.created_at,
                   p.title as project, p.workspace_root,
                   (select r.status from orchestration_v2_projection_runs r
                     where r.thread_id = t.thread_id order by r.ordinal desc limit 1) as status
            from orchestration_v2_projection_threads t
            left join projection_projects p on p.project_id = t.project_id
            order by t.created_at desc
            limit ?
            """,
            (limit,),
        ).fetchall()
    finally:
        con.close()
    return [dict(row) for row in rows]


class RateLimiter:
    """A small per-process limiter for expensive mutations; single-user board, one process."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()

    def allow(self, key: str, limit: int, window: float) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= window:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(now)
            return True


class Handler(BaseHTTPRequestHandler):
    store_path = DB_PATH
    config_path = CONFIG_PATH
    t3_db_path = T3_DB
    catalog_dir = CATALOG_DIR
    brain_vault = BRAIN_VAULT
    brain_bin = BRAIN_BIN
    brain_timeout = 10.0
    timeout = 30  # socket read/write timeout: a stalled client cannot pin a request thread
    token = ""
    inject_token = True
    max_upload_bytes = 20 * 1024 * 1024
    max_json_bytes = 1_000_000
    attachment_dir = str(Path.home() / ".local/state/t3-workflow/attachments")
    backup_dir = str(BACKUPS_DIR)
    rate_limiter = RateLimiter()
    rate_limits = {"answer": (30, 60), "watcher": (10, 60), "attachments": (60, 60), "next-step": (20, 60)}
    watcher_lock = threading.Lock()
    _csp_nonce = ""
    server_version = "t3-kanban/1.0"

    # ------------------------------------------------------------ helpers

    def _store(self) -> TicketStore:
        return TicketStore(Path(self.store_path), Path(self.config_path))

    def _backup_dir(self) -> Path:
        value = os.environ.get("T3_BACKUPS_DIR", "").strip()
        return Path(value).expanduser() if value else Path(self.backup_dir).expanduser()

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        # Styles and scripts are nonce-only: an inline `style=` attribute is a CSP
        # violation, so HTML responses carry a nonce and every tag uses a class instead.
        # Cytoscape (board/static/vendor/cytoscape.min.js, pinned 3.35.0) inserts its own
        # `<style id="__________cytoscape_stylesheet">` into <head> with no way to nonce it,
        # so `style-src` also allows that one exact stylesheet text by hash.
        nonce = f" 'nonce-{self._csp_nonce}'" if self._csp_nonce else ""
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; object-src 'none'; "
            "frame-ancestors 'none'; form-action 'self'; "
            "img-src 'self' data: blob:; font-src 'self'; "
            f"style-src 'self'{nonce} {CYTOSCAPE_STYLESHEET_HASH}; script-src 'self'{nonce}; "
            "connect-src 'self'; frame-src 'none'",
        )

    def _new_csp_nonce(self) -> str:
        """Create this response's nonce and remember it for the CSP header.

        Storing it on the handler is deliberate: the body is tagged before `_send`, whose
        headers are written by `_security_headers`, so the nonce has to travel on the
        instance. Call it once per HTML response, and only from `_nonced_html`.
        """
        self._csp_nonce = secrets.token_urlsafe(16)
        return self._csp_nonce

    def _nonced_html(self, raw: bytes) -> bytes:
        """Tag an HTML body with a fresh nonce, ready for `_send` as an HTML response."""
        return tag_with_nonce(raw, self._new_csp_nonce())

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)
        self._csp_nonce = ""  # a nonce belongs to one response: never advertise it again

    def _thread_log(self, thread_id: str) -> dict:
        return thread_log(Path(self.t3_db_path), thread_id)

    @staticmethod
    def _fs_listing(raw: str) -> tuple[int, dict]:
        """Names only, token-guarded, and never the trees nobody should list here."""
        home = Path.home().resolve()
        try:
            target = Path(raw or home).expanduser().resolve()
        except OSError as exc:
            return 400, {"error": str(exc)}
        text = str(target)
        if any(text == root or text.startswith(root + "/") for root in FS_BLOCKED_ROOTS):
            return 403, {"error": "a system path is not readable from the board"}
        if any(part.startswith(".") for part in target.parts[1:]):
            return 403, {"error": "hidden paths are not listed"}
        if not target.is_dir():
            return 404, {"error": "not a directory"}
        directories, files = [], []
        try:
            children = sorted(target.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
        except OSError as exc:
            return 400, {"error": str(exc)}
        for child in children:
            if child.name.startswith("."):
                continue
            try:
                if child.is_dir():
                    directories.append({"name": child.name, "path": str(child)})
                elif child.is_file():
                    files.append({"name": child.name, "path": str(child), "size": child.stat().st_size})
            except OSError:
                continue
        return 200, {
            "path": text,
            "parent": str(target.parent) if target != home else "",
            "home": str(home),
            "directories": directories,
            "files": files,
        }

    def _send_static(self, name: str) -> None:
        """Serve a file under `board/static/`, including subfolders such as `shots/`."""
        root = STATIC.resolve()
        target = (root / name).resolve()
        if root not in target.parents or not target.is_file():
            self._json(404, {"error": "not found"})
            return
        kind = (
            "text/html; charset=utf-8" if name.endswith(".html")
            else "image/svg+xml" if name.endswith(".svg")
            else "image/png" if name.endswith(".png")
            else "text/javascript; charset=utf-8" if name.endswith(".js")
            else "application/octet-stream"
        )
        body = target.read_bytes()
        if name.endswith(".html"):
            body = self._nonced_html(body)
        self._send(200, body, kind)

    def _send_attachment(self, raw: str) -> None:
        resolved = attachment_target(raw)
        if resolved is None:
            base = Path(os.environ.get("T3_ATTACHMENTS_DIR", self.attachment_dir)).expanduser().resolve()
            candidate = Path(raw).expanduser()
            if not raw or not candidate.is_absolute():
                self._json(400, {"error": "attachment path must be absolute"})
                return
            try:
                candidate = candidate.resolve()
            except (OSError, ValueError):
                candidate = None
            if candidate is None or (candidate != base and base not in candidate.parents):
                self._json(400, {"error": "attachment is outside the state folder"})
            else:
                self._json(404, {"error": "attachment not found"})
            return
        try:
            if resolved.stat().st_size > 50 * 1024 * 1024:
                self._json(413, {"error": "attachment is larger than 50 MB"})
                return
            data = resolved.read_bytes()
        except OSError:
            self._json(404, {"error": "attachment not found"})
            return
        kind, _ = mimetypes.guess_type(resolved.name)
        suffix = resolved.suffix.lower()
        if suffix in (".md", ".markdown"):
            kind = "text/markdown; charset=utf-8"
        elif kind and (kind.startswith("text/") or kind in ("application/json", "application/xml")):
            kind = f"{kind}; charset=utf-8"
        inline = bool(kind) and (
            (kind.startswith("text/") and not kind.startswith(("text/html", "text/xml")))
            or kind in ("application/pdf", "application/json; charset=utf-8",
                        "image/png", "image/jpeg", "image/gif", "image/webp")
        )
        disposition = "inline" if inline else "attachment"
        filename = "".join(
            char for char in resolved.name if char.isprintable() and char not in '"\r\n'
        )[:120] or "attachment"
        fallback = filename.encode("ascii", "ignore").decode() or "attachment"
        encoded = quote(filename)
        self.send_response(200)
        self.send_header("Content-Type", kind or "application/octet-stream")
        self.send_header("Content-Disposition",
                         f"{disposition}; filename=\"{fallback}\"; filename*=UTF-8''{encoded}")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status: int, data) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _payload(self) -> dict | None:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self._json(400, {"error": "a JSON body needs a Content-Length header"})
            return None
        try:
            length = int(raw_length)
        except ValueError:
            self._json(400, {"error": "Content-Length must be a non-negative integer"})
            return None
        if length < 0:
            self._json(400, {"error": "Content-Length must be a non-negative integer"})
            return None
        if length > self.max_json_bytes:
            self._json(413, {"error": f"body is larger than {self.max_json_bytes} bytes"})
            return None
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._json(400, {"error": "body is not JSON"})
            return None
        if not isinstance(payload, dict):
            self._json(400, {"error": "body must be a JSON object"})
            return None
        return payload

    def _authorised(self) -> bool:
        if not self.token:
            return True
        return hmac.compare_digest(self.headers.get("X-Board-Token", ""), self.token)

    def _rate_limited(self, bucket: str) -> bool:
        limit, window = self.rate_limits.get(bucket, (0, 60))
        if not limit:
            return False
        key = f"{bucket}:{self.client_address[0]}"
        if self.rate_limiter.allow(key, int(limit), float(window)):
            return False
        self._json(429, {"error": "too many requests; try again later"})
        return True

    def _brain_authorised(self) -> bool:
        """Note bodies are private: unlike the rest of GET, this never opens without a token."""
        return bool(self.token) and hmac.compare_digest(
            self.headers.get("X-Board-Token", ""), self.token
        )

    def _page(self) -> bytes:
        """Serve the page, embedding the token when one is configured.

        Access control here is tailnet membership: only a device on the tailnet can
        load this page. The token keeps scripts and stray POSTs honest.
        """
        raw = self._nonced_html((STATIC / "index.html").read_bytes())
        metas = []
        vault_name = Path(self.brain_vault).name or "brain"
        metas.append(f'<meta name="brain-vault" content="{html.escape(vault_name, quote=True)}">')
        if self.token and self.inject_token:
            metas.insert(0, f'<meta name="board-token" content="{html.escape(self.token, quote=True)}">')
        if metas:
            block = "".join(metas).encode()
            raw = raw.replace(b"</head>", block + b"</head>", 1)
        return raw

    def log_message(self, fmt: str, *args) -> None:  # concise
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ------------------------------------------------------------ routes

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, self._page(), "text/html; charset=utf-8")
            return
        if path == "/guide":
            self._send_static("guide.html")
            return
        if path.startswith("/static/"):
            self._send_static(path[len("/static/"):])
            return
        if path == "/healthz":
            store = self._store()
            try:
                payload = health_payload(store, Path(self.store_path), self._backup_dir())
            finally:
                store.close()
            self._json(200, payload)
            return
        if path == "/metrics":
            store = self._store()
            try:
                body = metrics_text(store, Path(self.store_path), self._backup_dir())
            finally:
                store.close()
            self._send(200, body.encode("utf-8"), METRICS_CONTENT_TYPE)
            return
        if path == "/api/catalog":
            config = load_config(Path(self.config_path))
            self._json(200, load_catalog_cached(Path(self.catalog_dir), config=config))
            return
        if path == "/api/fs":
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            query = parse_qs(urlparse(self.path).query)
            status, payload = self._fs_listing((query.get("path") or [""])[0])
            self._json(status, payload)
            return
        if path.startswith("/api/tickets/") and path.endswith("/next-steps"):
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            if self._rate_limited("next-step"):
                return
            ticket_id = path.split("/")[3]
            store = self._store()
            try:
                ticket = store.get(ticket_id)
                config = load_config(Path(self.config_path))
                project_dir = next_step_lib.resolve_project_dir(
                    ticket.get("project") or "", Path(self.t3_db_path),
                )
                payload = next_step_lib.preview_payload(
                    ticket, config, project_dir,
                    active=store.active_next_step(ticket_id),
                    latest=store.latest_next_step(ticket_id),
                )
                self._json(200, payload)
            except TicketError as exc:
                self._json(404, {"error": str(exc)})
            finally:
                store.close()
            return
        if path.startswith("/api/tickets/") and path.endswith("/live"):
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            ticket_id = path.split("/")[3]
            store = self._store()
            try:
                ticket = store.get(ticket_id)
            except TicketError as exc:
                self._json(404, {"error": str(exc)})
                return
            finally:
                store.close()
            threads = []
            for role, thread_id in (
                ("implementation", (ticket.get("thread_id") or "").strip()),
                ("review", (ticket.get("verify_thread_id") or "").strip()),
            ):
                if not thread_id:
                    continue
                log = thread_log(Path(self.t3_db_path), thread_id)
                if "error" in log:
                    threads.append({"role": role, "thread_id": thread_id, "error": log["error"]})
                    continue
                threads.append({
                    "role": role,
                    "thread_id": thread_id,
                    "thread": log["thread"],
                    "messages": log["messages"],
                    "activity": log["activity"],
                })
            if not threads:
                self._json(400, {"error": "this ticket has no thread yet"})
                return
            self._json(200, {
                "threads": threads,
                "ticket": {"id": ticket["id"], "status": ticket["status"], "note": ticket["note"]},
            })
            return
        if path == "/api/attachments":
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            query = parse_qs(urlparse(self.path).query)
            self._send_attachment((query.get("path") or [""])[0])
            return
        if path == "/api/brain/notes":
            if not self._brain_authorised():
                self._json(401, {"error": "invalid token"})
                return
            query = parse_qs(urlparse(self.path).query)
            refresh = (query.get("refresh") or [""])[0] in ("1", "true")
            status, payload = brain_cached(
                "notes", self.brain_bin, Path(self.brain_vault), ["list"], refresh,
                timeout=self.brain_timeout,
            )
            self._json(status, payload)
            return
        if path == "/api/brain/graph":
            if not self._brain_authorised():
                self._json(401, {"error": "invalid token"})
                return
            query = parse_qs(urlparse(self.path).query)
            refresh = (query.get("refresh") or [""])[0] in ("1", "true")
            status, payload = brain_cached(
                "graph", self.brain_bin, Path(self.brain_vault), ["graph"], refresh,
                timeout=self.brain_timeout,
            )
            self._json(status, payload)
            return
        if path == "/api/brain/note":
            if not self._brain_authorised():
                self._json(401, {"error": "invalid token"})
                return
            query = parse_qs(urlparse(self.path).query)
            raw = (query.get("path") or [""])[0]
            relative, error = brain_note_path(Path(self.brain_vault), raw)
            if error:
                self._json(400, {"error": error})
                return
            status, payload = brain_json(
                self.brain_bin, Path(self.brain_vault), ["get", relative],
                timeout=self.brain_timeout,
            )
            if status == 200 and isinstance(payload, dict):
                payload["html"] = markdown_to_html(payload.get("body", ""))
            self._json(status, payload)
            return
        if path == "/api/projects":
            config = load_config(Path(self.config_path))
            items = t3_projects(Path(self.t3_db_path))
            for item in items:
                info = project_test_command(config, item["title"], item["workspace_root"])
                item["test_command"] = info["command"]
                item["test_command_source"] = info["source"]
                item["test_command_needs_setup"] = info["needs_setup"]
            self._json(200, {"projects": items})
            return
        if path == "/api/threads":
            self._json(200, {"threads": t3_threads(Path(self.t3_db_path))})
            return
        if path == "/api/tickets":
            store = self._store()
            try:
                config = load_config(Path(self.config_path))
                models = config.get("models") or {}
                profiles = sorted(models.keys())
                profile_details = [
                    {"name": name, "provider": models[name].get("provider", ""),
                     "model": models[name].get("model", "")}
                    for name in profiles
                ]
                default_profile = (config.get("defaults") or {}).get("profile", "")
                pending = store.pending_approvals()
                titles = {item["title"] for item in t3_projects(Path(self.t3_db_path))}
                query = parse_qs(urlparse(self.path).query)
                include_archived = (query.get("archived") or [""])[0] in ("1", "true")
                tickets = store.list_public(include_archived=include_archived)
                snapshots = thread_snapshots(
                    Path(self.t3_db_path),
                    [ticket.get("thread_id") or "" for ticket in tickets]
                    + [ticket.get("verify_thread_id") or "" for ticket in tickets],
                )
                for ticket in tickets:
                    ticket["thread_state"] = snapshots.get(ticket.get("thread_id") or "")
                    ticket["review_state"] = snapshots.get(ticket.get("verify_thread_id") or "")
                    project = (ticket.get("project") or "").strip()
                    if project.startswith("/"):
                        ticket["project_missing"] = not Path(project).is_dir()
                    else:
                        # An empty title set means T3 could not be read; say nothing.
                        ticket["project_missing"] = bool(titles) and project not in titles
                    ticket["approval_state"] = store.approval_state(ticket["id"])
                for ticket in tickets:
                    ticket["next_step"] = store.next_step_summary(ticket["id"])
                    ticket["next_step_available"] = False
                    ticket["next_step_kind"] = ""
                    ticket["next_step_reason"] = ""
                    if ticket.get("status") == "done":
                        active = store.active_next_step(ticket["id"])
                        if active:
                            ticket["next_step_available"] = True
                            ticket["next_step_kind"] = active["kind"]
                        else:
                            project_dir = next_step_lib.resolve_project_dir(
                                ticket.get("project") or "", Path(self.t3_db_path),
                            )
                            preview = next_step_lib.preview_payload(
                                ticket, config, project_dir,
                                active=None, latest=store.latest_next_step(ticket["id"]),
                            )
                            candidates = preview.get("candidates") or []
                            if candidates:
                                ticket["next_step_available"] = True
                                ticket["next_step_kind"] = candidates[0]["kind"]
                            else:
                                summary = ticket.get("next_step") or {}
                                reason = "" if summary.get("state") == "done" else "; ".join(
                                    preview.get("reasons") or []
                                ).strip()
                                if not reason and summary.get("state") != "done":
                                    reason = "no follow-up candidate in the current branch state"
                                if reason:
                                    ticket["next_step_reason"] = public_next_step_reason(reason)
                for ticket in tickets:
                    ticket["attachments_openable"] = {
                        path: attachment_target(path) is not None
                        for path in ticket.get("attachments", [])
                    }
                self._json(200, {
                    "tickets": tickets,
                    "approvals": pending,
                    "statuses": list(STATUSES),
                    "transitions": {key: sorted(value) for key, value in TRANSITIONS.items()},
                    "profiles": profiles,
                    "defaultProfile": default_profile,
                    "profileDetails": profile_details,
                    "summary": store.summary(),
                    "approvalCount": len(pending),
                    "verification": {
                        "enabled": bool((config.get("verification") or {}).get("enabled", True)),
                        "maxAttempts": int((config.get("verification") or {}).get("maxAttempts", 2) or 2),
                    },
                    "projectDefaults": config.get("projects") or {},
                    "watcher": read_heartbeat(Path(self.store_path)),
                })
            finally:
                store.close()
            return
        if path.startswith("/api/report/"):
            ticket_id = path.rsplit("/", 1)[-1]
            query = parse_qs(urlparse(self.path).query)
            wanted = (query.get("format") or [""])[0].lower()
            as_html = wanted == "html"
            as_json = wanted == "json"
            store = self._store()
            kind = "text/html; charset=utf-8" if as_html else "text/markdown; charset=utf-8"
            if as_json:
                try:
                    self._json(200, {"sections": store.report_sections(ticket_id)})
                except TicketError as exc:
                    self._json(404, {"error": str(exc)})
                finally:
                    store.close()
                return
            try:
                # A live `?format=html` request is opened as a standalone page as often as it is
                # fed to the board's dialog, so it is a full document: its own `<head>`, favicon
                # and `<style>` (nonced by `_nonced_html`). The dialog parses out its `<main>`.
                text = (
                    store.report_html(ticket_id, document=True) if as_html
                    else store.report(ticket_id)
                )
            except TicketError as exc:
                # A deleted ticket keeps its report: the file is the evidence that outlives
                # the row, and the delete path writes it before removing anything.
                reports = Path(os.environ.get(
                    "T3_REPORTS_DIR", Path.home() / ".local/state/t3-workflow/reports"
                ))
                fallback = reports / f"{ticket_id}.{'html' if as_html else 'md'}"
                if fallback.is_file():
                    body = fallback.read_bytes()
                    # The archived page is a full document with its own `<style>`: styles are
                    # nonce-only, so a page served without one renders unstyled.
                    self._send(200, self._nonced_html(body) if as_html else body, kind)
                else:
                    self._json(404, {"error": str(exc)})
                return
            finally:
                store.close()
            body = text.encode()
            self._send(200, self._nonced_html(body) if as_html else body, kind)
            return
        if path.startswith("/api/tickets/") and path.endswith("/events"):
            ticket_id = path.split("/")[3]
            store = self._store()
            try:
                self._json(200, {"events": store.events(ticket_id)})
            except TicketError as exc:
                self._json(404, {"error": str(exc)})
            finally:
                store.close()
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path.startswith("/api/tickets/") and path.endswith("/answer"):
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            if self._rate_limited("answer"):
                return
            payload = self._payload()
            if payload is None:
                return
            text = str(payload.get("text", "")).strip()
            if not text:
                self._json(400, {"error": "an answer text is required"})
                return
            ticket_id = path.split("/")[3]
            store = self._store()
            try:
                ticket = store.get(ticket_id)
            except TicketError as exc:
                self._json(404, {"error": str(exc)})
                return
            role = str(payload.get("thread", "implementation"))
            if role == "review":
                thread_id = (ticket.get("verify_thread_id") or "").strip()
            else:
                thread_id = (ticket.get("thread_id") or "").strip() or (ticket.get("verify_thread_id") or "").strip()
            if not thread_id:
                store.close()
                self._json(400, {"error": "this ticket has no thread to answer"})
                return
            if ticket["status"] not in ("blocked", "in-progress", "review"):
                store.close()
                self._json(409, {"error": f"ticket {ticket_id} is {ticket['status']}; nothing is waiting"})
                return
            start_sha = ""
            if ticket["status"] == "blocked":
                project = str(ticket.get("project") or "")
                if project.startswith("/"):
                    project_dir = project
                else:
                    project_dir = next(
                        (item.get("workspace_root", "") for item in
                         t3_projects(Path(self.t3_db_path))
                         if str(item.get("title", "")).lower() == project.lower()),
                        "",
                    )
                ok, reason, start_sha = workspace.preflight(project_dir)
                if not ok:
                    store.close()
                    self._json(409, {"error": reason})
                    return
            config = load_config(Path(self.config_path))
            cli = (config.get("t3") or {}).get("cli", str(Path.home() / ".local/bin/t3"))
            try:
                proc = subprocess.run(
                    [cli, "thread", "send", thread_id, "-", "--json"],
                    input=text, capture_output=True, text=True, timeout=120,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                store.close()
                self._json(502, {"error": f"{type(exc).__name__}: {exc}"})
                return
            if proc.returncode != 0:
                store.close()
                detail = (proc.stderr or proc.stdout or "").strip().splitlines()
                self._json(409, {"error": (detail[0] if detail else "thread send failed")[:300]})
                return
            try:
                store.record_event(ticket_id, "answered", text[:200])
                if ticket["status"] == "blocked":
                    store.move(ticket_id, "ready", "answer sent to the thread")
                    store.claim(ticket_id, "board:answer", start_sha=start_sha)
                result = store.get(ticket_id)
            finally:
                store.close()
            self._json(200, {"ticket": result})
            return
        if path.startswith("/api/tickets/") and path.endswith("/next-steps"):
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            if self._rate_limited("next-step"):
                return
            payload = self._payload()
            if payload is None:
                return
            ticket_id = path.split("/")[3]
            kind = str(payload.get("kind") or "").strip()
            if kind not in ("integrate", "reapply"):
                self._json(400, {"error": "kind must be integrate or reapply"})
                return
            if payload.get("confirm") is not True:
                self._json(400, {"error": "next step needs confirm: true"})
                return
            store = self._store()
            try:
                ticket = store.get(ticket_id)
                if ticket["status"] != "done":
                    self._json(409, {"error": f"ticket {ticket_id} is {ticket['status']}; Next step is for done tickets"})
                    return
                active = store.active_next_step(ticket_id)
                if active:
                    self._json(409, {"error": f"next step #{active['next_step_id']} is already {active['state']}"})
                    return
                config = load_config(Path(self.config_path))
                project_dir = next_step_lib.resolve_project_dir(
                    ticket.get("project") or "", Path(self.t3_db_path),
                )
                preview = next_step_lib.preview_payload(
                    ticket, config, project_dir, active=None,
                    latest=store.latest_next_step(ticket_id),
                )
                candidate = next(
                    (item for item in preview.get("candidates") or [] if item.get("kind") == kind),
                    None,
                )
                if candidate is None:
                    reason = "; ".join(preview.get("reasons") or ["this next step is no longer available"])
                    self._json(409, {"error": reason[:500]})
                    return
                confirmation = str(payload.get("confirmation") or "").strip()
                if candidate.get("requires_confirmation"):
                    expected = str(candidate.get("confirmation_phrase") or "")
                    if not expected or confirmation != expected:
                        self._json(400, {
                            "error": "type the confirmation phrase exactly",
                            "confirmation_phrase": expected,
                        })
                        return
                next_step = store.create_next_step(
                    ticket_id, kind,
                    base_branch=str(candidate.get("base_branch") or ""),
                    base_sha=str(candidate.get("base_sha") or ""),
                    source_branch=str(candidate.get("source_branch") or ""),
                    source_sha=str(candidate.get("source_sha") or ""),
                    confirmation=confirmation if candidate.get("requires_confirmation") else "",
                )
                self._json(200, {"next_step": next_step, "ticket": store.get(ticket_id)})
            except TicketError as exc:
                self._json(409, {"error": str(exc)})
            finally:
                store.close()
            return
        if path == "/api/watcher/run":
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            if self._rate_limited("watcher"):
                return
            if not self.watcher_lock.acquire(blocking=False):
                self._json(409, {"error": "a watcher run is already active; try again when it finishes"})
                return
            try:
                try:
                    proc = subprocess.run(
                        [sys.executable, str(ROOT / "watcher.py"), "--once",
                         "--db", str(self.store_path), "--config", str(self.config_path)],
                        capture_output=True, text=True, timeout=600,
                    )
                except (OSError, subprocess.TimeoutExpired) as exc:
                    self._json(500, {"error": f"{type(exc).__name__}: {exc}"})
                    return
                output = ((proc.stdout or "") + (proc.stderr or "")).strip()
                self._json(200 if proc.returncode == 0 else 409, {
                    "ok": proc.returncode == 0,
                    "output": output[-4000:],
                    "heartbeat": read_heartbeat(Path(self.store_path)),
                })
            finally:
                self.watcher_lock.release()
            return
        if path == "/api/attachments":
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            if self._rate_limited("attachments"):
                return
            length = int(self.headers.get("Content-Length", 0) or 0)
            if length <= 0:
                self._json(400, {"error": "empty upload"})
                return
            if length > self.max_upload_bytes:
                self._json(413, {"error": "file is larger than 20 MB"})
                return
            raw_name = unquote(self.headers.get("X-Filename", "")).strip()
            name = Path(raw_name).name
            if not name or name.startswith("."):
                self._json(400, {"error": "a filename is required"})
                return
            target_dir = Path(os.environ.get("T3_ATTACHMENTS_DIR", self.attachment_dir)).expanduser().resolve()
            try:
                target_dir.mkdir(parents=True, exist_ok=True)
                target = (target_dir / f"{uuid.uuid4().hex[:8]}-{name}").resolve()
                target.write_bytes(self.rfile.read(length))
            except OSError as exc:
                self._json(500, {"error": str(exc)})
                return
            self._json(200, {"path": str(target), "name": name, "size": length})
            return
        if path == "/api/tickets":
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            payload = self._payload()
            if payload is None:
                return
            provider = str(payload.get("provider", "")).strip()
            model = str(payload.get("model", "")).strip()
            if provider or model:
                try:
                    resolve_selection(
                        load_catalog_cached(Path(self.catalog_dir), config=load_config(Path(self.config_path))),
                        provider, model,
                    )
                except CatalogError as exc:
                    self._json(409, {"error": str(exc)})
                    return
            store = self._store()
            try:
                project = str(payload.get("project", ""))
                config = load_config(Path(self.config_path))
                defaults = project_defaults(config, project)
                attachments = payload.get("attachments")
                if not isinstance(attachments, list):
                    attachments = None
                ticket = store.add(
                    title=str(payload.get("title", "")),
                    project=project,
                    body=str(payload.get("body", "")),
                    model_profile=str(payload.get("profile", "")) or defaults.get("profile", ""),
                    test_cmd=str(payload.get("test_cmd", "")).strip(),
                    priority=int(payload.get("priority", 3) or 3),
                    status=str(payload.get("status", "backlog")),
                    requires_approval=bool(payload.get("requires_approval", False)),
                    attachment_path=str(payload.get("attachment_path", "")),
                    attachments=attachments,
                    provider=provider,
                    model=model,
                    risk_tier=str(payload.get("risk_tier", "")).strip(),
                    trust_level=str(payload.get("trust_level", "")).strip(),
                )
                self._json(200, {"ticket": ticket})
            except (TicketError, ValueError) as exc:
                self._json(409, {"error": str(exc)})
            finally:
                store.close()
            return
        if path.startswith("/api/threads/") and path.endswith("/adopt"):
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            payload = self._payload()
            if payload is None:
                return
            thread_id = path.split("/")[3]
            store = self._store()
            try:
                ticket = store.add(
                    title=str(payload.get("title") or f"Thread {thread_id[:8]}"),
                    project=str(payload.get("project", "")),
                    body=str(payload.get("body", "")),
                    model_profile=str(payload.get("profile", "")),
                    test_cmd=str(payload.get("test_cmd", "")).strip(),
                    attachment_path=str(payload.get("attachment_path", "")),
                    attachments=payload.get("attachments") if isinstance(payload.get("attachments"), list) else None,
                    provider=str(payload.get("provider", "")),
                    model=str(payload.get("model", "")),
                    status="ready",
                    risk_tier=str(payload.get("risk_tier", "")).strip(),
                    trust_level=str(payload.get("trust_level", "")).strip(),
                )
                ticket = store.attach_thread(
                    ticket["id"], thread_id,
                    "adopted from a T3 thread — the watcher continues the same thread",
                )
                self._json(200, {"ticket": ticket})
            except TicketError as exc:
                self._json(409, {"error": str(exc)})
            finally:
                store.close()
            return
        if path == "/healthz":
            # Legacy alias: the container healthcheck uses GET, but an old probe may
            # still POST. It answers with the same body rather than a divergent copy.
            store = self._store()
            try:
                payload = health_payload(store, Path(self.store_path), self._backup_dir())
            finally:
                store.close()
            self._json(200, payload)
            return
        if path == "/api/catalog":
            config = load_config(Path(self.config_path))
            self._json(200, load_catalog_cached(Path(self.catalog_dir), config=config))
            return
        if path == "/api/projects":
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            payload = self._payload()
            if payload is None:
                return
            title = str(payload.get("title", "")).strip()
            folder = Path(str(payload.get("path", ""))).expanduser()
            if not title or not folder.is_absolute() or not folder.is_dir():
                self._json(400, {"error": "title is required; path must be absolute and exist"})
                return
            for project in t3_projects(Path(self.t3_db_path)):
                try:
                    if Path(project["workspace_root"]).expanduser().resolve() == folder.resolve():
                        self._json(409, {
                            "error": f"that folder is already the project '{project['title']}' in T3",
                        })
                        return
                except OSError:
                    continue
            config = load_config(Path(self.config_path))
            cli = (config.get("t3") or {}).get("cli", str(Path.home() / ".local/bin/t3"))
            try:
                proc = subprocess.run(
                    [cli, "project", "add", str(folder), "--title", title],
                    capture_output=True, text=True, timeout=60,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                self._json(500, {"error": f"{type(exc).__name__}: {exc}"})
                return
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "failed").strip().splitlines()
                self._json(409, {"error": (detail[0] if detail else "failed")[:300]})
                return
            self._json(200, {"message": (proc.stdout or "project registered").strip().splitlines()[0][:300],
                             "projects": t3_projects(Path(self.t3_db_path))})
            return
        if path.startswith("/api/projects/") and path.endswith("/remove"):
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            payload = self._payload()
            if payload is None:
                return
            project_id = path.split("/")[3]
            projects = t3_projects(Path(self.t3_db_path))
            project = next((item for item in projects if item["project_id"] == project_id), None)
            if project is None:
                self._json(404, {"error": "unknown project"})
                return
            if str(payload.get("confirm", "")).strip() != project["title"]:
                self._json(400, {"error": "confirm must be the exact project title"})
                return
            config = load_config(Path(self.config_path))
            cli = (config.get("t3") or {}).get("cli", str(Path.home() / ".local/bin/t3"))
            try:
                proc = subprocess.run(
                    [cli, "project", "remove", project_id, "--force"],
                    capture_output=True, text=True, timeout=120,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                self._json(500, {"error": f"{type(exc).__name__}: {exc}"})
                return
            if proc.returncode != 0:
                self._json(409, {"error": (proc.stderr or proc.stdout or "failed").strip()[:300]})
                return
            self._json(200, {
                "removed": {"project_id": project_id, "title": project["title"]},
                "projects": t3_projects(Path(self.t3_db_path)),
            })
            return
        if path.startswith("/api/approvals/") and path.endswith("/decide"):
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            payload = self._payload()
            if payload is None:
                return
            try:
                approval_id = int(path.split("/")[3])
            except ValueError:
                self._json(400, {"error": "invalid body or id"})
                return
            store = self._store()
            try:
                approval = store.decide_approval(
                    approval_id, bool(payload.get("approved", False)), "board", str(payload.get("note", ""))
                )
                self._json(200, {"approval": approval})
            except TicketError as exc:
                self._json(409, {"error": str(exc)})
            finally:
                store.close()
            return
        if path.startswith("/api/tickets/") and path.endswith("/archive"):
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            payload = self._payload()
            if payload is None:
                return
            ticket_id = path.split("/")[3]
            store = self._store()
            try:
                archived = bool(payload.get("archived", True))
                ticket = store.set_archived(ticket_id, archived)
                self._json(200, {"ticket": ticket})
            except TicketError as exc:
                self._json(409, {"error": str(exc)})
            finally:
                store.close()
            return
        editing = path.startswith("/api/tickets/") and (
            path.endswith("/edit") or path.endswith("/delete")
        )
        if not editing and not (path.startswith("/api/tickets/") and path.endswith("/move")):
            self._json(404, {"error": "not found"})
            return
        if editing:
            if not self._authorised():
                self._json(401, {"error": "invalid token"})
                return
            payload = self._payload()
            if payload is None:
                return
            ticket_id = path.split("/")[3]
            store = self._store()
            try:
                if path.endswith("/delete"):
                    if not payload.get("confirm"):
                        self._json(400, {"error": "deleting needs confirm: true"})
                        return
                    self._json(200, {"deleted": store.delete(ticket_id)})
                    return
                provider = str(payload.get("provider", "")).strip()
                model = str(payload.get("model", "")).strip()
                if provider or model:
                    try:
                        resolve_selection(
                            load_catalog_cached(
                                Path(self.catalog_dir),
                                config=load_config(Path(self.config_path)),
                            ),
                            provider, model,
                        )
                    except CatalogError as exc:
                        self._json(409, {"error": str(exc)})
                        return
                fields = {key: payload[key] for key in store.EDITABLE_FIELDS if key in payload}
                ticket = store.update(ticket_id, force=bool(payload.get("force", False)), **fields)
                self._json(200, {"ticket": ticket})
            except TicketError as exc:
                self._json(409, {"error": str(exc)})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
            finally:
                store.close()
            return
        if not self._authorised():
            self._json(401, {"error": "invalid token"})
            return
        payload = self._payload()
        if payload is None:
            return
        ticket_id = path.split("/")[3]
        store = self._store()
        try:
            ticket = store.move(
                ticket_id,
                str(payload.get("status", "")),
                note=str(payload.get("note", "")),
                force=bool(payload.get("force", False)),
            )
            self._json(200, {"ticket": ticket})
        except TicketError as exc:
            self._json(409, {"error": str(exc)})
        finally:
            store.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--token", default="", help="require X-Board-Token on POST (falls back to env T3_BOARD_TOKEN)")
    parser.add_argument("--db", default=str(DB_PATH))
    parser.add_argument("--config", default=str(CONFIG_PATH))
    parser.add_argument("--t3-db", default=str(T3_DB))
    parser.add_argument("--catalog-dir", default=str(CATALOG_DIR))
    parser.add_argument("--brain-vault", default=str(BRAIN_VAULT))
    parser.add_argument("--brain-bin", default=BRAIN_BIN)
    args = parser.parse_args()

    Handler.store_path = Path(args.db)
    Handler.config_path = Path(args.config)
    Handler.token = args.token or __import__("os").environ.get("T3_BOARD_TOKEN", "")
    Handler.t3_db_path = Path(args.t3_db)
    Handler.catalog_dir = Path(args.catalog_dir)
    Handler.brain_vault = brain_vault_path(args.brain_vault)
    Handler.brain_bin = args.brain_bin or BRAIN_BIN

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"board on http://{args.host}:{args.port}  (db={args.db})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
