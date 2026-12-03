#!/usr/bin/env python3
"""Rotate the bridge audit log in place, keeping a bounded number of archives.

    python3 scripts/rotate_audit.py                      # rotate above 10 MiB, keep 7
    python3 scripts/rotate_audit.py --dry-run            # report, change nothing
    python3 scripts/rotate_audit.py --max-bytes 1048576 --keep 3

`bridge/t3_bridge.py` appends one JSON line per command and decision to
`~/.local/state/t3-bridge/audit.jsonl` and never truncates it, so the file grows for the
life of the install. Rotation is manual and bounded: when the live file is larger than
`--max-bytes` it is renamed to `audit.jsonl.<UTC stamp>`, a fresh empty live file is
created, and archives beyond `--keep` are removed.

Safety rules this script keeps:

- the rename is one `os.replace` inside the same directory, so the log is never
  truncated and a reader sees either the old name or the new one;
- a run at or under the threshold changes nothing, so unrotated lines are never lost;
- pruning happens only after the rotation and the fresh live file have both succeeded,
  and it only ever unlinks rotation archives (`<name>.<stamp>`), never the live log or
  another file in the directory — a stamp-shaped archive is prunable whether this script
  or a hand-written `mv` created it;
- the fresh live file is written with mode 600 and is owned by the user running this
  script, so the script refuses to run as any user but the one that owns the log: an
  append by the bridge must keep working, and the log stays private to that user;
- failures are one `rotation failed: …` line and a non-zero exit, not a traceback.

Stopping the bridge is not required: every append opens and closes the file on its own,
so a line written mid-rename lands in the archive and stays available.

Run it as the bridge user (the owner of `audit.jsonl`), never through `sudo`.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PATH = Path.home() / ".local/state/t3-bridge/audit.jsonl"
DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_KEEP = 7
LIVE_MODE = 0o600
STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
MAX_COLLISIONS = 1000
# Only names this script writes are candidates for pruning: `.<stamp>` or `.<stamp>-N`.
ARCHIVE_SUFFIX = re.compile(r"^\d{8}T\d{6}Z(?:-\d+)?$")


@dataclass(frozen=True)
class Rotation:
    """What one run did — or, with `dry_run`, what it would have done."""

    path: Path
    size: int
    max_bytes: int
    keep: int
    archive: Path | None = None
    pruned: tuple[Path, ...] = ()
    remaining: int = 0
    dry_run: bool = False

    @property
    def rotated(self) -> bool:
        return self.archive is not None


def archives(path: Path) -> list[Path]:
    """Every rotated sibling of `path`, oldest first; unrelated files are ignored.

    Archives are named `<live name>.<stamp>`, which sorts by time, so name order is
    age order. The stamp shape is the only test: an archive made by hand or by an
    older run is a prune target like any other, while `audit.jsonl.bak` or another
    log in the same directory is never one. An unreadable directory raises instead
    of looking empty, so retention cannot silently under-count.
    """
    prefix = f"{path.name}."
    entries = list(path.parent.iterdir())
    return sorted(
        (
            entry
            for entry in entries
            if entry.name.startswith(prefix)
            and ARCHIVE_SUFFIX.match(entry.name[len(prefix):])
            and not entry.is_dir()
        ),
        key=lambda entry: entry.name,
    )


def prune_list(survivors: list[Path], keep: int, protect: Path | None = None) -> list[Path]:
    """The oldest archives beyond `keep`, never `protect` (the archive just written).

    `survivors` is sorted by name first, because a clock that stepped backwards makes
    the newest archive sort oldest; without the sort and the `protect` exclusion that
    archive would be pruned in the same run that wrote it. `keep <= 0` keeps every
    rotation.
    """
    if keep <= 0:
        return []
    excess = len(survivors) - keep
    if excess <= 0:
        return []
    candidates = sorted(
        (entry for entry in survivors if entry != protect), key=lambda entry: entry.name
    )
    return candidates[:excess]


def archive_path(path: Path, moment: datetime) -> Path:
    """A not-yet-taken archive name for `moment`, adding `-N` on a same-second collision."""
    base = f"{path.name}.{moment.strftime(STAMP_FORMAT)}"
    candidate = path.parent / base
    for counter in range(1, MAX_COLLISIONS + 1):
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
        candidate = path.parent / f"{base}-{counter}"
    raise RuntimeError(f"{path.parent} has too many archives stamped {base}")


def create_live(path: Path) -> None:
    """Create the empty live file (mode 600), so `tail -f` and the bridge agree.

    Mode 600 is intentional: the audit log names every command and decision, so only
    the bridge user may read it. Widening to the old file's 664 would hand the log to
    every account on the host, so the ownership check in `rotate()` protects the
    bridge's append instead.
    """
    handle = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, LIVE_MODE)
    os.close(handle)


def rotate(
    path: Path | str,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    keep: int = DEFAULT_KEEP,
    dry_run: bool = False,
    moment: datetime | None = None,
) -> Rotation:
    """Rotate `path` when it is larger than `max_bytes`, pruning down to `keep`."""
    if max_bytes < 0:
        raise ValueError("--max-bytes must be zero or greater")
    if keep < 0:
        raise ValueError("--keep must be zero or greater")
    path = Path(path).expanduser()
    if path.is_symlink():
        raise ValueError(f"{path} is a symbolic link; rotate the regular file it points at")
    if path.is_dir():
        raise ValueError(f"{path} is a directory, not the audit log")
    try:
        status = path.stat()
    except FileNotFoundError:
        raise FileNotFoundError(f"{path} does not exist") from None
    if status.st_uid != os.geteuid():
        # The fresh live file would belong to this user, so the bridge could no longer
        # append (and, run as root, every later append would still succeed as root).
        raise PermissionError(
            f"{path} is owned by uid {status.st_uid}, not the current user "
            f"(uid {os.geteuid()}); run this as the user that runs the bridge, not with sudo"
        )
    size = status.st_size
    existing = archives(path)
    if size <= max_bytes:
        # Nothing is rotated, so nothing is pruned either: a small log costs no evidence.
        return Rotation(
            path=path, size=size, max_bytes=max_bytes, keep=keep,
            remaining=len(existing), dry_run=dry_run,
        )

    archive = archive_path(path, moment or datetime.now(timezone.utc))
    survivors = sorted([*existing, archive], key=lambda entry: entry.name)
    pruned = prune_list(survivors, keep, archive)
    result = Rotation(
        path=path, size=size, max_bytes=max_bytes, keep=keep, archive=archive,
        pruned=tuple(pruned), remaining=len(survivors) - len(pruned), dry_run=dry_run,
    )
    if dry_run:
        return result

    # Flush what the bridge already appended, then swap names in one step.
    with path.open("rb") as handle:
        os.fsync(handle.fileno())
    os.replace(path, archive)
    create_live(path)
    for old in pruned:
        old.unlink()
    return result


def summary(result: Rotation) -> list[str]:
    """Operator-facing lines describing one run."""
    if not result.rotated:
        return [
            f"no rotation: {result.path} is {result.size} bytes, at or under the "
            f"{result.max_bytes}-byte threshold"
        ]
    lead = "would " if result.dry_run else ""
    lines = [f"{lead}rotate: {result.path} -> {result.archive} ({result.size} bytes)"]
    if not result.dry_run:
        lines.append(f"created: {result.path} (empty, mode {LIVE_MODE:o})")
    for old in result.pruned:
        lines.append(f"{lead}prune: {old}")
    kept = "every rotation is kept" if result.keep <= 0 else f"keep {result.keep}"
    lines.append(f"{lead}keep: {result.remaining} rotated file(s) ({kept})")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--path", default=str(DEFAULT_PATH), help="live audit log (default: %(default)s)"
    )
    parser.add_argument(
        "--max-bytes", type=int, default=DEFAULT_MAX_BYTES,
        help="rotate when the live file is larger than this (default: %(default)s)",
    )
    parser.add_argument(
        "--keep", type=int, default=DEFAULT_KEEP,
        help="rotated files to keep, newest first (default: %(default)s; 0 = keep every rotation)",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="report what would happen and change nothing"
    )
    args = parser.parse_args(argv)
    try:
        result = rotate(
            Path(args.path), max_bytes=args.max_bytes, keep=args.keep, dry_run=args.dry_run
        )
    except (OSError, RuntimeError, ValueError) as exc:
        # Expected failures (missing file, permissions, a directory, a bad limit) are one
        # line for the operator; a genuine bug keeps its traceback.
        print(f"rotation failed: {exc}", file=sys.stderr)
        return 1
    for line in summary(result):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
