#!/usr/bin/env python3
"""Ticket store for the T3 workflow.

Design decisions that come from the user, not from taste:
  - SQLite is the source of truth (choice 1B); GitHub Issues can be added later as
    a mirror without changing this module's API.
  - Model and harness selection are persistent configuration owned by the human
    (choice 2 and 7). A ticket names a *profile*; the watcher only reads it and
    refuses to invent one.
  - Claiming is atomic: one `UPDATE ... WHERE status='ready'` decides the winner,
    so two watchers cannot take the same ticket.

States and the only transitions allowed:

    backlog → ready → in-progress → testing → review → done
       ↑        ↓          ↓           ↓         ↓
       └──── blocked ◄──────┴───────────┴─────────┘
"""

from __future__ import annotations

import json
import os
import sqlite3
from html import escape
from datetime import datetime, timezone
from pathlib import Path

import policy
import evidence as evidence_lib
from textutil import strip_control

HOME = Path.home()
DB_PATH = Path(os.environ.get("T3_TICKETS_DB", HOME / ".local/state/t3-workflow/tickets.sqlite"))
REPORTS_DIR = Path(os.environ.get("T3_REPORTS_DIR", HOME / ".local/state/t3-workflow/reports"))
CONFIG_PATH = Path(os.environ.get("T3_WORKFLOW_CONFIG", HOME / ".config/t3-workflow/config.json"))
MAX_OUTCOME_CHARS = 16000
MAX_TOTAL_OUTCOME_CHARS = 64000
MAX_CHANGE_STAT_CHARS = 4000

STATUSES = ("backlog", "ready", "in-progress", "testing", "review", "done", "blocked")
TRANSITIONS = {
    "backlog": {"ready", "blocked"},
    "ready": {"in-progress", "backlog", "blocked"},
    "in-progress": {"testing", "ready", "blocked"},
    "testing": {"review", "in-progress", "blocked"},
    "review": {"done", "in-progress", "blocked"},
    "blocked": {"ready", "backlog"},
    "done": set(),
}

NEXT_STEP_STATES = ("queued", "in-progress", "testing", "review", "done", "blocked")
MERGE_STATES = ("pending", "merged", "closed", "conflict", "checks_failed", "blocked")
DEPLOY_STATES = ("running", "deployed", "failed", "rolled_back", "blocked")
FINAL_DEPLOY_STATES = ("deployed", "failed", "rolled_back", "blocked")
NEXT_STEP_ACTIVE = ("queued", "in-progress", "testing", "review")
NEXT_STEP_FIELDS = {
    "state", "base_branch", "base_sha", "source_branch", "source_sha",
    "followup_ticket_id", "thread_id", "verify_thread_id", "verify_run_id",
    "verify_verdict", "verify_attempt", "verify_infra_attempts", "verify_baseline",
    "verify_started_at", "proof", "test_attempts", "dev_run_id", "report_path",
    "evidence_path", "worktree_path", "result_sha", "pr_url", "confirmation", "note",
}

SCHEMA = """
create table if not exists tickets (
    id            text primary key,
    title         text not null,
    body          text not null default '',
    status        text not null,
    priority      integer not null default 3,
    project       text not null,
    model_profile text not null default '',
    test_cmd      text not null default '',
    thread_id     text,
    branch        text,
    pr_url        text,
    claimed_at    text,
    claimed_by    text,
    created_at    text not null,
    updated_at    text not null,
    note          text not null default '',
    commit_sha    text not null default '',
    changed_files text not null default '[]',
    change_stat   text not null default '',
    change_recorded integer not null default 0
);
create table if not exists events (
    event_id  integer primary key autoincrement,
    ticket_id text not null,
    at        text not null,
    kind      text not null,
    detail    text not null default ''
);
create table if not exists dev_outcomes (
    ticket_id text not null,
    run_id    text not null,
    ordinal   integer not null default 0,
    text      text not null default '',
    created_at text not null,
    primary key (ticket_id, run_id)
);
create index if not exists dev_outcomes_ticket on dev_outcomes(ticket_id, ordinal);
create index if not exists tickets_status on tickets(status, priority, created_at);
create table if not exists approvals (
    approval_id integer primary key autoincrement,
    ticket_id   text not null,
    question    text not null,
    status      text not null default 'pending',
    created_at  text not null,
    decided_at  text,
    decided_by  text,
    note        text not null default ''
);
create index if not exists approvals_status on approvals(status, approval_id);
create table if not exists sequences (
    name  text primary key,
    value integer not null
);
create table if not exists trust_audit (
    audit_id  integer primary key autoincrement,
    at        text not null,
    project   text not null,
    trust_level text not null,
    reason    text not null default ''
);
create table if not exists evidence_artifacts (
    ticket_id text not null,
    kind      text not null,
    path      text not null,
    sha256    text not null default '',
    produced_by text not null default '',
    build_sha text not null default '',
    created_at text not null,
    primary key (ticket_id, kind, path)
);
create table if not exists next_steps (
    next_step_id integer primary key autoincrement,
    ticket_id text not null,
    kind text not null,
    state text not null default 'queued',
    base_branch text not null default '',
    base_sha text not null default '',
    source_branch text not null default '',
    source_sha text not null default '',
    followup_ticket_id text not null default '',
    thread_id text not null default '',
    verify_thread_id text not null default '',
    verify_run_id text not null default '',
    verify_verdict text not null default '',
    verify_attempt integer not null default 0,
    verify_infra_attempts integer not null default 0,
    verify_baseline text not null default '',
    verify_started_at text not null default '',
    proof text not null default '',
    test_attempts integer not null default 0,
    dev_run_id text not null default '',
    report_path text not null default '',
    evidence_path text not null default '',
    worktree_path text not null default '',
    result_sha text not null default '',
    pr_url text not null default '',
    confirmation text not null default '',
    note text not null default '',
    created_at text not null,
    updated_at text not null
);
create index if not exists next_steps_ticket on next_steps(ticket_id, next_step_id);
create index if not exists next_steps_state on next_steps(state, next_step_id);
"""

# columns added after the first release; safe to run repeatedly
MIGRATIONS = [
    ("tickets", "proof", "text not null default ''"),
    ("tickets", "report_path", "text not null default ''"),
    ("tickets", "requires_approval", "integer not null default 0"),
    ("tickets", "pr_body_path", "text not null default ''"),
    ("tickets", "attachment_path", "text not null default ''"),
    ("tickets", "attachments", "text not null default '[]'"),
    ("tickets", "provider", "text not null default ''"),
    ("tickets", "model", "text not null default ''"),
    ("tickets", "verify_thread_id", "text not null default ''"),
    ("tickets", "verify_run_id", "text not null default ''"),
    ("tickets", "verify_provider", "text not null default ''"),
    ("tickets", "verify_model", "text not null default ''"),
    ("tickets", "verify_attempt", "integer not null default 0"),
    ("tickets", "verify_verdict", "text not null default ''"),
    ("tickets", "verify_findings", "text not null default ''"),
    ("tickets", "verify_started_at", "text not null default ''"),
    ("tickets", "verify_finished_at", "text not null default ''"),
    ("tickets", "verify_baseline", "text not null default ''"),
    ("tickets", "dev_attempts", "integer not null default 0"),
    ("tickets", "test_attempts", "integer not null default 0"),
    ("tickets", "dev_run_id", "text not null default ''"),
    ("tickets", "retry_after", "text not null default ''"),
    ("tickets", "quota_attempts", "integer not null default 0"),
    ("tickets", "test_discovery", "integer not null default 0"),
    ("tickets", "commit_sha", "text not null default ''"),
    ("tickets", "changed_files", "text not null default '[]'"),
    ("tickets", "change_stat", "text not null default ''"),
    ("tickets", "change_recorded", "integer not null default 0"),
    ("tickets", "risk_tier", "text not null default 'high'"),
    ("tickets", "trust_level", "text not null default 'T0'"),
    ("tickets", "verify_result", "text not null default ''"),
    ("tickets", "verify_result_detail", "text not null default ''"),
    ("tickets", "verify_result_source", "text not null default ''"),
    ("tickets", "verify_result_baseline", "text not null default ''"),
    ("tickets", "verify_result_at", "text not null default ''"),
    ("tickets", "verify_result_command", "text not null default ''"),
    ("tickets", "verify_result_exit_code", "integer not null default -1"),
    ("tickets", "verify_result_duration_ms", "integer not null default -1"),
    ("tickets", "verify_result_output", "text not null default ''"),
    ("tickets", "verify_gate_attempts", "integer not null default 0"),
    ("tickets", "eval_result", "text not null default ''"),
    ("tickets", "eval_report_path", "text not null default ''"),
    ("tickets", "evidence_path", "text not null default ''"),
    ("tickets", "pull_request_url", "text not null default ''"),
    ("tickets", "pull_request_number", "integer not null default 0"),
    ("tickets", "auto_merge_status", "text not null default ''"),
    ("tickets", "auto_merge_detail", "text not null default ''"),
    ("tickets", "merge_state", "text not null default ''"),
    ("tickets", "merge_detail", "text not null default ''"),
    ("tickets", "merge_checks", "text not null default ''"),
    ("tickets", "merged_at", "text not null default ''"),
    ("tickets", "merge_commit", "text not null default ''"),
    ("tickets", "merge_checked_at", "text not null default ''"),
    ("tickets", "merge_poll_started_at", "text not null default ''"),
    ("tickets", "merge_poll_attempts", "integer not null default 0"),
    ("tickets", "merge_poll_errors", "integer not null default 0"),
    ("tickets", "deploy_state", "text not null default ''"),
    ("tickets", "deploy_detail", "text not null default ''"),
    ("tickets", "deploy_command", "text not null default ''"),
    ("tickets", "deploy_output", "text not null default ''"),
    ("tickets", "deploy_commit", "text not null default ''"),
    ("tickets", "deploy_started_at", "text not null default ''"),
    ("tickets", "deploy_finished_at", "text not null default ''"),
    ("tickets", "deploy_exit_code", "integer not null default -1"),
    ("tickets", "deploy_attempts", "integer not null default 0"),
    ("tickets", "archived_at", "text not null default ''"),
    ("tickets", "start_sha", "text not null default ''"),
    ("tickets", "verify_infra_attempts", "integer not null default 0"),
]


def migrate(con: sqlite3.Connection) -> None:
    for table, column, definition in MIGRATIONS:
        existing = {row[1] for row in con.execute(f"pragma table_info({table})")}
        if column not in existing:
            con.execute(f"alter table {table} add column {column} {definition}")
    con.commit()


def normalise_attachments(value) -> list[str]:
    """Keep one ordered, duplicate-free list while accepting the legacy single path."""
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = [raw]
    else:
        parsed = value
    if not isinstance(parsed, (list, tuple)):
        parsed = [parsed]
    result = []
    for item in parsed:
        path = str(item).strip()
        if path and path not in result:
            result.append(path)
    return result


def ticket_row(row) -> dict:
    """One row shape for every ticket reader, including legacy attachment_path."""
    ticket = dict(row)
    paths = normalise_attachments(ticket.get("attachments"))
    if not paths and ticket.get("attachment_path"):
        paths = [ticket["attachment_path"]]
    ticket["attachments"] = paths
    return ticket


def one_line(text: str) -> str:
    """Collapse event detail so a newline cannot become a report heading or table row."""
    clean = strip_control(text)
    return " / ".join(part.strip() for part in clean.splitlines() if part.strip())


def demote_markdown_headings(text: str, levels: int = 3) -> str:
    """Keep agent headings subordinate to the report's own ## sections.

    Fenced code is copied verbatim: a `# install` line inside a shell block is code,
    not a heading. The default offset also keeps agent headings below the per-run h3.
    """
    import re as _re
    output = []
    in_fence = False
    for line in (text or "").replace("\r\n", "\n").split("\n"):
        if line.startswith("```"):
            in_fence = not in_fence
            output.append(line)
            continue
        if not in_fence:
            match = _re.match(r"^(#{1,6})(\s+.*)$", line)
            if match:
                level = min(6, len(match.group(1)) + max(0, int(levels)))
                line = "#" * level + match.group(2)
        output.append(line)
    return "\n".join(output)


def markdown_to_html(text: str, heading_offset: int = 0) -> str:
    """A small, safe renderer for the prose the app stores and the vault preview.

    Everything is escaped first; only common Markdown shapes are recognised: headings,
    paragraphs, unordered/ordered lists, fenced code, blockquotes, horizontal rules, tables,
    bold/italic, inline code and http(s) links. Raw HTML never survives.
    """
    import re as _re

    def inline(value: str) -> str:
        value = escape(value)
        value = _re.sub(r"`([^`]+)`", r"<code>\1</code>", value)
        value = _re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", value)
        value = _re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", value)
        value = _re.sub(r"\[([^\]]+)\]\((https?[^)\s]+)\)", r'<a href="\2" rel="noopener">\1</a>', value)
        return value

    lines = (text or "").replace("\r\n", "\n").split("\n")
    out: list[str] = []
    in_code = False
    code: list[str] = []
    list_kind = ""
    in_table = False
    table_rows: list[list[str]] = []

    def close_list() -> None:
        nonlocal list_kind
        if list_kind:
            out.append(f"</{list_kind}>")
            list_kind = ""

    def close_table() -> None:
        nonlocal in_table, table_rows
        if not in_table:
            return
        width = len(table_rows[0]) if table_rows else 0
        out.append("<table><thead><tr>")
        out.extend(f"<th>{cell}</th>" for cell in table_rows[0])
        out.append("</tr></thead><tbody>")
        for row in table_rows[1:]:
            out.append("<tr>")
            out.extend(f"<td>{cell}</td>" for cell in row[:width])
            out.append("</tr>")
        out.append("</tbody></table>")
        in_table = False
        table_rows = []

    for line in lines:
        if line.startswith("```"):
            close_list()
            close_table()
            if not in_code:
                in_code, code = True, []
            else:
                out.append(f"<pre><code>{escape(chr(10).join(code))}</code></pre>")
                in_code = False
            continue
        if in_code:
            code.append(line)
            continue
        if not line.strip():
            close_list()
            close_table()
            continue
        if line.lstrip().startswith("|") and "|" in line:
            cells = [inline(cell.strip()) for cell in line.strip().strip("|").split("|")]
            if all(_re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
                continue
            if not in_table:
                close_list()
                in_table, table_rows = True, [cells]
            else:
                table_rows.append(cells)
            continue
        close_table()
        match = _re.match(r"^(#{1,6})\s+(.*)$", line)
        if match:
            close_list()
            level = min(6, len(match.group(1)) + max(0, int(heading_offset)))
            out.append(f"<h{level}>{inline(match.group(2))}</h{level}>")
            continue
        if _re.fullmatch(r"\s*(?:---+|\*\*\*+|___+)\s*", line):
            close_list()
            out.append("<hr>")
            continue
        match = _re.match(r"^\s*[-*+]\s+(.*)$", line)
        if match:
            if list_kind != "ul":
                close_list()
                out.append("<ul>")
                list_kind = "ul"
            out.append(f"<li>{inline(match.group(1))}</li>")
            continue
        match = _re.match(r"^\s*\d+[.)]\s+(.*)$", line)
        if match:
            if list_kind != "ol":
                close_list()
                out.append("<ol>")
                list_kind = "ol"
            out.append(f"<li>{inline(match.group(1))}</li>")
            continue
        if line.lstrip().startswith(">"):
            close_list()
            out.append(f"<blockquote><p>{inline(line.lstrip()[1:].strip())}</p></blockquote>")
            continue
        close_list()
        out.append(f"<p>{inline(line)}</p>")
    if in_code:
        out.append(f"<pre><code>{escape(chr(10).join(code))}</code></pre>")
    close_list()
    close_table()
    return "\n".join(out)


class TicketError(Exception):
    """Raised for a rejected operation; the message is meant for the operator."""


def report_page_path(path: Path | str) -> Path:
    """The readable HTML page that accompanies a ticket's markdown report."""
    return Path(path).with_suffix(".html")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_config(path: Path | None = None) -> dict:
    path = path or CONFIG_PATH
    if not path.exists():
        raise TicketError(f"config not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def project_defaults(config: dict, project: str) -> dict:
    """The defaults a project carries in config, so a ticket can be one line.

    Matching is by the T3 project title, which is what a ticket stores. A ticket still
    wins: these only fill what the caller left empty.
    """
    entries = config.get("projects") or {}
    value = entries.get(project)
    if value is None:
        lowered = (project or "").lower()
        value = next((item for key, item in entries.items() if key.lower() == lowered), None)
    return dict(value or {})


def resolve_profile(config: dict, name: str | None) -> dict:
    """Return {provider, model, options, name} for a ticket's profile.

    An unknown profile is an error, never a fallback: the human chooses the model.
    """
    profiles = config.get("models") or {}
    chosen = name or (config.get("defaults") or {}).get("profile") or ""
    if not chosen:
        raise TicketError("ticket names no model profile and config has no defaults.profile")
    profile = profiles.get(chosen)
    if not profile:
        raise TicketError(f"model profile '{chosen}' is not in config (available: {', '.join(sorted(profiles)) or 'none'})")
    if not profile.get("provider") or not profile.get("model"):
        raise TicketError(f"profile '{chosen}' must define provider and model")
    return {"name": chosen, **profile}


class TicketStore:
    def __init__(self, path: Path | None = None, config_path: Path | None = None) -> None:
        self.path = Path(path or DB_PATH)
        self.config_path = Path(config_path or CONFIG_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(self.path)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)
        self.con.commit()
        migrate(self.con)

    # -------------------------------------------------------------- helpers

    def _event(self, ticket_id: str, kind: str, detail: str = "") -> None:
        self.con.execute(
            "insert into events (ticket_id, at, kind, detail) values (?,?,?,?)",
            (ticket_id, now(), kind, detail),
        )

    def _clear_verification(self, ticket_id: str, *, clear_reviewer: bool = False) -> None:
        """Clear current verification result; optionally clear reviewer facts (not attempts)."""
        fields = [
            "verify_result=''",
            "verify_result_detail=''",
            "verify_result_source=''",
            "verify_result_baseline=''",
            "verify_result_at=''",
            "verify_result_command=''",
            "verify_result_exit_code=-1",
            "verify_result_duration_ms=-1",
            "verify_result_output=''",
        ]
        if clear_reviewer:
            fields += [
                "verify_thread_id=''",
                "verify_run_id=''",
                "verify_provider=''",
                "verify_model=''",
                "verify_verdict=''",
                "verify_findings=''",
                "verify_started_at=''",
                "verify_finished_at=''",
                "verify_baseline=''",
            ]
        self.con.execute(
            "update tickets set " + ", ".join(fields) + ", updated_at=? where id=?",
            (now(), ticket_id),
        )

    def _next_id(self) -> str:
        """Return a monotonically increasing id; deleting a ticket never reuses its id."""
        highest = 0
        for row in self.con.execute("select id from tickets"):
            try:
                highest = max(highest, int(str(row["id"]).split("-")[-1]))
            except ValueError:
                continue
        for row in self.con.execute("select detail from events where kind='deleted'"):
            try:
                deleted = json.loads(row["detail"])
                highest = max(highest, int(str(deleted.get("id", "")).split("-")[-1]))
            except (ValueError, TypeError, json.JSONDecodeError):
                continue
        stored = self.con.execute(
            "select value from sequences where name='ticket'"
        ).fetchone()
        highest = max(highest, int(stored["value"]) if stored else 0)
        next_value = highest + 1
        self.con.execute(
            "insert into sequences(name, value) values('ticket', ?)"
            " on conflict(name) do update set value=excluded.value",
            (next_value,),
        )
        return f"T-{next_value:04d}"

    def close(self) -> None:
        self.con.close()

    # -------------------------------------------------------------- writes

    def add(
        self,
        title: str,
        project: str,
        body: str = "",
        model_profile: str = "",
        test_cmd: str = "",
        priority: int = 3,
        status: str = "backlog",
        requires_approval: bool = False,
        attachment_path: str = "",
        provider: str = "",
        model: str = "",
        attachments: list[str] | None = None,
        risk_tier: str = "",
        trust_level: str = "",
    ) -> dict:
        if not title.strip():
            raise TicketError("ticket title is empty")
        if status not in STATUSES:
            raise TicketError(f"unknown status '{status}'")
        if priority < 1 or priority > 5:
            raise TicketError("priority must be 1..5")
        config = load_config(self.config_path)
        if model_profile:
            resolve_profile(config, model_profile)  # reject an unknown profile at creation
        try:
            effective_risk = (policy.validate_risk_tier(risk_tier) if risk_tier
                              else policy.default_risk_tier(config))
            configured_trust = policy.project_trust_level(config, project)
            effective_trust = policy.clamp_trust(
                policy.validate_trust_level(trust_level) if trust_level else configured_trust,
                configured_trust,
            )
        except ValueError as exc:
            raise TicketError(str(exc)) from exc
        ticket_id = self._next_id()
        stamp = now()
        paths = normalise_attachments(attachments)
        if not paths and attachment_path.strip():
            paths = [attachment_path.strip()]
        primary = attachment_path.strip() or (paths[0] if paths else "")
        self.con.execute(
            "insert into tickets (id,title,body,status,priority,project,model_profile,test_cmd,created_at,updated_at,requires_approval,attachment_path,attachments,provider,model,risk_tier,trust_level)"
            " values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ticket_id, title.strip(), body, status, priority, project, model_profile, test_cmd,
             stamp, stamp, 1 if requires_approval else 0, primary, json.dumps(paths), provider, model,
             effective_risk, effective_trust),
        )
        self._event(
            ticket_id, "created",
            f"status={status} profile={model_profile or '-'} risk={effective_risk} trust={effective_trust}",
        )
        self.con.commit()
        return self.get(ticket_id)

    def move(self, ticket_id: str, status: str, note: str = "", force: bool = False) -> dict:
        """Move a ticket. `force` is the human override: it skips the state machine.

        The model follows the state machine; a human may jump anywhere, and the
        jump is recorded as a distinct event so the report shows it.
        """
        ticket = self.get(ticket_id)
        if status not in STATUSES:
            raise TicketError(f"unknown status '{status}'")
        if ticket["status"] == status:
            raise TicketError(f"ticket {ticket_id} is already {status}")
        allowed = status in TRANSITIONS[ticket["status"]]
        if not allowed and not force:
            raise TicketError(
                f"transition {ticket['status']} → {status} is not allowed "
                f"(allowed: {', '.join(sorted(TRANSITIONS[ticket['status']])) or 'none'}; "
                "use --force to override)"
            )
        self.con.execute(
            "update tickets set status=?, updated_at=?, note=?, retry_after=?,"
            " test_discovery=case when ?='ready' then 0 else test_discovery end where id=?",
            (status, now(), strip_control(note) if note else ticket["note"],
             "" if status == "ready" else ticket.get("retry_after", ""), status, ticket_id),
        )
        if status in ("backlog", "ready", "in-progress", "testing"):
            self._clear_verification(ticket_id, clear_reviewer=True)
        if status in ("backlog", "ready"):
            self.con.execute(
                "update tickets set verify_gate_attempts=0 where id=?", (ticket_id,)
            )
        kind = "moved" if allowed else "forced"
        clean_note = strip_control(note)
        self._event(ticket_id, kind, f"{ticket['status']} → {status} {clean_note}".strip())
        self.con.commit()
        if status in ("done", "blocked"):
            self.write_report(ticket_id)
        return self.get(ticket_id)

    EDITABLE_FIELDS = (
        "title", "body", "test_cmd", "priority", "requires_approval", "attachment_path",
        "attachments", "model_profile", "provider", "model", "project", "risk_tier",
        "trust_level",
    )

    def update(self, ticket_id: str, force: bool = False, **fields) -> dict:
        """Edit the human-owned fields of a ticket, with history.

        A finished ticket is final: its report already exists as evidence. A ticket that a
        stage is working on needs `force`, the same human override the state machine uses.
        """
        ticket = self.get(ticket_id)
        if ticket["status"] == "done":
            raise TicketError("a finished ticket cannot be edited; its report is the record")
        if ticket["status"] in ("in-progress", "testing", "review") and not force:
            raise TicketError(
                f"ticket {ticket_id} is {ticket['status']}; use force to edit it mid-flight"
            )
        changes = {key: value for key, value in fields.items()
                   if key in self.EDITABLE_FIELDS and value is not None}
        if not changes:
            raise TicketError("no editable field was given")
        if "title" in changes and not str(changes["title"]).strip():
            raise TicketError("ticket title is empty")
        if "priority" in changes:
            priority = int(changes["priority"])
            if priority < 1 or priority > 5:
                raise TicketError("priority must be 1..5")
            changes["priority"] = priority
        if "requires_approval" in changes:
            changes["requires_approval"] = 1 if changes["requires_approval"] else 0
        try:
            if "risk_tier" in changes:
                changes["risk_tier"] = policy.validate_risk_tier(changes["risk_tier"])
            if "trust_level" in changes:
                config = load_config(self.config_path)
                project = changes.get("project", ticket["project"])
                changes["trust_level"] = policy.clamp_trust(
                    policy.validate_trust_level(changes["trust_level"]),
                    policy.project_trust_level(config, project),
                )
            elif "project" in changes:
                config = load_config(self.config_path)
                changes["trust_level"] = policy.clamp_trust(
                    ticket.get("trust_level") or "T0",
                    policy.project_trust_level(config, changes["project"]),
                )
        except ValueError as exc:
            raise TicketError(str(exc)) from exc
        if changes.get("model_profile"):
            resolve_profile(load_config(self.config_path), changes["model_profile"])
        if "attachments" in changes:
            paths = normalise_attachments(changes["attachments"])
            changes["attachments"] = json.dumps(paths)
            changes["attachment_path"] = paths[0] if paths else ""
        elif "attachment_path" in changes:
            path = str(changes["attachment_path"]).strip()
            changes["attachments"] = json.dumps([path] if path else [])
        if "test_cmd" in changes and not str(changes["test_cmd"]).strip():
            changes["test_discovery"] = 0
        columns = ", ".join(f"{key}=?" for key in changes)
        self.con.execute(
            f"update tickets set {columns}, updated_at=? where id=?",
            (*changes.values(), now(), ticket_id),
        )
        self._event(ticket_id, "edited", ", ".join(sorted(changes)))
        self.con.commit()
        return self.get(ticket_id)

    def delete(self, ticket_id: str) -> dict:
        """Delete a ticket, keeping its evidence reachable.

        The report is written first (so it can still be served after the row is gone) and a
        snapshot of the row goes into the append-only event history, which is what makes the
        deletion auditable instead of silent.
        """
        ticket = self.get(ticket_id)
        # Fail closed: if the report cannot be written, keep the row and its outcomes.
        self.write_report(ticket_id)
        snapshot = json.dumps(ticket, ensure_ascii=False)[:4000]
        self._event(ticket_id, "deleted", snapshot)
        self.con.execute("delete from dev_outcomes where ticket_id=?", (ticket_id,))
        self.con.execute("delete from tickets where id=?", (ticket_id,))
        self.con.commit()
        return {"id": ticket_id, "title": ticket["title"], "status": ticket["status"]}

    def write_pr_body(self, ticket_id: str, branch: str, remote_url: str, compare_url: str = "") -> str:
        """PR body summary: what changed, the test evidence, and the link."""
        ticket = self.get(ticket_id)
        reports_dir = Path(os.environ.get("T3_REPORTS_DIR", REPORTS_DIR))
        target = reports_dir / f"{ticket_id}.pr.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        config = self._config_optional()
        declared = str(ticket.get("risk_tier") or "high").strip().lower() or "high"
        risk_text = declared
        risk_reasons: list[str] = []
        if config:
            risk = policy.effective_risk(ticket, self.changed_files(ticket), config)
            risk_text = risk.tier
            risk_reasons = list(risk.reasons)
        lines = [
            f"## {ticket_id} · {strip_control(ticket['title'])}",
            "",
            strip_control(ticket["body"]) or "",
            "",
            f"- Branch: `{branch}`",
            f"- Model profile: `{ticket['model_profile'] or 'default'}`",
            f"- Risk tier: `{risk_text}` · trust `{ticket.get('trust_level') or 'T0'}`",
        ]
        if risk_reasons:
            lines.append(f"- Risk reasons: {'; '.join(risk_reasons)}")
        if ticket["thread_id"]:
            lines.append(f"- Thread: `{ticket['thread_id']}`")
        lines.append(f"- Remote: `{remote_url}`")
        if compare_url:
            lines.append(f"- Compare / PR: {compare_url}")
        view = self.deliverable_view(ticket)
        if view["files"]:
            lines += ["", "### What changed", ""]
            lines += [f"- `{item['status']} {item['path']}`" for item in view["files"]]
        elif view["empty"]:
            lines += ["", f"_{view['empty']}_"]
        if ticket["proof"]:
            lines += ["", "### Test evidence", "", "```", strip_control(ticket["proof"]), "```"]
        if ticket["test_cmd"]:
            lines += ["", f"Test command: `{ticket['test_cmd']}`"]
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.con.execute(
            "update tickets set pr_body_path=?, updated_at=? where id=?", (str(target), now(), ticket_id)
        )
        self._event(ticket_id, "pr-body", str(target))
        self.con.commit()
        return str(target)

    def list_public(self, status: str | None = None, include_archived: bool = False) -> list[dict]:
        """List for HTTP: drop columns that can be large or sensitive."""
        rows = self.list(status)
        visible_rows = []
        for row in rows:
            if row.get("archived_at") and not include_archived:
                continue
            visible_rows.append(row)
        for row in visible_rows:
            row["review_label"] = self.review_label(row)
            row.pop("proof", None)
            row.pop("verify_findings", None)   # reviewer prose is not for a list endpoint
            row.pop("verify_baseline", None)   # internal fingerprint of the tree under review
            row.pop("verify_result_baseline", None)  # internal host verification tree anchor
            row.pop("verify_result_output", None)    # bulky/possibly sensitive command tail
            row.pop("deploy_command", None)          # operator command, not a UI field
            row.pop("deploy_output", None)           # bulky/possibly sensitive command tail
            row.pop("merge_poll_started_at", None)   # internal polling anchor
            row.pop("merge_poll_errors", None)       # internal consecutive error counter
            row.pop("verify_run_id", None)     # internal anchor, not a UI concept
            row.pop("changed_files", None)     # detailed release projection belongs to the report
            row.pop("change_stat", None)       # the report endpoint already carries it
        return visible_rows

    def write_report(self, ticket_id: str) -> str:
        """Write the markdown report to disk and store its path on the ticket.

        The directory is re-read from the environment on every call so a test can
        point it at a temporary folder without touching the production one.
        """
        reports_dir = Path(os.environ.get("T3_REPORTS_DIR", REPORTS_DIR))
        target = reports_dir / f"{ticket_id}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            config = load_config(self.config_path)
            evidence_lib.write_manifest(self, ticket_id, config)
        except (OSError, TicketError, ValueError):
            pass
        ticket = self.get(ticket_id)
        events = self.events(ticket_id)
        target.write_text(self.report(ticket_id, ticket=ticket, events=events), encoding="utf-8")
        report_page_path(target).write_text(
            self.report_html(ticket_id, document=True, ticket=ticket, events=events), encoding="utf-8"
        )
        self.con.execute(
            "update tickets set report_path=?, updated_at=? where id=?", (str(target), now(), ticket_id)
        )
        self._event(ticket_id, "report", str(target))
        self.con.commit()
        return str(target)

    def claim(self, ticket_id: str, worker: str, start_sha: str = "") -> dict:
        """Atomic claim. Records the workspace base SHA when supplied."""
        stamp = now()
        cursor = self.con.execute(
            "update tickets set status='in-progress', claimed_at=?, claimed_by=?,"
            " start_sha=?, updated_at=? where id=? and status='ready'",
            (stamp, worker, str(start_sha or ""), stamp, ticket_id),
        )
        if cursor.rowcount != 1:
            self.con.rollback()
            current = self.get(ticket_id)["status"]
            raise TicketError(f"ticket {ticket_id} cannot be claimed (current status: {current})")
        self._clear_verification(ticket_id, clear_reviewer=True)
        self._event(ticket_id, "claimed", worker + (f" base={start_sha[:12]}" if start_sha else ""))
        self.con.commit()
        return self.get(ticket_id)

    def attach_proof(self, ticket_id: str, ok: bool, output: str) -> dict:
        """Store test evidence: result, output tail and timestamp."""
        stamp = now()
        clean = strip_control(output).strip()
        proof = f"[{'PASS' if ok else 'FAIL'}] {stamp}\n{clean[:4000]}"
        self.con.execute(
            "update tickets set proof=?, updated_at=? where id=?", (proof, stamp, ticket_id)
        )
        self._event(ticket_id, "proof", "pass" if ok else "fail")
        self.con.commit()
        return self.get(ticket_id)

    # -------------------------------------------------------- verification

    def attach_verifier(
        self, ticket_id: str, thread_id: str, run_id: str, provider: str, model: str, baseline: str
    ) -> dict:
        """Record a started review: one attempt, a thread, and the tree it is judging."""
        ticket = self.get(ticket_id)
        attempt = int(ticket.get("verify_attempt") or 0) + 1
        self._clear_verification(ticket_id, clear_reviewer=True)
        self.con.execute(
            "update tickets set verify_thread_id=?, verify_run_id=?, verify_provider=?, verify_model=?,"
            " verify_attempt=?, verify_verdict='', verify_findings='', verify_started_at=?,"
            " verify_finished_at='', verify_baseline=?, updated_at=? where id=?",
            (thread_id, run_id, provider, model, attempt, now(), baseline, now(), ticket_id),
        )
        self._event(ticket_id, "verify-started", f"attempt {attempt} · {provider}/{model} · run {run_id}")
        self.con.commit()
        return self.get(ticket_id)

    def set_attempts(self, ticket_id: str, *, dev: int | None = None, test: int | None = None,
                     verify_gate: int | None = None) -> dict:
        ticket = self.get(ticket_id)
        dev_value = int(ticket.get("dev_attempts") or 0) if dev is None else int(dev)
        test_value = int(ticket.get("test_attempts") or 0) if test is None else int(test)
        gate_value = (
            int(ticket.get("verify_gate_attempts") or 0) if verify_gate is None
            else max(0, int(verify_gate))
        )
        self.con.execute(
            "update tickets set dev_attempts=?, test_attempts=?, verify_gate_attempts=?,"
            " updated_at=? where id=?",
            (dev_value, test_value, gate_value, now(), ticket_id),
        )
        self.con.commit()
        return self.get(ticket_id)

    def schedule_retry(self, ticket_id: str, retry_after: str, quota_attempts: int) -> dict:
        """Block a ticket with a time at which the watcher may try again by itself."""
        self.con.execute(
            "update tickets set retry_after=?, quota_attempts=?, updated_at=? where id=?",
            (retry_after, int(quota_attempts), now(), ticket_id),
        )
        self._event(ticket_id, "retry-scheduled", retry_after)
        self.con.commit()
        return self.get(ticket_id)

    def due_retries(self, at: str) -> list[dict]:
        rows = self.con.execute(
            "select * from tickets where status='blocked' and retry_after != '' and retry_after <= ?"
            " order by retry_after",
            (at,),
        ).fetchall()
        tickets = []
        for row in rows:
            ticket = dict(row)
            paths = normalise_attachments(ticket.get("attachments"))
            if not paths and ticket.get("attachment_path"):
                paths = [ticket["attachment_path"]]
            ticket["attachments"] = paths
            tickets.append(ticket)
        return tickets

    def clear_retry(self, ticket_id: str) -> dict:
        self.con.execute(
            "update tickets set retry_after='', updated_at=? where id=?", (now(), ticket_id)
        )
        self.con.commit()
        return self.get(ticket_id)

    def set_test_discovery(self, ticket_id: str, state: int, test_cmd: str = "") -> dict:
        """Record the automatic test-command negotiation without pretending it is a move."""
        self.con.execute(
            "update tickets set test_discovery=?, test_cmd=?, updated_at=? where id=?",
            (int(state), test_cmd, now(), ticket_id),
        )
        self._event(ticket_id, "test-discovery", f"state={int(state)} command={test_cmd or '-'}")
        self.con.commit()
        return self.get(ticket_id)

    def reset_attempts(self, ticket_id: str) -> dict:
        """A successful run clears the retry budget, including the resume anchor."""
        self.con.execute(
            "update tickets set dev_attempts=0, test_attempts=0, dev_run_id='', retry_after='',"
            " quota_attempts=0, updated_at=? where id=?",
            (now(), ticket_id),
        )
        self.con.commit()
        return self.get(ticket_id)

    def set_dev_run(self, ticket_id: str, run_id: str) -> dict:
        """Remember which run the dev thread is on, so `testing` waits for the new turn."""
        self.con.execute(
            "update tickets set dev_run_id=?, updated_at=? where id=?", (run_id, now(), ticket_id)
        )
        self.con.commit()
        return self.get(ticket_id)

    def attach_verify_run(self, ticket_id: str, run_id: str) -> dict:
        """Store the run id the launch did not return; it anchors the verdict to a run."""
        self.con.execute(
            "update tickets set verify_run_id=?, updated_at=? where id=?", (run_id, now(), ticket_id)
        )
        self._event(ticket_id, "verify-run", run_id)
        self.con.commit()
        return self.get(ticket_id)

    def record_verdict(self, ticket_id: str, verdict: str, findings: str = "") -> dict:
        clean = strip_control(findings)
        self.con.execute(
            "update tickets set verify_verdict=?, verify_findings=?, verify_finished_at=?, updated_at=?"
            " where id=?",
            (verdict, clean[:8000], now(), now(), ticket_id),
        )
        self._event(ticket_id, f"verify-{verdict.lower()}", clean[:200])
        self.con.commit()
        return self.get(ticket_id)

    def set_verify_infra_attempts(self, ticket_id: str, attempts: int) -> dict:
        self.con.execute(
            "update tickets set verify_infra_attempts=?, updated_at=? where id=?",
            (max(0, int(attempts)), now(), ticket_id),
        )
        self.con.commit()
        return self.get(ticket_id)

    def clear_verifier(self, ticket_id: str) -> dict:
        """Forget the reviewer/result of an attempt, keeping attempt counters for retry budgets."""
        self._clear_verification(ticket_id, clear_reviewer=True)
        self.con.commit()
        return self.get(ticket_id)

    def record_dev_outcomes(self, ticket_id: str, outcomes: list[dict]) -> list[dict]:
        """Upsert the final assistant text of each dev run; never drop an earlier run.

        The key is `run_id`, so a later review/fix turn adds a row and cannot overwrite the
        original research conclusion. A repeated capture of the same run is a no-op.
        """
        existing = {row["run_id"]: row for row in self.dev_outcomes(ticket_id)}
        changed = 0
        for item in outcomes:
            run_id = str(item.get("run_id") or "").strip()
            text = strip_control(item.get("text") or "").strip()
            if not run_id or not text:
                continue
            if len(text) > MAX_OUTCOME_CHARS:
                text = text[:MAX_OUTCOME_CHARS] + f"\n… truncated ({len(text) - MAX_OUTCOME_CHARS} more characters)"
            if existing.get(run_id, {}).get("text") == text:
                continue
            self.con.execute(
                "insert into dev_outcomes (ticket_id,run_id,ordinal,text,created_at)"
                " values (?,?,?,?,?)"
                " on conflict(ticket_id,run_id) do update set"
                " ordinal=excluded.ordinal,text=excluded.text,created_at=excluded.created_at",
                (ticket_id, run_id, int(item.get("ordinal") or 0), text, now()),
            )
            changed += 1
        if changed:
            self.con.execute(
                "update tickets set updated_at=? where id=?", (now(), ticket_id)
            )
            self._event(ticket_id, "dev-outcome", f"captured {changed} run outcome(s)")
            self.con.commit()
        return self.dev_outcomes(ticket_id)

    def dev_outcomes(self, ticket_id: str) -> list[dict]:
        """The final assistant text of each dev run, in run order."""
        rows = self.con.execute(
            "select run_id,ordinal,text,created_at from dev_outcomes"
            " where ticket_id=? order by ordinal, created_at, run_id",
            (ticket_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def set_release_changes(self, ticket_id: str, commit_sha: str, files: list[dict],
                            stat: str = "") -> dict:
        """Record what the release commit contains, including the explicit empty case.

        Idempotent: a repeated backfill of the same commit does not inflate the event
        history or `updated_at`. `change_recorded` distinguishes "no files changed"
        from "no release change set was ever captured".
        """
        clean = []
        for item in files:
            path = str((item or {}).get("path") or "").strip()
            if path:
                clean.append({
                    "status": str((item or {}).get("status") or "?").strip(),
                    "path": path,
                })
        stat = (stat or "").strip()
        if len(stat) > MAX_CHANGE_STAT_CHARS:
            stat = stat[:MAX_CHANGE_STAT_CHARS] + "\n… truncated"
        encoded = json.dumps(clean, ensure_ascii=False)
        current = self.get(ticket_id)
        if (current.get("change_recorded") and current.get("commit_sha") == str(commit_sha or "")
                and current.get("changed_files") == encoded and current.get("change_stat") == stat):
            return current
        self.con.execute(
            "update tickets set commit_sha=?,changed_files=?,change_stat=?,change_recorded=1,"
            " updated_at=? where id=?",
            (str(commit_sha or ""), encoded, stat, now(), ticket_id),
        )
        self._event(ticket_id, "changes", f"commit={commit_sha or '-'} files={len(clean)}")
        self.con.commit()
        return self.get(ticket_id)

    def report_outcomes(self, ticket_id: str) -> list[dict]:
        """Per-run outcomes with a total cap; preserve order and mark truncation."""
        total = 0
        kept = []
        outcomes = self.dev_outcomes(ticket_id)
        omitted = 0
        # Reserve the worst-case omission marker before placing text, so trimming a run
        # never removes that run's own truncation notice.
        reserve = len(f"… {len(outcomes)} later dev run(s) omitted by the total report cap.")
        limit = max(0, MAX_TOTAL_OUTCOME_CHARS - reserve)
        for position, outcome in enumerate(outcomes):
            remaining = limit - total
            if remaining <= 0:
                omitted = len(outcomes) - position
                break
            text = str(outcome.get("text") or "")
            if len(text) > remaining:
                notice = "\n… truncated (total report limit)"
                if remaining > len(notice):
                    text = text[:remaining - len(notice)] + notice
                else:
                    text = text[:max(0, remaining - 1)] + "…"
            item = dict(outcome)
            item["text"] = text
            kept.append(item)
            total += len(text)
        if omitted:
            marker = f"… {omitted} later dev run(s) omitted by the total report cap."
            kept.append({"run_id": "(omitted runs)", "ordinal": 10**9, "text": marker})
        return kept

    def set_branch(self, ticket_id: str, branch: str, pr_url: str = "") -> dict:
        self.con.execute(
            "update tickets set branch=?, pr_url=?, updated_at=? where id=?",
            (branch, pr_url, now(), ticket_id),
        )
        self._event(ticket_id, "branch", branch)
        self.con.commit()
        return self.get(ticket_id)

    def set_report_path(self, ticket_id: str, path: str) -> dict:
        self.con.execute("update tickets set report_path=?, updated_at=? where id=?", (path, now(), ticket_id))
        self.con.commit()
        return self.get(ticket_id)

    def set_verification_result(self, ticket_id: str, result: str, detail: str = "") -> dict:
        """Record a manual PASS/FAIL/BLOCKED from the CLI/skill (not reviewer ACCEPT)."""
        try:
            outcome = policy.validate_verification_result(result)
        except ValueError as exc:
            raise TicketError(str(exc)) from exc
        clean_detail = strip_control(detail or "")[:4000]
        stamp = now()
        self.con.execute(
            "update tickets set verify_result=?, verify_result_detail=?, verify_result_source='manual',"
            " verify_result_baseline='', verify_result_at=?, verify_result_command='',"
            " verify_result_exit_code=-1, verify_result_duration_ms=-1, verify_result_output='',"
            " updated_at=? where id=?",
            (outcome, clean_detail, stamp, stamp, ticket_id),
        )
        self._event(ticket_id, "verify-result",
                    f"{outcome} (manual): {clean_detail[:180]}")
        self.con.commit()
        return self.get(ticket_id)

    def record_host_verification(
        self, ticket_id: str, result: str, *, detail: str = "", baseline: str = "",
        command: str = "", exit_code: int = -1, duration_ms: int = -1, output: str = "",
    ) -> dict:
        """Record the watcher's host gate result, anchored to the reviewed tree.

        Host PASS/FAIL requires a reviewer ACCEPT and a baseline equal to the reviewer's
        tree fingerprint. BLOCKED may carry an empty baseline when the prerequisite is
        missing. Manual callers use set_verification_result instead.
        """
        try:
            outcome = policy.validate_verification_result(result)
        except ValueError as exc:
            raise TicketError(str(exc)) from exc
        baseline = str(baseline or "").strip()
        command = strip_control(command or "").strip()
        clean_detail = strip_control(detail or "")[:4000]
        clean_output = strip_control(output or "").strip()[:4000]
        ticket = self.get(ticket_id)
        exit_value = int(exit_code)
        duration_value = int(duration_ms)
        if outcome in ("PASS", "FAIL"):
            if str(ticket.get("verify_verdict") or "").strip().upper() != "ACCEPT":
                raise TicketError("host verification requires an accepted independent review")
            if not str(ticket.get("verify_run_id") or "").strip():
                raise TicketError("host verification requires the reviewer run anchor")
            reviewed = str(ticket.get("verify_baseline") or "").strip()
            if not baseline or not reviewed or baseline != reviewed:
                raise TicketError("host verification result is not anchored to the reviewed tree")
            owned, owned_reason = policy.repo_owned_test_command(ticket)
            if not owned:
                raise TicketError(f"host verification requires a repo-owned command: {owned_reason}")
            if not command:
                raise TicketError("host verification command is required")
            if exit_value < 0:
                raise TicketError("host verification exit code is required")
            if duration_value < 0:
                raise TicketError("host verification duration is required")
            if outcome == "PASS" and exit_value != 0:
                raise TicketError("host verification PASS requires exit code 0")
            if outcome == "FAIL" and exit_value == 0:
                raise TicketError("host verification FAIL requires a non-zero exit code")
        stamp = now()
        reset_gate = ", verify_gate_attempts=0" if outcome == "PASS" else ""
        self.con.execute(
            "update tickets set verify_result=?, verify_result_detail=?, verify_result_source='host',"
            " verify_result_baseline=?, verify_result_at=?, verify_result_command=?,"
            " verify_result_exit_code=?, verify_result_duration_ms=?, verify_result_output=?,"
            f" updated_at=?{reset_gate} where id=?",
            (
                outcome, clean_detail, baseline, stamp, command,
                exit_value, duration_value, clean_output, stamp, ticket_id,
            ),
        )
        self._event(ticket_id, "verify-result",
                    f"{outcome} (host): {clean_detail[:180]}")
        self.con.commit()
        return self.get(ticket_id)

    def set_eval_result(self, ticket_id: str, result: str, report_path: str = "",
                        detail: str = "") -> dict:
        try:
            outcome = policy.validate_verification_result(result)
        except ValueError as exc:
            raise TicketError(str(exc)) from exc
        self.con.execute(
            "update tickets set eval_result=?, eval_report_path=?, updated_at=? where id=?",
            (outcome, str(report_path or ""), now(), ticket_id),
        )
        self._event(ticket_id, "eval", f"{outcome}: {str(detail or report_path or '')[:180]}")
        self.con.commit()
        return self.get(ticket_id)

    def set_evidence_path(self, ticket_id: str, path: str) -> dict:
        self.con.execute(
            "update tickets set evidence_path=?, updated_at=? where id=?", (str(path), now(), ticket_id)
        )
        self._event(ticket_id, "evidence", str(path))
        self.con.commit()
        return self.get(ticket_id)

    def set_pull_request(self, ticket_id: str, url: str, number: int = 0) -> dict:
        self.con.execute(
            "update tickets set pull_request_url=?, pull_request_number=?, updated_at=? where id=?",
            (str(url or ""), int(number or 0), now(), ticket_id),
        )
        self._event(ticket_id, "pull-request", str(url or "-"))
        self.con.commit()
        return self.get(ticket_id)

    def set_auto_merge(self, ticket_id: str, status: str, detail: str = "") -> dict:
        self.con.execute(
            "update tickets set auto_merge_status=?, auto_merge_detail=?, updated_at=? where id=?",
            (str(status or ""), str(detail or "")[:2000], now(), ticket_id),
        )
        self._event(ticket_id, "auto-merge", f"{status}: {str(detail or '')[:180]}")
        self.con.commit()
        return self.get(ticket_id)

    def record_merge_observation(self, ticket_id: str, *, state: str, detail: str = "",
                                 checks: str = "", merged_at: str = "", merge_commit: str = "",
                                 attempts: int | None = None, started_at: str | None = None,
                                 checked_at: str = "", errors: int | None = None) -> dict:
        """Persist an observed PR state; never guess a merge from a merge request."""
        state = str(state or "").strip().lower()
        if not state or state not in MERGE_STATES:
            raise TicketError(f"unknown merge state: {state or '-'}")
        ticket = self.get(ticket_id)
        previous = str(ticket.get("merge_state") or "")
        clean_detail = strip_control(detail)[:4000]
        clean_checks = strip_control(checks)[:2000]
        stamp = checked_at or now()
        attempts_value = int(attempts if attempts is not None else ticket.get("merge_poll_attempts") or 0)
        errors_value = int(errors if errors is not None else ticket.get("merge_poll_errors") or 0)
        started_value = str(started_at if started_at is not None else ticket.get("merge_poll_started_at") or "")
        merged_at_value = str(merged_at) if merged_at else str(ticket.get("merged_at") or "")
        commit_value = str(merge_commit) if merge_commit else str(ticket.get("merge_commit") or "")
        self.con.execute(
            "update tickets set merge_state=?, merge_detail=?, merge_checks=?, merged_at=?,"
            " merge_commit=?, merge_checked_at=?, merge_poll_started_at=?, merge_poll_attempts=?,"
            " merge_poll_errors=?, updated_at=? where id=?",
            (state, clean_detail, clean_checks, merged_at_value, commit_value, stamp,
             started_value, max(0, attempts_value), max(0, errors_value), now(), ticket_id),
        )
        changed = state != previous
        if changed:
            self._event(ticket_id, f"merge-{state}", clean_detail[:200])
        self.con.commit()
        if changed:
            self.write_report(ticket_id)
        return self.get(ticket_id)

    def record_deploy_state(self, ticket_id: str, *, state: str, detail: str = "",
                            command: str | None = None, output: str | None = None,
                            commit: str | None = None, started_at: str | None = None,
                            finished_at: str | None = None, exit_code: int | None = None,
                            attempts: int | None = None) -> dict:
        """Persist post-merge deploy progress; commands/output are host-only."""
        state = str(state or "").strip().lower()
        if state not in DEPLOY_STATES or not state:
            raise TicketError(f"unknown deploy state: {state or '-'}")
        ticket = self.get(ticket_id)
        previous = str(ticket.get("deploy_state") or "")
        clean_detail = strip_control(detail)[:4000]
        command_value = str(ticket.get("deploy_command") or "") if command is None else strip_control(command)[:1000]
        output_value = str(ticket.get("deploy_output") or "") if output is None else strip_control(output)[:8000]
        commit_value = str(ticket.get("deploy_commit") or "") if commit is None else str(commit)[:80]
        started_value = str(ticket.get("deploy_started_at") or "") if started_at is None else str(started_at)
        finished_value = str(ticket.get("deploy_finished_at") or "") if finished_at is None else str(finished_at)
        exit_value = int(ticket.get("deploy_exit_code") if ticket.get("deploy_exit_code") is not None else -1) if exit_code is None else int(exit_code)
        attempts_value = int(ticket.get("deploy_attempts") or 0) if attempts is None else max(0, int(attempts))
        self.con.execute(
            "update tickets set deploy_state=?, deploy_detail=?, deploy_command=?, deploy_output=?,"
            " deploy_commit=?, deploy_started_at=?, deploy_finished_at=?, deploy_exit_code=?,"
            " deploy_attempts=?, updated_at=? where id=?",
            (state, clean_detail, command_value, output_value, commit_value, started_value,
             finished_value, exit_value, attempts_value, now(), ticket_id),
        )
        changed = state != previous
        if changed:
            self._event(ticket_id, f"deploy-{state}", clean_detail[:200])
        self.con.commit()
        if changed and state in FINAL_DEPLOY_STATES:
            self.write_report(ticket_id)
        return self.get(ticket_id)

    def set_archived(self, ticket_id: str, archived: bool = True) -> dict:
        """Archive/unarchive finished or parked tickets without deleting evidence."""
        ticket = self.get(ticket_id)
        if ticket["status"] not in ("done", "backlog"):
            raise TicketError("only done or backlog tickets can be archived")
        stamp = now() if archived else ""
        self.con.execute(
            "update tickets set archived_at=?, updated_at=? where id=?",
            (stamp, now(), ticket_id),
        )
        self._event(ticket_id, "archived" if archived else "unarchived",
                    f"{ticket['status']} ticket {'archived' if archived else 'unarchived'}")
        self.con.commit()
        return self.get(ticket_id)

    def add_evidence_artifact(self, ticket_id: str, kind: str, path: str, sha256: str,
                              produced_by: str = "", build_sha: str = "") -> dict:
        """Attach one artifact pointer; the hash is supplied by the host/CLI, never guessed."""
        self.con.execute(
            "insert into evidence_artifacts(ticket_id,kind,path,sha256,produced_by,build_sha,created_at)"
            " values (?,?,?,?,?,?,?)"
            " on conflict(ticket_id,kind,path) do update set"
            " sha256=excluded.sha256, produced_by=excluded.produced_by,"
            " build_sha=excluded.build_sha, created_at=excluded.created_at",
            (ticket_id, kind, path, sha256, produced_by, build_sha, now()),
        )
        self._event(ticket_id, "artifact", f"{kind}: {path} sha256={sha256 or '-'}")
        self.con.commit()
        return self.get(ticket_id)

    def record_trust_audit(self, project: str, trust_level: str, reason: str = "") -> dict:
        try:
            level = policy.validate_trust_level(trust_level)
        except ValueError as exc:
            raise TicketError(str(exc)) from exc
        stamp = now()
        self.con.execute(
            "insert into trust_audit(at, project, trust_level, reason) values (?,?,?,?)",
            (stamp, project, level, str(reason or "")[:2000]),
        )
        self.con.commit()
        row = self.con.execute("select * from trust_audit order by audit_id desc limit 1").fetchone()
        return dict(row)

    def trust_audit(self) -> list[dict]:
        return [dict(row) for row in self.con.execute(
            "select * from trust_audit order by audit_id"
        ).fetchall()]

    def evidence_artifacts(self, ticket_id: str) -> list[dict]:
        rows = self.con.execute(
            "select * from evidence_artifacts where ticket_id=? order by created_at, kind, path",
            (ticket_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    # ---------------------------------------------------------- approvals

    def request_approval(self, ticket_id: str, question: str) -> dict:
        self.get(ticket_id)  # make sure the ticket exists
        existing = self.con.execute(
            "select * from approvals where ticket_id=? and status='pending' order by approval_id desc limit 1",
            (ticket_id,),
        ).fetchone()
        if existing:
            return dict(existing)
        self.con.execute(
            "insert into approvals (ticket_id, question, status, created_at) values (?,?,'pending',?)",
            (ticket_id, question, now()),
        )
        approval_id = self.con.execute("select last_insert_rowid() as id").fetchone()["id"]
        self._event(ticket_id, "approval-requested", question[:200])
        self.con.commit()
        return self.get_approval(approval_id)

    def get_approval(self, approval_id: int) -> dict:
        row = self.con.execute("select * from approvals where approval_id=?", (approval_id,)).fetchone()
        if row is None:
            raise TicketError(f"approval {approval_id} not found")
        return dict(row)

    def pending_approvals(self) -> list[dict]:
        rows = self.con.execute(
            "select * from approvals where status='pending' order by approval_id"
        ).fetchall()
        return [dict(row) for row in rows]

    def decide_approval(self, approval_id: int, approved: bool, by: str, note: str = "") -> dict:
        approval = self.get_approval(approval_id)
        if approval["status"] != "pending":
            raise TicketError(f"approval {approval_id} is already {approval['status']} — second answer ignored")
        self.con.execute(
            "update approvals set status=?, decided_at=?, decided_by=?, note=? where approval_id=?",
            ("approved" if approved else "rejected", now(), by, note, approval_id),
        )
        self._event(approval["ticket_id"], "approval-decided", f"{'approved' if approved else 'rejected'} by {by}")
        self.con.commit()
        return self.get_approval(approval_id)

    def approval_state(self, ticket_id: str) -> str:
        """approved | rejected | pending | none"""
        row = self.con.execute(
            "select status from approvals where ticket_id=? order by approval_id desc limit 1",
            (ticket_id,),
        ).fetchone()
        return row["status"] if row else "none"

    # ------------------------------------------------------------ next steps

    def get_next_step(self, next_step_id: int) -> dict:
        row = self.con.execute(
            "select * from next_steps where next_step_id=?", (int(next_step_id),)
        ).fetchone()
        if row is None:
            raise TicketError(f"next step {next_step_id} not found")
        return dict(row)

    def list_next_steps(self, ticket_id: str | None = None, active: bool = False) -> list[dict]:
        clauses = []
        params: list[object] = []
        if ticket_id:
            clauses.append("ticket_id=?")
            params.append(ticket_id)
        if active:
            placeholders = ",".join("?" for _ in NEXT_STEP_ACTIVE)
            clauses.append(f"state in ({placeholders})")
            params.extend(NEXT_STEP_ACTIVE)
        where = (" where " + " and ".join(clauses)) if clauses else ""
        rows = self.con.execute(
            f"select * from next_steps{where} order by next_step_id asc", params
        ).fetchall()
        return [dict(row) for row in rows]

    def active_next_step(self, ticket_id: str) -> dict | None:
        rows = self.list_next_steps(ticket_id=ticket_id, active=True)
        return rows[-1] if rows else None

    def latest_next_step(self, ticket_id: str) -> dict | None:
        rows = self.list_next_steps(ticket_id=ticket_id)
        return rows[-1] if rows else None

    def next_queued_next_step(self) -> dict | None:
        row = self.con.execute(
            "select * from next_steps where state='queued' order by next_step_id asc limit 1"
        ).fetchone()
        return dict(row) if row else None

    def create_next_step(
        self, ticket_id: str, kind: str, *, base_branch: str, base_sha: str,
        source_branch: str, source_sha: str, confirmation: str = "",
    ) -> dict:
        if kind not in ("integrate", "reapply"):
            raise TicketError(f"unknown next step kind '{kind}'")
        ticket = self.get(ticket_id)
        if ticket["status"] != "done":
            raise TicketError(f"ticket {ticket_id} is {ticket['status']}; Next step is only for done tickets")
        active = self.active_next_step(ticket_id)
        if active:
            raise TicketError(f"next step #{active['next_step_id']} is already {active['state']} for {ticket_id}")
        stamp = now()
        cursor = self.con.execute(
            "insert into next_steps (ticket_id,kind,state,base_branch,base_sha,source_branch,"
            "source_sha,confirmation,created_at,updated_at) values (?,?,?,?,?,?,?,?,?,?)",
            (ticket_id, kind, "queued", base_branch, base_sha, source_branch, source_sha,
             confirmation, stamp, stamp),
        )
        next_step_id = int(cursor.lastrowid)
        self._event(ticket_id, "next-step-queued", f"#{next_step_id} {kind}")
        self.con.commit()
        return self.get_next_step(next_step_id)

    def update_next_step(self, next_step_id: int, *, event: str = "", event_detail: str = "",
                         **fields) -> dict:
        if not fields:
            current = self.get_next_step(next_step_id)
        else:
            unknown = set(fields) - NEXT_STEP_FIELDS
            if unknown:
                raise TicketError(f"unknown next-step fields: {', '.join(sorted(unknown))}")
            unknown_states = (
                {fields["state"]} - set(NEXT_STEP_STATES) if "state" in fields else set()
            )
            if unknown_states:
                raise TicketError(f"unknown next-step state: {', '.join(sorted(unknown_states))}")
            assignments = ", ".join(f"{key}=?" for key in fields)
            values = list(fields.values()) + [now(), int(next_step_id)]
            self.con.execute(
                f"update next_steps set {assignments}, updated_at=? where next_step_id=?",
                values,
            )
            current = self.get_next_step(next_step_id)
        if event:
            self._event(current["ticket_id"], event,
                        event_detail or f"#{current['next_step_id']} {current['kind']}")
        self.con.commit()
        return current

    def next_step_summary(self, ticket_id: str) -> dict | None:
        active = self.active_next_step(ticket_id)
        row = active or self.latest_next_step(ticket_id)
        if row is None:
            return None
        return {
            "next_step_id": row["next_step_id"],
            "kind": row["kind"],
            "state": row["state"],
            "base_branch": row["base_branch"],
            "base_sha": row["base_sha"],
            "source_branch": row["source_branch"],
            "source_sha": row["source_sha"],
            "followup_ticket_id": row["followup_ticket_id"],
            "thread_id": row["thread_id"],
            "verify_thread_id": row["verify_thread_id"],
            "note": row["note"],
            "report_path": row["report_path"],
            "evidence_path": row["evidence_path"],
        }

    def record_event(self, ticket_id: str, kind: str, detail: str = "") -> None:
        self._event(ticket_id, kind, detail)
        self.con.commit()

    def record_event_once(self, ticket_id: str, kind: str, detail: str = "") -> bool:
        """Record an event only if the identical kind/detail is not already present."""
        row = self.con.execute(
            "select 1 from events where ticket_id=? and kind=? and detail=? limit 1",
            (ticket_id, kind, detail),
        ).fetchone()
        if row:
            return False
        self.record_event(ticket_id, kind, detail)
        return True

    def attach_thread(self, ticket_id: str, thread_id: str, note: str = "") -> dict:
        self.con.execute(
            "update tickets set thread_id=?, updated_at=?, note=? where id=?",
            (thread_id, now(), note or self.get(ticket_id)["note"], ticket_id),
        )
        self._event(ticket_id, "thread", thread_id)
        self.con.commit()
        return self.get(ticket_id)

    # -------------------------------------------------------------- reads

    def get(self, ticket_id: str) -> dict:
        row = self.con.execute("select * from tickets where id=?", (ticket_id,)).fetchone()
        if row is None:
            raise TicketError(f"ticket {ticket_id} not found")
        return ticket_row(row)

    def list(self, status: str | None = None) -> list[dict]:
        if status:
            rows = self.con.execute(
                "select * from tickets where status=? order by priority asc, created_at asc", (status,)
            ).fetchall()
        else:
            rows = self.con.execute(
                "select * from tickets order by case status when 'ready' then 0 when 'in-progress' then 1"
                " when 'testing' then 2 when 'review' then 3 when 'backlog' then 4 when 'blocked' then 5 else 6 end,"
                " priority asc, created_at asc"
            ).fetchall()
        return [ticket_row(row) for row in rows]

    def next_ready(self) -> dict | None:
        row = self.con.execute(
            "select * from tickets where status='ready' order by priority asc, created_at asc limit 1"
        ).fetchone()
        return ticket_row(row) if row else None

    def backup(self, out_dir: Path) -> Path:
        """Consistent database copy using the sqlite3 backup API."""
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        target = out_dir / f"tickets-{stamp}.sqlite"
        dest = sqlite3.connect(target)
        try:
            self.con.backup(dest)
        finally:
            dest.close()
        return target

    def summary(self) -> dict:
        rows = self.con.execute("select status, count(*) as n from tickets group by status").fetchall()
        return {row["status"]: int(row["n"]) for row in rows}

    def record_false_accept(self, ticket_id: str, detail: str) -> dict:
        """Manual evidence that an ACCEPT verdict later proved wrong."""
        self.con.execute("update tickets set updated_at=? where id=?", (now(), ticket_id))
        self._event(ticket_id, "false-accept", str(detail or "reviewer ACCEPT was wrong")[:2000])
        self.con.commit()
        return self.get(ticket_id)

    def metrics_summary(self) -> dict:
        """Event/ticket aggregates for /metrics; no prose, titles or secrets."""
        events = {
            row["kind"]: int(row["n"])
            for row in self.con.execute("select kind, count(*) as n from events group by kind")
        }
        eval_results = {
            row["eval_result"]: int(row["n"])
            for row in self.con.execute(
                "select eval_result, count(*) as n from tickets where eval_result != '' group by eval_result"
            )
        }
        auto_merge = {
            row["auto_merge_status"]: int(row["n"])
            for row in self.con.execute(
                "select auto_merge_status, count(*) as n from tickets"
                " where auto_merge_status != '' group by auto_merge_status"
            )
        }
        reviewer_verdicts = {
            row["verify_verdict"]: int(row["n"])
            for row in self.con.execute(
                "select verify_verdict, count(*) as n from tickets"
                " where verify_verdict != '' group by verify_verdict"
            )
        }
        row = self.con.execute(
            "select coalesce(sum(dev_attempts),0) as dev, coalesce(sum(test_attempts),0) as test,"
            " count(*) as n from tickets"
        ).fetchone()
        wall_total = 0
        wall_count = 0
        for event in self.con.execute("select detail from events where kind='metrics'"):
            for part in str(event["detail"] or "").split():
                if part.startswith("wall_seconds="):
                    try:
                        wall_total += int(float(part.split("=", 1)[1]))
                        wall_count += 1
                    except ValueError:
                        pass
        return {
            "events": events,
            "eval_results": eval_results,
            "auto_merge": auto_merge,
            "reviewer_verdicts": reviewer_verdicts,
            "retry": int(events.get("retry", 0)),
            "blocked": int(self.summary().get("blocked", 0)),
            "dev_attempts_total": int(row["dev"] or 0),
            "test_attempts_total": int(row["test"] or 0),
            "tickets": int(row["n"] or 0),
            "wall_seconds_total": wall_total,
            "wall_samples": wall_count,
            "false_accept": int(events.get("false-accept", 0)),
        }

    @staticmethod
    def changed_files(ticket: dict) -> list[dict]:
        """Parse the stored release change set; old rows simply have no changes."""
        try:
            value = json.loads(ticket.get("changed_files") or "[]")
        except (TypeError, json.JSONDecodeError):
            return []
        if not isinstance(value, list):
            return []
        result = []
        for item in value:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "").strip()
            if path:
                result.append({"status": str(item.get("status") or "?").strip(), "path": path})
        return result

    @staticmethod
    def deliverable_view(ticket: dict) -> dict:
        """The one projection every Deliverables/PR renderer reads.

        `empty` is the single wording for a missing change set; a clean release has its
        own sentence, which is different from a change set that was never captured.
        """
        files = TicketStore.changed_files(ticket)
        recorded = bool(ticket.get("change_recorded"))
        if files:
            empty = ""
        elif recorded:
            empty = "No files changed; this ticket produced no release commit."
        else:
            empty = "No release change set was recorded for this ticket."
        return {
            "branch": (ticket.get("branch") or "").strip(),
            "link": (ticket.get("pr_url") or "").strip(),
            "commit": (ticket.get("commit_sha") or "").strip(),
            "files": files,
            "stat": (ticket.get("change_stat") or "").strip(),
            "empty": empty,
        }

    def _config_optional(self) -> dict | None:
        try:
            return load_config(self.config_path)
        except (OSError, TicketError, ValueError):
            return None

    @staticmethod
    def _verification_label(ticket: dict) -> str:
        result = str(ticket.get("verify_result") or "").strip().upper()
        if not result:
            return "not recorded"
        source = str(ticket.get("verify_result_source") or "").strip().lower()
        return f"{result} · {source}" if source else result

    def report_facts(self, ticket: dict) -> list[tuple[str, str, bool]]:
        """(label, value, monospace) for the header, in one place for both renderers."""
        config = self._config_optional()
        declared = str(ticket.get("risk_tier") or "high").strip().lower() or "high"
        if config:
            risk = policy.effective_risk(ticket, self.changed_files(ticket), config)
            effective_risk = risk.tier
            reasons = list(risk.reasons)
            effective_trust = policy.effective_trust(ticket, config)
        else:
            effective_risk, reasons, effective_trust = declared, [], ticket.get("trust_level") or "T0"
        facts = [
            ("Status", ticket["status"], True),
            ("Project", ticket["project"], False),
            ("Model profile", ticket["model_profile"] or "(default config)", False),
            ("Priority", str(ticket["priority"]), False),
            ("Risk tier", effective_risk, True),
            ("Trust level", effective_trust, True),
            ("Verification", self._verification_label(ticket), True),
            ("Created", ticket["created_at"], False),
            ("Updated", ticket["updated_at"], False),
        ]
        if declared != effective_risk:
            facts.insert(5, ("Declared risk", declared, True))
        if reasons:
            facts.insert(7, ("Risk reasons", "; ".join(reasons), False))
        if ticket.get("start_sha"):
            facts.insert(8, ("Start SHA", ticket["start_sha"], True))
        if ticket["thread_id"]:
            facts.append(("Thread", ticket["thread_id"], True))
        if ticket.get("branch"):
            facts.append(("Branch", ticket["branch"], True))
        view = TicketStore.deliverable_view(ticket)
        if view["files"]:
            summary = view["stat"].splitlines()
            totals = next(
                (line.strip() for line in reversed(summary)
                 if line.strip() and line.split()[0].isdigit() and "changed" in line
                 and "truncated" not in line),
                "",
            )
            facts.append(("Changed files", totals or f"{len(view['files'])} files", False))
        if ticket.get("attachments"):
            facts.append(("Attachments", "\n".join(ticket["attachments"]), True))
        return facts

    def review_facts(self, ticket: dict) -> list[tuple[str, str, bool]]:
        verdict = (ticket.get("verify_verdict") or "").strip()
        facts = [("Verdict", verdict or "not decided", True)]
        if ticket.get("verify_provider") or ticket.get("verify_model"):
            facts.append((
                "Reviewer",
                f"{ticket.get('verify_provider') or '?'} / {ticket.get('verify_model') or '?'}",
                False,
            ))
        if ticket.get("verify_thread_id"):
            facts.append(("Review thread", ticket["verify_thread_id"], True))
        facts.append(("Attempt", self.review_label(ticket), False))
        if ticket.get("verify_started_at"):
            facts.append(("Started", ticket["verify_started_at"], False))
        if ticket.get("verify_finished_at"):
            facts.append(("Finished", ticket["verify_finished_at"], False))
        return facts

    def review_label(self, ticket: dict) -> str:
        """One phrase that says what the verdict and the attempt count actually mean."""
        attempt = int(ticket.get("verify_attempt") or 0)
        verdict = (ticket.get("verify_verdict") or "").strip()
        if not attempt and not verdict:
            return "not reviewed"
        try:
            budget = int((load_config(self.config_path).get("verification") or {}).get("maxAttempts", 2) or 2)
        except TicketError:
            budget = 2
        if verdict.upper() == "ACCEPT":
            # The budget is a maximum, not a target: the denominator is noise on an acceptance.
            return "accept · first attempt" if attempt <= 1 else f"accept · attempt {attempt}"
        if verdict:
            return f"{verdict.lower()} · attempt {max(attempt, 1)} of {budget}"
        return f"pending · attempt {attempt} of {budget}"

    @staticmethod
    def _safe_link(url: str, label: str) -> str:
        """Only render an http(s) URL as an anchor; never trust a stored string as HTML."""
        url = (url or "").strip()
        if url.startswith(("http://", "https://")):
            return f'<a href="{escape(url, quote=True)}" rel="noopener">{escape(label)}</a>'
        return escape(label)

    def _result_sections(self, ticket_id: str, ticket: dict) -> list[dict]:
        outcomes = self.report_outcomes(ticket_id)
        parts: list[str] = []
        if outcomes:
            for outcome in outcomes:
                if outcome.get("run_id") == "(omitted runs)":
                    parts.append(f'<p class="hint">{escape(outcome.get("text") or "")}</p>')
                    continue
                ordinal = str(outcome.get("ordinal") or "").strip()
                label = ordinal or str(outcome.get("run_id") or "?")
                parts += [
                    f"<h3>Run {escape(label)}</h3>",
                    f'<div class="findings">{markdown_to_html(strip_control(outcome.get("text") or ""), heading_offset=3)}</div>',
                ]
        else:
            parts.append(
                "<p>No dev-run outcome was captured for this ticket; open the thread or regenerate the report.</p>"
            )
        return [self._report_part(
            "result", "Result",
            "The final answers from the ticket's dev thread, in run order. These are agent prose, not host proof.",
            parts,
        )]

    def _deliverable_section(self, ticket: dict) -> list[dict]:
        view = self.deliverable_view(ticket)
        parts: list[str] = []
        if view["branch"]:
            parts.append(f"<p><strong>Branch</strong>: <code>{escape(view['branch'])}</code></p>")
        if view["link"]:
            parts.append(f"<p><strong>Compare / PR</strong>: {self._safe_link(view['link'], view['link'])}</p>")
        elif view["branch"]:
            parts.append("<p><strong>Compare / PR</strong>: no compare URL was recorded.</p>")
        if view["commit"]:
            parts.append(f"<p><strong>Commit</strong>: <code>{escape(view['commit'])}</code></p>")
        if view["files"]:
            parts.append("<ul>" + "".join(
                f"<li><code>{escape(item['status'])} {escape(item['path'])}</code></li>"
                for item in view["files"]
            ) + "</ul>")
        elif view["empty"]:
            parts.append(f"<p>{escape(view['empty'])}</p>")
        if view["stat"]:
            parts.append(f"<pre>{escape(view['stat'])}</pre>")
        return [self._report_part(
            "deliverables", "Deliverables",
            "The branch, compare link and files produced by the release stage.",
            parts,
        )]

    def report(self, ticket_id: str, t3_link: str = "", ticket: dict | None = None,
               events: list[dict] | None = None) -> str:
        """Markdown report for a finished (or in-flight) ticket."""
        ticket = ticket or self.get(ticket_id)
        events = self.events(ticket_id) if events is None else events
        lines = [f"# {ticket['id']} · {strip_control(ticket['title'])}", ""]
        for label, value, mono in self.report_facts(ticket):
            lines.append(f"- **{label}**: {f'`{value}`' if mono else value}")
        if t3_link:
            lines.append(f"- **Link**: {t3_link}")
        if ticket.get("pr_url"):
            lines.append(f"- **Compare / PR**: {ticket['pr_url']}")
        if ticket.get("auto_merge_status"):
            lines.append(f"- **Auto-merge**: {ticket['auto_merge_status']}")
        if ticket.get("merge_state"):
            merged = str(ticket.get("merge_state") or "")
            if ticket.get("merge_commit"):
                merged += f" · commit {str(ticket['merge_commit'])[:12]}"
            if ticket.get("merged_at"):
                merged += f" · {ticket['merged_at']}"
            lines.append(f"- **Merge**: {merged}")
            if ticket.get("merge_detail"):
                lines.append(f"- **Merge detail**: {strip_control(ticket['merge_detail'])}")
            if ticket.get("merge_checks"):
                lines.append(f"- **Merge checks**: {strip_control(ticket['merge_checks'])}")
        if ticket.get("deploy_state"):
            deployed = str(ticket.get("deploy_state") or "")
            if ticket.get("deploy_commit"):
                deployed += f" · commit {str(ticket['deploy_commit'])[:12]}"
            if ticket.get("deploy_finished_at"):
                deployed += f" · {ticket['deploy_finished_at']}"
            lines.append(f"- **Deploy**: {deployed}")
            if ticket.get("deploy_detail"):
                lines.append(f"- **Deploy detail**: {strip_control(ticket['deploy_detail'])}")
        if ticket["test_cmd"]:
            lines += ["", "## Test command", "", "```bash", ticket["test_cmd"], "```"]
        if ticket["body"]:
            lines += ["", "## Description", "", strip_control(ticket["body"])]
        outcomes = self.report_outcomes(ticket_id)
        lines += ["", "## Result", ""]
        if outcomes:
            for outcome in outcomes:
                if outcome.get("run_id") == "(omitted runs)":
                    lines += ["", f"_{outcome['text']}_", ""]
                    continue
                label = str(outcome.get("ordinal") or outcome.get("run_id") or "?")
                lines += [f"### Run {label}", "", demote_markdown_headings(strip_control(outcome["text"])), ""]
        else:
            lines += ["_No dev-run outcome was captured for this ticket; open the thread or regenerate the report._", ""]
        lines += ["", "## Deliverables", ""]
        view = self.deliverable_view(ticket)
        if view["branch"]:
            lines.append(f"- **Branch**: `{view['branch']}`")
        if view["link"]:
            lines.append(f"- **Compare / PR**: {view['link']}")
        elif view["branch"]:
            lines.append("- **Compare / PR**: no compare URL was recorded.")
        if view["commit"]:
            lines.append(f"- **Commit**: `{view['commit']}`")
        if view["files"]:
            lines.append("")
            lines += [f"- `{item['status']} {item['path']}`" for item in view["files"]]
        elif view["empty"]:
            lines.append("")
            lines.append(f"_{view['empty']}_")
        if view["stat"]:
            lines += ["", "```", view["stat"], "```"]
        approval = self.approval_state(ticket_id)
        if approval != "none":
            lines += ["", f"**Approval**: `{approval}`"]
        lines += ["", "## Evidence and notes", "", strip_control(ticket["note"]) or "_no evidence note yet_"]
        if ticket.get("proof"):
            lines += ["", "### Test evidence", "", "```", strip_control(ticket["proof"]), "```"]
        manifest = evidence_lib.load_manifest(ticket.get("evidence_path"))
        if manifest:
            lines += ["", "### Evidence manifest", ""]
            verify = manifest.get("verify_command") or {}
            test = manifest.get("test") or {}
            commit = manifest.get("commit") or {}
            result = manifest.get("verification") or {}
            evaluation = manifest.get("eval") or {}
            lines += [
                f"- **Manifest**: `{ticket.get('evidence_path')}`",
                f"- **Risk / trust**: {manifest.get('ticket', {}).get('risk_tier', '?')} / "
                f"{manifest.get('ticket', {}).get('trust_level', '?')}",
                f"- **Risk reasons**: {'; '.join(manifest.get('ticket', {}).get('risk_reasons') or []) or 'none'}",
                f"- **Start SHA**: `{(manifest.get('commit') or {}).get('start_sha') or '-'}`",
                f"- **Verify command**: `{verify.get('command') or '-'}` "
                f"(repo-owned: {'yes' if verify.get('repo_owned') else 'no'})",
                f"- **Test result**: {'PASS' if test.get('passed') else 'not PASS'}",
                f"- **Commit**: `{commit.get('sha') or '-'}`",
                f"- **Verification result**: {result.get('result') or 'not recorded'}",
                f"- **Verification source**: {result.get('source') or 'not recorded'}",
                f"- **Verification command**: `{result.get('command') or '-'}`",
                f"- **Verification exit / duration**: "
                f"{result.get('exit_code') if result.get('exit_code') is not None else 'not recorded'} / "
                f"{str(result.get('duration_ms')) + ' ms' if result.get('duration_ms') is not None else 'not recorded'}",
                f"- **Verification baseline**: `{result.get('baseline') or '-'}`",
                f"- **Verification recorded**: {result.get('recorded_at') or '-'}",
                f"- **Reviewer**: {result.get('reviewer_verdict') or 'not decided'}"
                f" ({result.get('reviewer_provider') or '?'} / {result.get('reviewer_model') or '?'})",
                f"- **Eval**: {evaluation.get('result') or 'not required/recorded'}",
            ]
            if result.get("output"):
                lines += ["", "#### Verification output", "", "```", result["output"], "```"]
            merge = manifest.get("merge") or {}
            if merge.get("state"):
                lines += [
                    "",
                    f"- **Merge observation**: {merge.get('state')}"
                    + (f" · commit `{str(merge.get('commit') or '')[:12]}`" if merge.get("commit") else "")
                    + (f" · merged {merge.get('merged_at')}" if merge.get("merged_at") else "")
                    + (f" · attempts {merge.get('attempts')}" if merge.get("attempts") is not None else ""),
                ]
                if merge.get("detail"):
                    lines.append(f"- **Merge detail**: {one_line(merge['detail'])}")
                if merge.get("checks"):
                    lines.append(f"- **Merge checks**: {one_line(merge['checks'])}")
            deploy = manifest.get("deploy") or {}
            if deploy.get("state"):
                lines += [
                    "",
                    f"- **Deploy state**: {deploy.get('state')}"
                    + (f" · exit {deploy.get('exit_code')}" if deploy.get("exit_code") is not None else "")
                    + (f" · finished {deploy.get('finished_at')}" if deploy.get("finished_at") else ""),
                ]
                if deploy.get("detail"):
                    lines.append(f"- **Deploy detail**: {one_line(deploy['detail'])}")
                if deploy.get("command"):
                    lines.append(f"- **Deploy command**: `{one_line(deploy['command'])}`")
                if deploy.get("output"):
                    lines += ["", "#### Deploy output", "", "```", deploy["output"], "```"]
            artifacts = manifest.get("artifacts") or []
            if artifacts:
                lines += ["", "| Kind | Path | SHA-256 | Produced by |", "|---|---|---|---|"]
                for item in artifacts:
                    kind = one_line(str(item.get("kind", ""))).replace("|", "/")
                    path = one_line(str(item.get("path", ""))).replace("|", "/")
                    sha = one_line(str(item.get("sha256") or "-")).replace("|", "/")
                    producer = one_line(str(item.get("produced_by", ""))).replace("|", "/")
                    lines.append(f"| {kind} | `{path}` | `{sha}` | {producer} |")
            else:
                lines += ["", "_No artifact paths/hashes were attached._"]
            auto = manifest.get("auto_merge") or {}
            if auto.get("status"):
                lines += ["", f"- **Auto-merge**: {auto.get('status')} ({auto.get('detail') or '-'})"]
        verdict = (ticket.get("verify_verdict") or "").strip()
        if verdict or ticket.get("verify_attempt"):
            lines += ["", "## Independent review", ""]
            for label, value, mono in self.review_facts(ticket):
                lines.append(f"- **{label}**: {f'`{value}`' if mono else value}")
            if ticket.get("verify_findings"):
                lines += ["", "### Findings", "", demote_markdown_headings(strip_control(ticket["verify_findings"]), 2)]
        lines += ["", "## History", "", "| Time | Event | Detail |", "|---|---|---|"]
        for event in events:
            detail = one_line(event["detail"]).replace("|", "/")
            lines.append(f"| {event['at'][:19]} | {event['kind']} | {detail} |")
        return "\n".join(lines) + "\n"

    REPORT_STYLE = """
    body { font: 15px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, system-ui, sans-serif;
           margin: 0; padding: 28px; color: #16181d; background: #f6f7f9; }
    main { max-width: 820px; margin: 0 auto; background: #fff; border: 1px solid #dfe3ea;
           border-radius: 12px; padding: 24px 26px; }
    h1 { font-size: 22px; margin: 0 0 12px; } h2 { font-size: 16px; margin: 22px 0 8px; }
    h3 { font-size: 14px; margin: 16px 0 6px; } p { margin: 8px 0; }
    main, p, li, dd, td, th, a { overflow-wrap: anywhere; }
    code { background: #eef1f5; border: 1px solid #dfe3ea; border-radius: 5px; padding: 1px 4px; font-size: 12px; }
    pre { background: #eef1f5; border: 1px solid #dfe3ea; border-radius: 9px; padding: 10px 12px;
          overflow-x: auto; font-size: 12px; }
    table { border-collapse: collapse; width: 100%; font-size: 13px; margin: 8px 0; display: block; overflow-x: auto; }
    th, td { border-bottom: 1px solid #dfe3ea; padding: 6px 10px; text-align: left; vertical-align: top; }
    dt { color: #5b6472; float: left; clear: left; width: 130px; } dd { margin: 0 0 4px 140px; word-break: break-all; }
    .verdict { font-weight: 700; }
    .lead { color: #5b6472; }
    .part { border-top: 1px solid #dfe3ea; margin-top: 18px; padding-top: 6px; }
    .toc-lite { display: flex; flex-wrap: wrap; gap: 10px; font-size: 12px; margin: 8px 0 4px; }
    .toc-lite span { color: #5b6472; }
    .toc-lite a { color: #4f46e5; text-decoration: none; }
    """

    @staticmethod
    def _report_part(anchor: str, title: str, lead: str, content: list[str]) -> dict:
        return {"id": anchor, "title": title, "lead": lead, "html": "\n".join(content)}

    def report_sections(self, ticket_id: str, ticket: dict | None = None,
                        events: list[dict] | None = None) -> list[dict]:
        """The report as named, introduced sections: the board tabs and the HTML page share them."""
        ticket = ticket or self.get(ticket_id)
        events = self.events(ticket_id) if events is None else events
        esc = escape
        sections: list[dict] = []

        summary = ["<dl>"]
        for label, value, mono in self.report_facts(ticket):
            shown = f"<code>{esc(value)}</code>" if mono else esc(value)
            summary.append(f"<dt>{esc(label)}</dt><dd>{shown}</dd>")
        if ticket.get("pr_url"):
            summary.append(f"<dt>Compare / PR</dt><dd>{self._safe_link(ticket['pr_url'], ticket['pr_url'])}</dd>")
        if ticket.get("auto_merge_status"):
            summary.append(f"<dt>Auto-merge</dt><dd>{esc(ticket['auto_merge_status'])}</dd>")
        if ticket.get("merge_state"):
            merged = esc(str(ticket.get("merge_state") or ""))
            if ticket.get("merge_commit"):
                merged += f" · commit <code>{esc(str(ticket['merge_commit'])[:12])}</code>"
            if ticket.get("merged_at"):
                merged += f" · {esc(ticket['merged_at'])}"
            summary.append(f"<dt>Merge</dt><dd>{merged}</dd>")
            if ticket.get("merge_detail"):
                summary.append(f"<dt>Merge detail</dt><dd>{esc(ticket['merge_detail'])}</dd>")
            if ticket.get("merge_checks"):
                summary.append(f"<dt>Merge checks</dt><dd>{esc(ticket['merge_checks'])}</dd>")
        if ticket.get("deploy_state"):
            deployed = esc(str(ticket.get("deploy_state") or ""))
            if ticket.get("deploy_commit"):
                deployed += f" · commit <code>{esc(str(ticket['deploy_commit'])[:12])}</code>"
            if ticket.get("deploy_finished_at"):
                deployed += f" · {esc(ticket['deploy_finished_at'])}"
            summary.append(f"<dt>Deploy</dt><dd>{deployed}</dd>")
            if ticket.get("deploy_detail"):
                summary.append(f"<dt>Deploy detail</dt><dd>{esc(ticket['deploy_detail'])}</dd>")
        summary.append("</dl>")
        sections.append(self._report_part("summary", "Summary", "The facts of the ticket.", summary))

        if ticket["test_cmd"]:
            sections.append(self._report_part(
                "test", "Test command",
                "The command the host ran after the thread finished; its exit code is the proof.",
                [f"<pre><code>{esc(ticket['test_cmd'])}</code></pre>"],
            ))
        if ticket["body"]:
            sections.append(self._report_part(
                "description", "What was asked",
                "The ticket body, handed to the agent verbatim.",
                [f"<p>{esc(strip_control(ticket['body']))}</p>"],
            ))
        sections.extend(self._result_sections(ticket_id, ticket))
        sections.extend(self._deliverable_section(ticket))

        evidence = [f"<p>{esc(strip_control(ticket['note']) or 'no evidence note yet')}</p>"]
        approval = self.approval_state(ticket_id)
        if approval != "none":
            evidence.append(f"<p><strong>Approval</strong>: {esc(approval)}</p>")
        if ticket.get("proof"):
            evidence += ["<h3>Test output</h3>", f"<pre>{esc(strip_control(ticket['proof']))}</pre>"]
        manifest = evidence_lib.load_manifest(ticket.get("evidence_path"))
        if manifest:
            verify = manifest.get("verify_command") or {}
            test = manifest.get("test") or {}
            commit = manifest.get("commit") or {}
            result = manifest.get("verification") or {}
            evaluation = manifest.get("eval") or {}
            evidence += [
                "<h3>Evidence manifest</h3>",
                "<dl>",
                f"<dt>Manifest</dt><dd><code>{esc(ticket.get('evidence_path'))}</code></dd>",
                f"<dt>Risk / trust</dt><dd>{esc(manifest.get('ticket', {}).get('risk_tier', '?'))} / "
                f"{esc(manifest.get('ticket', {}).get('trust_level', '?'))}</dd>",
                f"<dt>Risk reasons</dt><dd>{esc('; '.join(manifest.get('ticket', {}).get('risk_reasons') or []) or 'none')}</dd>",
                f"<dt>Start SHA</dt><dd><code>{esc((manifest.get('commit') or {}).get('start_sha') or '-')}</code></dd>",
                f"<dt>Verify command</dt><dd><code>{esc(verify.get('command') or '-')}</code> "
                f"(repo-owned: {'yes' if verify.get('repo_owned') else 'no'})</dd>",
                f"<dt>Test result</dt><dd>{'PASS' if test.get('passed') else 'not PASS'}</dd>",
                f"<dt>Commit</dt><dd><code>{esc(commit.get('sha') or '-')}</code></dd>",
                f"<dt>Verification result</dt><dd>{esc(result.get('result') or 'not recorded')}</dd>",
                f"<dt>Verification source</dt><dd>{esc(result.get('source') or 'not recorded')}</dd>",
                f"<dt>Verification command</dt><dd><code>{esc(result.get('command') or '-')}</code></dd>",
                f"<dt>Verification exit / duration</dt><dd>"
                f"{esc(str(result.get('exit_code')) if result.get('exit_code') is not None else 'not recorded')} / "
                f"{esc(str(result.get('duration_ms')) + ' ms' if result.get('duration_ms') is not None else 'not recorded')}</dd>",
                f"<dt>Verification baseline</dt><dd><code>{esc(result.get('baseline') or '-')}</code></dd>",
                f"<dt>Verification recorded</dt><dd>{esc(result.get('recorded_at') or '-')}</dd>",
                f"<dt>Reviewer</dt><dd>{esc(result.get('reviewer_verdict') or 'not decided')} "
                f"({esc(result.get('reviewer_provider') or '?')} / {esc(result.get('reviewer_model') or '?')})</dd>",
                f"<dt>Eval</dt><dd>{esc(evaluation.get('result') or 'not required/recorded')}</dd>",
                "</dl>",
            ]
            if result.get("output"):
                evidence += ["<h4>Verification output</h4>", f"<pre>{esc(result['output'])}</pre>"]
            merge = manifest.get("merge") or {}
            if merge.get("state"):
                merged = esc(str(merge.get("state") or ""))
                if merge.get("commit"):
                    merged += f" · commit <code>{esc(str(merge['commit'])[:12])}</code>"
                if merge.get("merged_at"):
                    merged += f" · merged {esc(merge['merged_at'])}"
                evidence += [
                    "<h3>Merge observation</h3>",
                    "<dl>",
                    f"<dt>State</dt><dd>{merged}</dd>",
                    f"<dt>Detail</dt><dd>{esc(merge.get('detail') or '-')}</dd>",
                    f"<dt>Checks</dt><dd>{esc(merge.get('checks') or '-')}</dd>",
                    f"<dt>Attempts</dt><dd>{esc(str(merge.get('attempts', 0)))}</dd>",
                    "</dl>",
                ]
            deploy = manifest.get("deploy") or {}
            if deploy.get("state"):
                deployed = esc(str(deploy.get("state") or ""))
                evidence += [
                    "<h3>Deploy observation</h3>",
                    "<dl>",
                    f"<dt>State</dt><dd>{deployed}</dd>",
                    f"<dt>Detail</dt><dd>{esc(deploy.get('detail') or '-')}</dd>",
                    f"<dt>Command</dt><dd><code>{esc(deploy.get('command') or '-')}</code></dd>",
                    f"<dt>Exit code</dt><dd>{esc(str(deploy.get('exit_code')) if deploy.get('exit_code') is not None else 'not recorded')}</dd>",
                    f"<dt>Finished</dt><dd>{esc(deploy.get('finished_at') or '-')}</dd>",
                    "</dl>",
                ]
                if deploy.get("output"):
                    evidence += ["<h4>Deploy output</h4>", f"<pre>{esc(deploy['output'])}</pre>"]
            artifacts = manifest.get("artifacts") or []
            if artifacts:
                evidence.append(
                    "<table><thead><tr><th>Kind</th><th>Path</th><th>SHA-256</th><th>Produced by</th></tr></thead><tbody>"
                )
                for item in artifacts:
                    evidence.append(
                        f"<tr><td>{esc(item.get('kind', ''))}</td><td><code>{esc(item.get('path', ''))}</code></td>"
                        f"<td><code>{esc(item.get('sha256') or '-')}</code></td><td>{esc(item.get('produced_by', ''))}</td></tr>"
                    )
                evidence.append("</tbody></table>")
            else:
                evidence.append("<p>No artifact paths/hashes were attached.</p>")
        sections.append(self._report_part(
            "evidence", "Evidence",
            "What the host recorded, independently of the agent's own words.", evidence,
        ))

        verdict = (ticket.get("verify_verdict") or "").strip()
        if verdict or ticket.get("verify_attempt"):
            review = ["<dl>"]
            for label, value, mono in self.review_facts(ticket):
                shown = f"<code>{esc(value)}</code>" if mono else esc(value)
                review.append(f"<dt>{esc(label)}</dt><dd>{shown}</dd>")
            review.append("</dl>")
            if ticket.get("verify_findings"):
                review += ["<h3>Findings</h3>",
                           f'<div class="findings">{markdown_to_html(strip_control(ticket["verify_findings"]), heading_offset=2)}</div>']
            sections.append(self._report_part(
                "review", "Independent review",
                "A second thread, in a fresh context, judged the work against the ticket and the "
                "recorded evidence.", review,
            ))

        history = ["<table><thead><tr><th>Time</th><th>Event</th><th>Detail</th></tr></thead><tbody>"]
        for event in events:
            history.append(
                f"<tr><td>{esc(event['at'][:19])}</td><td>{esc(event['kind'])}</td>"
                f"<td>{esc(one_line(event['detail']))}</td></tr>"
            )
        history.append("</tbody></table>")
        sections.append(self._report_part(
            "history", "History", "Every state change and stage action, in order.", history,
        ))
        return sections

    def report_html(self, ticket_id: str, document: bool = False, ticket: dict | None = None,
                    events: list[dict] | None = None) -> str:
        """The report as one page: a fragment, or a full document for every served page."""
        ticket = ticket or self.get(ticket_id)
        esc = escape
        sections = self.report_sections(ticket_id, ticket=ticket, events=events)
        links = "".join(f'<a href="#{s["id"]}">{esc(s["title"])}</a>' for s in sections)
        body: list[str] = [
            f"<h1>{esc(ticket['id'])} · {esc(strip_control(ticket['title']))}</h1>",
            '<p class="lead">The report generated from the ticket, its evidence and its event history. '
            "It is final when the ticket reaches <code>done</code>; blocked or in-flight tickets show "
            "their current record. The Independent review section is one part of this record, not the "
            "whole report; nothing here is written by hand.</p>",
            f'<nav class="toc-lite" aria-label="Report sections"><span>Jump to:</span>{links}</nav>',
        ]
        for section in sections:
            body += [
                f'<section class="part" id="{section["id"]}">',
                f"<h2>{esc(section['title'])}</h2>",
                f'<p class="lead">{esc(section["lead"])}</p>',
                section["html"],
                "</section>",
            ]
        fragment = "\n".join(body)
        if not document:
            return fragment
        return (
            "<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            # The standalone page is served by the board too, so it names the board's own
            # favicon instead of leaving the browser to ask for a missing /favicon.ico.
            # Saved as a file the link is inert, which costs nothing and breaks nothing.
            "<link rel=\"icon\" type=\"image/svg+xml\" href=\"/static/favicon.svg\">\n"
            f"<title>{esc(ticket['id'])} · {esc(ticket['title'])}</title>\n"
            f"<style>{self.REPORT_STYLE}</style>\n</head>\n<body>\n<main>\n"
            f"{fragment}\n</main>\n</body>\n</html>\n"
        )

    def events(self, ticket_id: str) -> list[dict]:
        rows = self.con.execute(
            "select * from events where ticket_id=? order by event_id", (ticket_id,)
        ).fetchall()
        return [dict(row) for row in rows]
