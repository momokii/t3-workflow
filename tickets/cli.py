#!/usr/bin/env python3
"""CLI for the ticket store.

    python3 tickets/cli.py init
    python3 tickets/cli.py add "Title" --project t3-workflow --profile fast --test "python3 -m unittest"
    python3 tickets/cli.py list [--status ready]
    python3 tickets/cli.py show T-0001
    python3 tickets/cli.py move T-0001 ready
    python3 tickets/cli.py profiles
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backup import (  # noqa: E402
    DB_KEY,
    SOURCE_KEYS,
    backup_snapshot,
    default_attachments_dir,
    default_audit_path,
    default_evidence_dir,
    default_reports_dir,
)
from outcomes import OutcomeCaptureError, capture_thread_outcomes, git_change_set  # noqa: E402
import eval_gate  # noqa: E402
import evidence  # noqa: E402
import policy  # noqa: E402
from project_test import detect_test_command_info  # noqa: E402
from store import (  # noqa: E402
    CONFIG_PATH,
    DB_PATH,
    STATUSES,
    TicketError,
    TicketStore,
    load_config,
    project_defaults,
    resolve_profile,
)


def project_root(project: str, t3_db: Path | str | None = None) -> Path | None:
    """Resolve a project title to its workspace through T3's database (read-only)."""
    if project.startswith("/"):
        return Path(project)
    db = Path(t3_db or os.environ.get("T3_DB_PATH", Path.home() / ".t3/userdata/statev2.sqlite"))
    if not db.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        try:
            row = con.execute(
                "select workspace_root from projection_projects"
                " where deleted_at is null and lower(title)=lower(?)",
                (project,),
            ).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    return Path(row[0]) if row else None


def detected_test_command(project: str) -> str:
    root = project_root(project)
    if root is None:
        return ""
    info = detect_test_command_info(root)
    if info["needs_setup"]:
        print(
            f"detected {info['command'] or info['source']} but it needs setup; pass --test",
            file=sys.stderr,
        )
        return ""
    return info["command"]


def explicit_path(value: str) -> Path:
    """A path given on the command line must name something.

    A blank value would become `Path(".")`, so `backup --reports ""` would snapshot
    the working directory. Reject it instead of silently guessing a directory.
    """
    if not value.strip():
        raise argparse.ArgumentTypeError("must not be blank; omit the flag for the state default")
    return Path(value).expanduser()


def print_ticket(ticket: dict, events: list[dict] | None = None) -> None:
    print(f"{ticket['id']}  [{ticket['status']}]  p{ticket['priority']}  {ticket['title']}")
    print(f"  project : {ticket['project']}")
    print(f"  profile : {ticket['model_profile'] or '(config default)'}")
    print(f"  risk    : {ticket.get('risk_tier') or 'high'} · trust {ticket.get('trust_level') or 'T0'}")
    if ticket["test_cmd"]:
        print(f"  test    : {ticket['test_cmd']}")
    if ticket["thread_id"]:
        print(f"  thread  : {ticket['thread_id']}")
    if ticket.get("verify_result"):
        source = str(ticket.get("verify_result_source") or "").strip()
        suffix = f" · source {source}" if source else ""
        print(
            f"  verify  : {ticket['verify_result']} "
            f"{ticket.get('verify_result_detail') or ''}{suffix}".rstrip()
        )
    if ticket.get("verify_verdict") or ticket.get("verify_attempt"):
        verdict = ticket.get("verify_verdict") or "pending"
        reviewer = " / ".join(part for part in (ticket.get("verify_provider"), ticket.get("verify_model")) if part)
        attempt = ticket.get("verify_attempt") or 0
        suffix = f" · {reviewer}" if reviewer else ""
        print(f"  review  : {verdict} · attempt {attempt}{suffix}")
        findings = (ticket.get("verify_findings") or "").strip()
        if findings:
            print("  findings:")
            for line in findings.splitlines()[:8]:
                print(f"    {line[:110]}")
    if ticket["note"]:
        print(f"  note    : {ticket['note']}")
    if events:
        print("  history :")
        for event in events:
            print(f"    - {event['at'][:19]}  {event['kind']}  {event['detail']}")


def run_backup(store: TicketStore, args: argparse.Namespace) -> None:
    """Write one snapshot and print its paths; `main` reports a failure."""
    snapshot = backup_snapshot(
        store,
        Path(args.out),
        reports_dir=Path(args.reports),
        attachments_dir=Path(args.attachments),
        evidence_dir=Path(args.evidence),
        audit_path=Path(args.audit),
        keep=args.keep,
        offsite=Path(args.offsite) if args.offsite else None,
    )
    print(f"backup: {snapshot[DB_KEY]}")
    for key in SOURCE_KEYS:
        if key in snapshot:
            print(f"backup {key}: {snapshot[key]}")
    if "offsite" in snapshot:
        print(f"offsite: {snapshot['offsite']}")
    for old in snapshot["pruned"]:
        print(f"pruned: {old.name}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", default=str(DB_PATH))
    parser.add_argument("--config", default=str(CONFIG_PATH))
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create the database and its tables")
    sub.add_parser("profiles", help="list the model profiles from config")

    add = sub.add_parser("add", help="create a ticket")
    add.add_argument("title")
    add.add_argument("--project", required=True)
    add.add_argument("--body", default="")
    add.add_argument("--profile", default="", help="profile name in config; empty = defaults.profile")
    add.add_argument("--test", dest="test_cmd", default="")
    add.add_argument("--priority", type=int, default=3)
    add.add_argument("--status", default="backlog", choices=STATUSES)
    add.add_argument("--risk-tier", default="", help="low|medium|high; empty = config default")
    add.add_argument("--trust-level", default="", help="T0..T4; empty = project/default setting")

    listing = sub.add_parser("list", help="list tickets")
    listing.add_argument("--status", default=None, choices=STATUSES)

    show = sub.add_parser("show", help="show one ticket")
    show.add_argument("ticket")

    move = sub.add_parser("move", help="move a ticket to another status")
    move.add_argument("ticket")
    move.add_argument("status", choices=STATUSES)
    move.add_argument("--note", default="")
    move.add_argument("--force", action="store_true", help="skip the state machine (human override)")

    backup = sub.add_parser(
        "backup",
        help="copy the database, reports, evidence manifests, attachments and audit log to a folder",
    )
    backup.add_argument(
        "--out", type=explicit_path, default=str(Path.home() / ".local/state/t3-workflow/backups")
    )
    backup.add_argument("--keep", type=int, default=7, help="how many recent backups to keep (0 = all)")
    backup.add_argument("--offsite", default="", help="also copy this snapshot to a second directory")
    backup.add_argument("--reports", type=explicit_path, default=str(default_reports_dir()))
    backup.add_argument("--attachments", type=explicit_path, default=str(default_attachments_dir()))
    backup.add_argument("--evidence", type=explicit_path, default=str(default_evidence_dir()))
    backup.add_argument("--audit", type=explicit_path, default=str(default_audit_path()))

    edit = sub.add_parser("edit", help="change the human-owned fields of a ticket")
    edit.add_argument("ticket")
    edit.add_argument("--title")
    edit.add_argument("--body")
    edit.add_argument("--test", dest="test_cmd")
    edit.add_argument("--priority", type=int)
    edit.add_argument("--profile")
    edit.add_argument("--provider")
    edit.add_argument("--model")
    edit.add_argument("--attachment")
    edit.add_argument("--risk-tier")
    edit.add_argument("--trust-level")
    edit.add_argument("--force", action="store_true", help="edit a ticket a stage is working on")

    delete = sub.add_parser("delete", help="delete a ticket, keeping its report and history")
    delete.add_argument("ticket")
    delete.add_argument("--yes", action="store_true", help="required: deletion is irreversible")

    report = sub.add_parser("report", help="write the markdown report for one ticket")
    report.add_argument("ticket")
    report.add_argument("--out", default="", help="target path; empty = print to stdout")

    backfill = sub.add_parser(
        "backfill", help="capture dev outcomes/release changes and rewrite done reports"
    )
    backfill.add_argument("tickets", nargs="*", help="ticket ids; empty = every done ticket")
    backfill.add_argument("--base", default="", help="release base branch; default config release.baseBranch")

    verification = sub.add_parser("verify-result", help="record a verification skill/flow verdict")
    verification.add_argument("ticket")
    verification.add_argument("result", choices=("PASS", "FAIL", "BLOCKED"))
    verification.add_argument("--details", default="")

    artifact = sub.add_parser("artifact", help="attach an evidence artifact path and SHA-256")
    artifact.add_argument("ticket")
    artifact.add_argument("--type", dest="kind", required=True)
    artifact.add_argument("--path", required=True)
    artifact.add_argument("--produced-by", default="host")
    artifact.add_argument("--build-sha", default="")

    evaluation = sub.add_parser("eval-result", help="validate and record an eval report for a ticket")
    evaluation.add_argument("ticket")
    evaluation.add_argument("--file", required=True)

    manifest = sub.add_parser("evidence-manifest", help="write the structured evidence manifest")
    manifest.add_argument("ticket")

    false_accept = sub.add_parser("false-accept", help="record reviewer ACCEPT that later proved wrong")
    false_accept.add_argument("ticket")
    false_accept.add_argument("--detail", default="reviewer ACCEPT was wrong")

    trust = sub.add_parser("trust", help="manual project trust promotion (config + audit)")
    trust.add_argument("--project", required=True)
    trust.add_argument("--level", required=True, choices=policy.TRUST_LEVELS)
    trust.add_argument("--reason", default="")
    trust.add_argument("--show", action="store_true", help="show the audit rows without changing config")

    args = parser.parse_args()
    backfill_failed = False
    store = TicketStore(Path(args.db), Path(args.config))
    try:
        if args.command == "init":
            print(f"database ready: {store.path}")
        elif args.command == "profiles":
            config = load_config(Path(args.config))
            for name, profile in sorted((config.get("models") or {}).items()):
                mark = " (default)" if name == (config.get("defaults") or {}).get("profile") else ""
                print(f"{name}{mark}: {profile.get('provider')} / {profile.get('model')}")
        elif args.command == "add":
            defaults = project_defaults(load_config(Path(args.config)), args.project)
            test_cmd = args.test_cmd or defaults.get("test_cmd", "") or detected_test_command(args.project)
            ticket = store.add(
                title=args.title,
                project=args.project,
                body=args.body,
                model_profile=args.profile or defaults.get("profile", ""),
                test_cmd=test_cmd,
                priority=args.priority,
                status=args.status,
                risk_tier=args.risk_tier,
                trust_level=args.trust_level,
            )
            print_ticket(ticket)
        elif args.command == "list":
            tickets = store.list(args.status)
            if not tickets:
                print("(no tickets)")
            for ticket in tickets:
                print(f"{ticket['id']}  [{ticket['status']:11}] p{ticket['priority']}  {ticket['title'][:60]}")
        elif args.command == "show":
            print_ticket(store.get(args.ticket), store.events(args.ticket))
        elif args.command == "move":
            print_ticket(store.move(args.ticket, args.status, args.note, force=args.force))
        elif args.command == "backup":
            # Expected failures (bad path, full disk, locked database, offsite == out) are
            # one line for the operator and the timer; a genuine bug keeps its traceback.
            try:
                run_backup(store, args)
            except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
                print(f"backup failed: {exc}", file=sys.stderr)
                return 1
        elif args.command == "edit":
            ticket = store.update(
                args.ticket,
                force=args.force,
                title=args.title,
                body=args.body,
                test_cmd=args.test_cmd,
                priority=args.priority,
                model_profile=args.profile,
                provider=args.provider,
                model=args.model,
                attachment_path=args.attachment,
                risk_tier=args.risk_tier,
                trust_level=args.trust_level,
            )
            print_ticket(ticket)
        elif args.command == "delete":
            if not args.yes:
                print("refusing to delete without --yes", file=sys.stderr)
                return 2
            removed = store.delete(args.ticket)
            print(f"deleted {removed['id']} · {removed['title']} (report kept)")
        elif args.command == "report":
            text = store.report(args.ticket)
            if args.out:
                out = Path(args.out)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(text, encoding="utf-8")
                print(f"report written: {out}")
            else:
                print(text)
        elif args.command == "verify-result":
            print_ticket(store.set_verification_result(args.ticket, args.result, args.details))
        elif args.command == "artifact":
            try:
                ticket = evidence.add_artifact(
                    store, args.ticket, args.kind, args.path,
                    produced_by=args.produced_by, build_sha=args.build_sha,
                )
            except ValueError as exc:
                print(f"artifact rejected: {exc}", file=sys.stderr)
                return 2
            print_ticket(ticket)
        elif args.command == "eval-result":
            config = load_config(Path(args.config))
            result = eval_gate.validate_report_file(
                args.file, config,
                key_path=(config.get("evals") or {}).get("holdoutKey") or None,
            )
            store.set_eval_result(args.ticket, result["result"], args.file,
                                  "; ".join(result.get("reasons") or []))
            evidence.add_artifact(store, args.ticket, "eval", args.file, produced_by="host")
            print(f"{args.ticket}: eval {result['result']}")
            for reason in result.get("reasons") or []:
                print(f"  - {reason}", file=sys.stderr)
            if not result["ok"]:
                return 1
        elif args.command == "evidence-manifest":
            config = load_config(Path(args.config))
            print(evidence.write_manifest(store, args.ticket, config))
        elif args.command == "false-accept":
            print_ticket(store.record_false_accept(args.ticket, args.detail))
        elif args.command == "trust":
            if args.show:
                for row in store.trust_audit():
                    print(f"{row['at'][:19]}  {row['project']}  {row['trust_level']}  {row['reason']}")
                return 0
            try:
                change = policy.promote_project_trust(
                    Path(args.config), args.project, args.level, args.reason,
                )
            except (OSError, ValueError) as exc:
                print(f"trust update failed: {exc}", file=sys.stderr)
                return 2
            store.record_trust_audit(args.project, change["new"], args.reason)
            print(
                f"{args.project}: trust {change['old']} → {change['new']} "
                f"({args.reason or 'no reason'})"
            )
        elif args.command == "backfill":
            config = load_config(Path(args.config))
            base = args.base or (config.get("release") or {}).get("baseBranch") or "main"
            tickets = ([store.get(ticket_id) for ticket_id in args.tickets]
                       if args.tickets else store.list("done"))
            for ticket in tickets:
                ticket_id = ticket["id"]
                if ticket.get("thread_id"):
                    try:
                        capture_thread_outcomes(store, config, ticket_id, ticket["thread_id"])
                    except OutcomeCaptureError as exc:
                        print(f"{ticket_id}: outcome capture failed: {exc}", file=sys.stderr)
                        backfill_failed = True
                root = project_root(ticket["project"], (config.get("t3") or {}).get("dbPath"))
                if root and ticket.get("branch"):
                    sha, files, stat = git_change_set(root, ticket["branch"], base)
                    if sha:
                        store.set_release_changes(ticket_id, sha, files, stat)
                    else:
                        print(
                            f"{ticket_id}: release branch {ticket['branch']} is unavailable; "
                            "keeping the recorded change set",
                            file=sys.stderr,
                        )
                target = store.write_report(ticket_id)
                print(f"{ticket_id}: report written: {target}")
    except TicketError as exc:
        print(f"rejected: {exc}", file=sys.stderr)
        return 2
    finally:
        store.close()
    return 1 if backfill_failed else 0


if __name__ == "__main__":
    sys.exit(main())
