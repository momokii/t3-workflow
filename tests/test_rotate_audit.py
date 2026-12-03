#!/usr/bin/env python3
"""Audit rotation: bounded, atomic, and it never drops a line it did not archive."""

from __future__ import annotations

import io
import os
import shutil
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import rotate_audit as rotation  # noqa: E402

MOMENT = datetime(2026, 2, 1, 3, 4, 5, tzinfo=timezone.utc)


def lines(count: int) -> str:
    """A stand-in audit log: one JSON object per line, like the bridge writes."""
    return "".join(f'{{"at": "2026-02-01T00:00:00+00:00", "action": "command", "n": {n}}}\n'
                   for n in range(count))


class RotationTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="rotate-audit-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.live = self.tmp / "audit.jsonl"

    # -- helpers ---------------------------------------------------------
    def write_live(self, count: int = 20) -> str:
        text = lines(count)
        self.live.write_text(text, encoding="utf-8")
        return text

    def seed_archives(self, count: int) -> list[Path]:
        seeded = []
        for index in range(count):
            path = self.tmp / f"audit.jsonl.202601{index + 1:02d}T000000Z"
            path.write_text(lines(index + 1), encoding="utf-8")
            seeded.append(path)
        return seeded

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rotation.main(argv)
        return code, out.getvalue(), err.getvalue()

    def rotated(self) -> list[Path]:
        return sorted(path for path in self.tmp.glob("audit.jsonl.*") if path.is_file())

    def assert_every_line_preserved(self, original: str) -> None:
        archive_text = "".join(path.read_text(encoding="utf-8") for path in self.rotated())
        live_text = self.live.read_text(encoding="utf-8") if self.live.exists() else ""
        self.assertEqual(
            "".join(sorted((archive_text + live_text).splitlines())),
            "".join(sorted(original.splitlines())),
        )


class ThresholdTests(RotationTestCase):
    def test_a_log_at_or_under_the_threshold_is_left_alone(self) -> None:
        original = self.write_live(5)
        size = self.live.stat().st_size
        result = rotation.rotate(self.live, max_bytes=size)
        self.assertFalse(result.rotated)
        self.assertEqual(result.pruned, ())
        self.assertEqual(result.remaining, 0)
        self.assertEqual(self.rotated(), [])
        self.assertEqual(self.live.read_text(encoding="utf-8"), original)

    def test_a_log_over_the_threshold_is_renamed_and_replaced_by_an_empty_file(self) -> None:
        original = self.write_live(50)
        size = self.live.stat().st_size
        result = rotation.rotate(self.live, max_bytes=size - 1, moment=MOMENT)
        self.assertTrue(result.rotated)
        self.assertEqual(result.size, size)
        self.assertEqual(result.archive, self.tmp / "audit.jsonl.20260201T030405Z")
        self.assertTrue(result.archive.is_file())
        self.assertEqual(result.archive.read_text(encoding="utf-8"), original)
        # The live log exists again, empty, and only its owner can read it.
        self.assertTrue(self.live.is_file())
        self.assertEqual(self.live.read_text(encoding="utf-8"), "")
        self.assertEqual(stat.S_IMODE(self.live.stat().st_mode), 0o600)
        self.assertEqual(result.remaining, 1)
        self.assert_every_line_preserved(original)

    def test_a_zero_threshold_forces_a_rotation_and_an_empty_log_stays(self) -> None:
        self.write_live(1)
        self.assertTrue(rotation.rotate(self.live, max_bytes=0, moment=MOMENT).rotated)
        # Nothing to rotate now: 0 bytes is not larger than 0.
        self.assertFalse(rotation.rotate(self.live, max_bytes=0, moment=MOMENT).rotated)

    def test_the_bridge_keeps_appending_after_a_rotation(self) -> None:
        self.write_live(10)
        rotation.rotate(self.live, max_bytes=1, moment=MOMENT)
        with self.live.open("a", encoding="utf-8") as handle:  # what audit() does
            handle.write('{"action": "approve"}\n')
        self.assertIn('"approve"', self.live.read_text(encoding="utf-8"))
        self.assertNotIn('"approve"', (self.tmp / "audit.jsonl.20260201T030405Z").read_text())


class AppDefaultsTests(RotationTestCase):
    def test_the_defaults_are_the_documented_ones(self) -> None:
        self.assertEqual(Path.home() / ".local/state/t3-bridge/audit.jsonl", rotation.DEFAULT_PATH)
        self.assertEqual(rotation.DEFAULT_MAX_BYTES, 10 * 1024 * 1024)
        self.assertEqual(rotation.DEFAULT_KEEP, 7)

    def test_the_cli_parses_every_documented_flag(self) -> None:
        original = self.write_live(10)
        code, out, err = self.run_cli(
            ["--path", str(self.live), "--max-bytes", "10", "--keep", "2", "--dry-run"]
        )
        self.assertEqual((code, err), (0, ""))
        self.assertIn("would rotate:", out)
        self.assertEqual(self.live.read_text(encoding="utf-8"), original)


class RetentionTests(RotationTestCase):
    def test_keep_prunes_only_the_oldest_archives(self) -> None:
        original = self.write_live(10)
        seeded = self.seed_archives(9)
        result = rotation.rotate(self.live, max_bytes=0, keep=3, moment=MOMENT)
        newest = self.tmp / "audit.jsonl.20260201T030405Z"
        self.assertEqual(result.pruned, tuple(seeded[:7]))
        self.assertEqual(result.remaining, 3)
        self.assertEqual(self.rotated(), [seeded[7], seeded[8], newest])
        for gone in seeded[:7]:
            self.assertFalse(gone.exists(), f"{gone.name} should have been pruned")
        self.assertEqual(newest.read_text(encoding="utf-8"), original)

    def test_keep_zero_rotates_and_deletes_nothing(self) -> None:
        self.write_live(10)
        seeded = self.seed_archives(4)
        result = rotation.rotate(self.live, max_bytes=0, keep=0, moment=MOMENT)
        self.assertEqual(result.pruned, ())
        self.assertEqual(result.remaining, 5)
        self.assertEqual(self.rotated(), [*seeded, self.tmp / "audit.jsonl.20260201T030405Z"])

    def test_a_backwards_clock_never_prunes_the_archive_it_just_wrote(self) -> None:
        original = self.write_live(10)
        seeded = self.seed_archives(3)  # 2026-01-01 .. 2026-01-03, newer than the moment
        old = datetime(2020, 1, 1, tzinfo=timezone.utc)
        result = rotation.rotate(self.live, max_bytes=0, keep=1, moment=old)
        self.assertEqual(result.archive, self.tmp / "audit.jsonl.20200101T000000Z")
        # Sorted by name the new archive is the oldest, so it must be protected explicitly.
        self.assertNotIn(result.archive, result.pruned)
        self.assertTrue(result.archive.is_file())
        self.assertEqual(result.archive.read_text(encoding="utf-8"), original)
        self.assertEqual(result.pruned, tuple(seeded))
        self.assertEqual(result.remaining, 1)
        self.assertEqual(self.rotated(), [result.archive])

    def test_unrelated_files_and_directories_are_never_touched(self) -> None:
        self.write_live(10)
        self.seed_archives(3)
        strangers = [
            self.tmp / "audit.jsonl.bak",
            self.tmp / "audit.jsonl-notes.txt",
            self.tmp / "other.jsonl.20260101T000000Z",
            self.tmp / "notes.txt",
        ]
        for path in strangers:
            path.write_text("keep me", encoding="utf-8")
        directory = self.tmp / "audit.jsonl.d"
        directory.mkdir()
        rotation.rotate(self.live, max_bytes=0, keep=1, moment=MOMENT)
        for path in strangers:
            self.assertEqual(path.read_text(encoding="utf-8"), "keep me", path.name)
        self.assertTrue(directory.is_dir())


class AtomicityTests(RotationTestCase):
    def test_two_rotations_in_the_same_second_do_not_overwrite(self) -> None:
        first = self.write_live(3)
        one = rotation.rotate(self.live, max_bytes=0, moment=MOMENT).archive
        second = self.write_live(4)
        two = rotation.rotate(self.live, max_bytes=0, moment=MOMENT).archive
        self.assertEqual(one.name, "audit.jsonl.20260201T030405Z")
        self.assertEqual(two.name, "audit.jsonl.20260201T030405Z-1")
        self.assertEqual(one.read_text(encoding="utf-8"), first)
        self.assertEqual(two.read_text(encoding="utf-8"), second)

    def test_a_failure_after_the_rename_prunes_nothing(self) -> None:
        original = self.write_live(10)
        seeded = self.seed_archives(3)
        with mock.patch.object(rotation, "create_live", side_effect=OSError("read-only file system")):
            code, out, err = self.run_cli(["--path", str(self.live), "--max-bytes", "0", "--keep", "1"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("rotation failed: read-only file system", err)
        # The lines were already archived, and the retention step never ran.
        created = sorted(set(self.rotated()) - set(seeded))
        self.assertEqual(len(created), 1, "exactly one archive was written")
        self.assertEqual(created[0].read_text(encoding="utf-8"), original)
        self.assertEqual(self.rotated()[:3], seeded, "no seeded archive was pruned")


class DryRunTests(RotationTestCase):
    def test_a_dry_run_reports_and_changes_nothing(self) -> None:
        original = self.write_live(10)
        seeded = self.seed_archives(4)
        before = {path.name: path.read_text(encoding="utf-8") for path in self.tmp.iterdir()}
        code, out, err = self.run_cli(
            ["--path", str(self.live), "--max-bytes", "0", "--keep", "2", "--dry-run"]
        )
        self.assertEqual((code, err), (0, ""))
        self.assertIn("would rotate:", out)
        self.assertIn("would prune:", out)
        self.assertIn("would keep: 2", out)
        self.assertEqual(self.live.read_text(encoding="utf-8"), original)
        self.assertEqual(
            {path.name: path.read_text(encoding="utf-8") for path in self.tmp.iterdir()}, before
        )
        self.assertEqual(seeded, self.rotated())

    def test_a_dry_run_predicts_exactly_what_the_real_run_does(self) -> None:
        self.write_live(10)
        self.seed_archives(5)
        predicted = rotation.rotate(self.live, max_bytes=0, keep=2, dry_run=True, moment=MOMENT)
        actual = rotation.rotate(self.live, max_bytes=0, keep=2, moment=MOMENT)
        self.assertEqual(actual.archive, predicted.archive)
        self.assertEqual(actual.pruned, predicted.pruned)
        self.assertEqual(actual.remaining, predicted.remaining)
        for old in actual.pruned:
            self.assertFalse(old.exists())


class ErrorTests(RotationTestCase):
    def test_a_log_owned_by_another_user_is_refused(self) -> None:
        original = self.write_live(10)
        with mock.patch.object(rotation.os, "geteuid", return_value=os.geteuid() + 1):
            code, out, err = self.run_cli(["--path", str(self.live), "--max-bytes", "0"])
        self.assertEqual((code, out), (1, ""))
        self.assertIn("rotation failed:", err)
        self.assertIn(f"owned by uid {os.geteuid()}", err)
        self.assertIn("not the current user", err)
        self.assertIn("not with sudo", err)
        self.assertNotIn("Traceback", err)
        # Nothing moved and the bridge's own file is still the one it can append to.
        self.assertEqual(self.live.read_text(encoding="utf-8"), original)
        self.assertEqual(self.rotated(), [])

    def test_an_unreadable_directory_is_an_error_not_an_empty_archive_list(self) -> None:
        original = self.write_live(10)
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError(13, "Permission denied")):
            code, out, err = self.run_cli(["--path", str(self.live), "--max-bytes", "0"])
        self.assertEqual((code, out), (1, ""))
        self.assertIn("rotation failed:", err)
        self.assertIn("Permission denied", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(self.live.read_text(encoding="utf-8"), original)

    def test_a_missing_log_is_one_line_and_a_non_zero_exit(self) -> None:
        code, out, err = self.run_cli(["--path", str(self.tmp / "absent.jsonl")])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(err.count("\n"), 1)
        self.assertIn("rotation failed:", err)
        self.assertIn("does not exist", err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_a_directory_a_symlink_and_negative_limits_are_refused(self) -> None:
        self.write_live(4)
        target = self.tmp / "real.jsonl"
        target.write_text(lines(2), encoding="utf-8")
        link = self.tmp / "link.jsonl"
        link.symlink_to(target)
        cases = [
            (["--path", str(self.tmp)], "is a directory, not the audit log"),
            (["--path", str(link)], "is a symbolic link"),
            (["--path", str(self.live), "--keep", "-1"], "--keep must be zero or greater"),
            (["--path", str(self.live), "--max-bytes", "-1"], "--max-bytes must be zero or greater"),
        ]
        for argv, expected in cases:
            code, out, err = self.run_cli(argv)
            self.assertEqual((code, out), (1, ""), argv)
            self.assertIn("rotation failed:", err, argv)
            self.assertIn(expected, err, argv)
            self.assertNotIn("Traceback", err, argv)
        # The refused runs left every file as it was.
        self.assertEqual(target.read_text(encoding="utf-8"), lines(2))
        self.assertEqual(link.read_text(encoding="utf-8"), lines(2))
        self.assertEqual(len(self.live.read_text(encoding="utf-8").splitlines()), 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
