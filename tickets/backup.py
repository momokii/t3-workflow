#!/usr/bin/env python3
"""Durable backups: one snapshot carries every piece of ticket evidence.

A snapshot is a flat set of stamp-matched names, so a restore is a copy back
into the state directory:

    tickets-<stamp>.sqlite     database (SQLite backup API, consistent while running)
    reports-<stamp>/           markdown, HTML and PR-body reports
    attachments-<stamp>/       uploaded ticket files
    audit-<stamp>.jsonl        bridge audit evidence

Families that do not exist are skipped. Retention prunes each family to `keep`
newest snapshots and never removes the snapshot just written or unrelated files.
`offsite` is a second directory that receives an independent copy of the same
snapshot; a copy failure is raised, not swallowed.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

HOME = Path.home()
STATE_DIR = HOME / ".local/state/t3-workflow"
BRIDGE_STATE_DIR = HOME / ".local/state/t3-bridge"
DEFAULT_KEEP = 7

# (glob, is_directory): one family per line, pruned independently.
FAMILIES = (
    ("tickets-*.sqlite", False),
    ("reports-*", True),
    ("attachments-*", True),
    ("audit-*.jsonl", False),
)

FAMILY_KEYS = ("reports", "attachments", "audit")


def _env_path(name: str, fallback: Path) -> Path:
    """Resolve a path env var, treating a blank value as unset.

    `T3_REPORTS_DIR=` would otherwise give `Path("")` -> `Path(".")`, silently
    snapshotting the working directory (and recursing when `--out` is inside it).
    """
    value = os.environ.get(name, "").strip()
    return Path(value).expanduser() if value else fallback


def default_reports_dir() -> Path:
    return _env_path("T3_REPORTS_DIR", STATE_DIR / "reports")


def default_attachments_dir() -> Path:
    return _env_path("T3_ATTACHMENTS_DIR", STATE_DIR / "attachments")


def default_audit_path() -> Path:
    """The bridge owns the audit log; restore it with the rest of the evidence."""
    return _env_path("T3_AUDIT_PATH", BRIDGE_STATE_DIR / "audit.jsonl")


def _copy_path(source: Path, target: Path) -> Path:
    """Copy a file or directory; replace the target so a same-stamp rerun is clean."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
        shutil.copytree(source, target)
    else:
        shutil.copy2(source, target)
    return target


def _prune(directory: Path, keep: int, protect: set[Path]) -> list[Path]:
    """Keep the newest `keep` entries per family; never touch `protect` or strangers."""
    if keep <= 0:
        return []
    removed = []
    for pattern, is_directory in FAMILIES:
        check = Path.is_dir if is_directory else Path.is_file
        entries = sorted(path for path in directory.glob(pattern) if check(path))
        for old in entries[:-keep]:
            if old.resolve() in protect:
                continue
            if old.is_dir():
                shutil.rmtree(old)
            else:
                old.unlink(missing_ok=True)
            removed.append(old)
    return removed


def backup_snapshot(
    store,
    out_dir,
    *,
    reports_dir,
    attachments_dir,
    audit_path,
    keep: int = DEFAULT_KEEP,
    offsite=None,
) -> dict:
    """Write one snapshot and return its paths (plus `pruned`).

    Keys present in the result: `stamp`, `db`, then `reports`, `attachments`,
    `audit` only when that source exists, `offsite` when requested, and `pruned`.
    """
    out_dir = Path(out_dir).expanduser()
    if offsite is not None and Path(offsite).expanduser().resolve() == out_dir.resolve():
        raise ValueError("offsite must be a different directory from the snapshot directory")
    out_dir.mkdir(parents=True, exist_ok=True)

    db = Path(store.backup(out_dir))
    prefix, suffix = "tickets-", ".sqlite"
    if not (db.name.startswith(prefix) and db.name.endswith(suffix)):
        raise RuntimeError(f"unexpected backup name from the store: {db.name}")
    stamp = db.name[len(prefix):-len(suffix)]

    snapshot = {"stamp": stamp, "db": db}
    sources = {
        "reports": Path(reports_dir).expanduser(),
        "attachments": Path(attachments_dir).expanduser(),
        "audit": Path(audit_path).expanduser(),
    }
    for key in FAMILY_KEYS:
        source = sources[key]
        if key == "audit":
            if not source.is_file():
                continue
            target = out_dir / f"audit-{stamp}.jsonl"
        else:
            if not source.is_dir():
                continue
            target = out_dir / f"{key}-{stamp}"
        snapshot[key] = _copy_path(source, target)

    protect = {snapshot[key].resolve() for key in ("db", *FAMILY_KEYS) if key in snapshot}
    pruned = _prune(out_dir, keep, protect)

    if offsite is not None:
        offsite_dir = Path(offsite).expanduser()
        offsite_dir.mkdir(parents=True, exist_ok=True)
        copied = []
        for key in ("db", *FAMILY_KEYS):
            if key not in snapshot:
                continue
            remote = _copy_path(snapshot[key], offsite_dir / snapshot[key].name)
            copied.append(remote)
        protect_offsite = {path.resolve() for path in copied}
        pruned.extend(_prune(offsite_dir, keep, protect_offsite))
        snapshot["offsite"] = offsite_dir

    snapshot["pruned"] = pruned
    return snapshot
