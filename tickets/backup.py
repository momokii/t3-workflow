#!/usr/bin/env python3
"""Durable backups: one snapshot carries every piece of ticket evidence.

A snapshot is a flat set of stamp-matched names, so a restore is a copy back
into the state directory:

    tickets-<stamp>.sqlite     database (SQLite backup API, consistent while running)
    reports-<stamp>/           markdown, HTML and PR-body reports
    attachments-<stamp>/       uploaded ticket files
    evidence-<stamp>/          structured JSON evidence manifests
    audit-<stamp>.jsonl        bridge audit evidence

Families that do not exist are skipped. Retention prunes each family to `keep`
newest snapshots and never removes the snapshot just written or unrelated files.
`offsite` is a second directory that receives an independent copy of the same
snapshot, pruned with the same `keep` policy; a copy failure is raised, not
swallowed.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

HOME = Path.home()
STATE_DIR = HOME / ".local/state/t3-workflow"
BRIDGE_STATE_DIR = HOME / ".local/state/t3-bridge"
DEFAULT_KEEP = 7

# One snapshot family per row: (key, glob, is_directory). `*` is the stamp, so the
# snapshot name is the glob with the stamp substituted, and the same glob selects what
# retention may prune. Adding a family is one row here plus its source in
# `backup_snapshot`.
FAMILIES = (
    ("db", "tickets-*.sqlite", False),
    ("reports", "reports-*", True),
    ("attachments", "attachments-*", True),
    ("evidence", "evidence-*", True),
    ("audit", "audit-*.jsonl", False),
)

DB_KEY = "db"
FAMILY_KEYS = tuple(key for key, _, _ in FAMILIES)
SOURCE_KEYS = tuple(key for key in FAMILY_KEYS if key != DB_KEY)

# The database name also carries the stamp; both come from its family row.
DB_PREFIX, DB_SUFFIX = next(glob for key, glob, _ in FAMILIES if key == DB_KEY).split("*", 1)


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


def default_evidence_dir() -> Path:
    """Structured manifests written by the watcher and CLI under T3_EVIDENCE_DIR."""
    return _env_path("T3_EVIDENCE_DIR", STATE_DIR / "evidence")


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
    for _, pattern, is_directory in FAMILIES:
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
    evidence_dir,
    audit_path,
    keep: int = DEFAULT_KEEP,
    offsite=None,
) -> dict:
    """Write one snapshot and return its paths (plus `pruned`).

    Keys present in the result: `stamp`, `db`, then `reports`, `attachments`,
    `evidence`, `audit` only when that source exists, `offsite` when requested,
    and `pruned`.
    """
    out_dir = Path(out_dir).expanduser()
    if offsite is not None and Path(offsite).expanduser().resolve() == out_dir.resolve():
        raise ValueError("offsite must be a different directory from the snapshot directory")
    out_dir.mkdir(parents=True, exist_ok=True)

    db = Path(store.backup(out_dir))
    if not (db.name.startswith(DB_PREFIX) and db.name.endswith(DB_SUFFIX)):
        raise RuntimeError(f"unexpected backup name from the store: {db.name}")
    stamp = db.name[len(DB_PREFIX):-len(DB_SUFFIX)]

    snapshot = {"stamp": stamp, DB_KEY: db}
    sources = {
        "reports": Path(reports_dir).expanduser(),
        "attachments": Path(attachments_dir).expanduser(),
        "evidence": Path(evidence_dir).expanduser(),
        "audit": Path(audit_path).expanduser(),
    }
    missing = [key for key in SOURCE_KEYS if key not in sources]
    if missing:
        raise RuntimeError(f"no source for backup families: {', '.join(missing)}")
    for key, pattern, is_directory in FAMILIES:
        if key == DB_KEY:
            continue
        source = sources[key]
        check = Path.is_dir if is_directory else Path.is_file
        if not check(source):
            continue
        snapshot[key] = _copy_path(source, out_dir / pattern.replace("*", stamp))

    protect = {snapshot[key].resolve() for key in FAMILY_KEYS if key in snapshot}
    pruned = _prune(out_dir, keep, protect)

    if offsite is not None:
        offsite_dir = Path(offsite).expanduser()
        offsite_dir.mkdir(parents=True, exist_ok=True)
        copied = [
            _copy_path(snapshot[key], offsite_dir / snapshot[key].name)
            for key in FAMILY_KEYS
            if key in snapshot
        ]
        pruned.extend(_prune(offsite_dir, keep, {path.resolve() for path in copied}))
        snapshot["offsite"] = offsite_dir

    snapshot["pruned"] = pruned
    return snapshot
