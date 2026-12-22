#!/usr/bin/env python3
"""Backup: one snapshot carries the database, reports, evidence manifests, attachments and audit."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from backup import (  # noqa: E402
    BRIDGE_STATE_DIR,
    FAMILIES,
    STATE_DIR,
    backup_snapshot,
    default_attachments_dir,
    default_audit_path,
    default_evidence_dir,
    default_reports_dir,
)
from store import TicketStore  # noqa: E402

CONFIG = {"models": {}, "defaults": {"profile": ""}}

DEFAULT_ENV = ("T3_REPORTS_DIR", "T3_ATTACHMENTS_DIR", "T3_AUDIT_PATH", "T3_EVIDENCE_DIR")


class BackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="backup-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.reports = self.tmp / "reports"
        self.reports.mkdir()
        previous_reports = os.environ.get("T3_REPORTS_DIR")
        os.environ["T3_REPORTS_DIR"] = str(self.reports)
        self.addCleanup(self._restore_reports_env, previous_reports)
        self.config = self.tmp / "config.json"
        self.config.write_text(json.dumps(CONFIG))
        self.store = TicketStore(self.tmp / "t.sqlite", self.config)
        self.addCleanup(self.store.close)
        self.store.add("one", "/tmp/p", status="backlog")
        self.store.add("two", "/tmp/p", status="ready")

    @staticmethod
    def _restore_reports_env(previous: str | None) -> None:
        if previous is None:
            os.environ.pop("T3_REPORTS_DIR", None)
        else:
            os.environ["T3_REPORTS_DIR"] = previous

    def test_backup_is_a_readable_copy(self) -> None:
        target = self.store.backup(self.tmp / "out")
        self.assertTrue(target.exists())
        con = sqlite3.connect(target)
        try:
            self.assertEqual(con.execute("select count(*) from tickets").fetchone()[0], 2)
        finally:
            con.close()

    def test_backup_does_not_touch_source(self) -> None:
        before = len(self.store.list())
        self.store.backup(self.tmp / "out")
        self.assertEqual(len(self.store.list()), before)


class SnapshotTests(unittest.TestCase):
    """The seam an operator restores from: one stamp, five independent files/dirs."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="snapshot-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.reports = self.tmp / "reports"
        self.attachments = self.tmp / "attachments"
        self.evidence = self.tmp / "evidence"
        self.reports.mkdir()
        self.attachments.mkdir()
        self.evidence.mkdir()
        self.audit = self.tmp / "audit.jsonl"
        self.out = self.tmp / "backups"
        self.config = self.tmp / "config.json"
        self.config.write_text(json.dumps(CONFIG))

        self.report_bytes = b"# T-0001\n\nstatus: done\n"
        (self.reports / "T-0001.md").write_bytes(self.report_bytes)
        (self.reports / "T-0001.html").write_text("<p>report</p>", encoding="utf-8")
        self.attachment_bytes = b"\x00attachment\xff-with-binary\n"
        self.attachment = self.attachments / "abc123-note.bin"
        self.attachment.write_bytes(self.attachment_bytes)
        self.evidence_bytes = (json.dumps({"ticket": "T-0001", "proof": "PASS"}) + "\n").encode()
        (self.evidence / "T-0001.json").write_bytes(self.evidence_bytes)
        self.audit_bytes = (json.dumps({"action": "approve", "approval": 1}) + "\n").encode()
        self.audit.write_bytes(self.audit_bytes)

        previous = {name: os.environ.get(name) for name in DEFAULT_ENV}
        os.environ.update(
            T3_REPORTS_DIR=str(self.reports),
            T3_ATTACHMENTS_DIR=str(self.attachments),
            T3_AUDIT_PATH=str(self.audit),
            T3_EVIDENCE_DIR=str(self.evidence),
        )
        self.addCleanup(self._restore_env, previous)

        self.store = TicketStore(self.tmp / "t.sqlite", self.config)
        self.addCleanup(self.store.close)
        self.ticket = self.store.add(
            "one", "/tmp/p", status="backlog", attachments=[str(self.attachment)]
        )
        self.store.add("two", "/tmp/p", status="ready")

    @staticmethod
    def _restore_env(previous: dict) -> None:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def snapshot(self, **kwargs):
        return backup_snapshot(
            self.store,
            self.out,
            reports_dir=self.reports,
            attachments_dir=self.attachments,
            evidence_dir=self.evidence,
            audit_path=self.audit,
            **kwargs,
        )

    def test_snapshot_contains_database_reports_attachments_evidence_and_audit(self) -> None:
        snap = self.snapshot()

        self.assertRegex(snap["stamp"], r"^\d{8}-\d{6}$")
        self.assertEqual(snap["db"].name, f"tickets-{snap['stamp']}.sqlite")
        self.assertEqual(snap["reports"].name, f"reports-{snap['stamp']}")
        self.assertEqual(snap["attachments"].name, f"attachments-{snap['stamp']}")
        self.assertEqual(snap["evidence"].name, f"evidence-{snap['stamp']}")
        self.assertEqual(snap["audit"].name, f"audit-{snap['stamp']}.jsonl")

        con = sqlite3.connect(snap["db"])
        try:
            self.assertEqual(con.execute("select count(*) from tickets").fetchone()[0], 2)
        finally:
            con.close()
        self.assertEqual((snap["reports"] / "T-0001.md").read_bytes(), self.report_bytes)
        self.assertEqual(
            (snap["reports"] / "T-0001.html").read_text(encoding="utf-8"), "<p>report</p>"
        )
        self.assertEqual(
            (snap["attachments"] / self.attachment.name).read_bytes(), self.attachment_bytes
        )
        self.assertEqual((snap["evidence"] / "T-0001.json").read_bytes(), self.evidence_bytes)
        self.assertEqual(snap["audit"].read_bytes(), self.audit_bytes)

    def test_missing_families_are_skipped(self) -> None:
        snap = backup_snapshot(
            self.store,
            self.out,
            reports_dir=self.tmp / "no-reports",
            attachments_dir=self.tmp / "no-attachments",
            evidence_dir=self.tmp / "no-evidence",
            audit_path=self.tmp / "no-audit.jsonl",
        )
        self.assertTrue(snap["db"].is_file())
        self.assertNotIn("reports", snap)
        self.assertNotIn("attachments", snap)
        self.assertNotIn("evidence", snap)
        self.assertNotIn("audit", snap)

    def test_offsite_copy_exists_and_is_independent(self) -> None:
        offsite = self.tmp / "offsite"
        snap = self.snapshot(offsite=offsite)

        self.assertEqual(snap["offsite"], offsite)
        remote_db = offsite / snap["db"].name
        remote_reports = offsite / snap["reports"].name
        remote_attachments = offsite / snap["attachments"].name
        remote_evidence = offsite / snap["evidence"].name
        remote_audit = offsite / snap["audit"].name
        for remote in (remote_db, remote_reports, remote_attachments, remote_evidence, remote_audit):
            self.assertTrue(remote.exists(), remote)

        # Changing one side must not change the other: copies, not links or moves.
        self.assertEqual((remote_attachments / self.attachment.name).read_bytes(),
                         self.attachment_bytes)
        (snap["attachments"] / self.attachment.name).write_bytes(b"changed in primary\n")
        self.assertEqual((remote_attachments / self.attachment.name).read_bytes(),
                         self.attachment_bytes)
        self.assertTrue((snap["db"]).exists())

    def test_restore_round_trip_into_fresh_state(self) -> None:
        snap = self.snapshot()
        restore = self.tmp / "restored"
        restore.mkdir()
        shutil.copy2(snap["db"], restore / "tickets.sqlite")
        shutil.copytree(snap["reports"], restore / "reports")
        shutil.copytree(snap["attachments"], restore / "attachments")
        shutil.copytree(snap["evidence"], restore / "evidence")
        shutil.copy2(snap["audit"], restore / "audit.jsonl")

        con = sqlite3.connect(restore / "tickets.sqlite")
        try:
            row = con.execute(
                "select attachments from tickets where id=?", (self.ticket["id"],)
            ).fetchone()
        finally:
            con.close()
        paths = json.loads(row[0])
        self.assertEqual(len(paths), 1)
        restored_attachment = restore / "attachments" / Path(paths[0]).name
        self.assertTrue(restored_attachment.is_file())
        self.assertEqual(restored_attachment.read_bytes(), self.attachment_bytes)
        self.assertTrue((restore / "reports" / "T-0001.md").is_file())
        self.assertEqual((restore / "evidence" / "T-0001.json").read_bytes(), self.evidence_bytes)
        self.assertEqual((restore / "audit.jsonl").read_bytes(), self.audit_bytes)

    def test_retention_prunes_only_old_snapshots_of_the_same_families(self) -> None:
        old = ["20200101-000000", "20200102-000000"]
        for stamp in old:
            (self.out).mkdir(parents=True, exist_ok=True)
            (self.out / f"tickets-{stamp}.sqlite").write_bytes(b"old")
            (self.out / f"reports-{stamp}").mkdir()
            (self.out / f"reports-{stamp}" / "T-0000.md").write_text("old")
            (self.out / f"attachments-{stamp}").mkdir()
            (self.out / f"attachments-{stamp}" / "old.bin").write_bytes(b"old")
            (self.out / f"evidence-{stamp}").mkdir()
            (self.out / f"evidence-{stamp}" / "T-0000.json").write_text("old")
            (self.out / f"audit-{stamp}.jsonl").write_bytes(b"old\n")
        unrelated = self.out / "notes-20200101-000000.txt"
        unrelated.write_text("keep me")
        keep_me = self.out / "keep-me.json"
        keep_me.write_text("{}")
        # A clock-skewed older snapshot must not be able to evict the one just written.
        future = "99991231-235959"
        (self.out / f"tickets-{future}.sqlite").write_bytes(b"future")

        snap = self.snapshot(keep=1)

        for saved in (snap["db"], snap["reports"], snap["attachments"], snap["evidence"], snap["audit"]):
            self.assertTrue(saved.exists(), saved)
        self.assertTrue((self.out / f"tickets-{future}.sqlite").exists())
        for stamp in old:
            self.assertFalse((self.out / f"tickets-{stamp}.sqlite").exists())
            self.assertFalse((self.out / f"reports-{stamp}").exists())
            self.assertFalse((self.out / f"attachments-{stamp}").exists())
            self.assertFalse((self.out / f"evidence-{stamp}").exists())
            self.assertFalse((self.out / f"audit-{stamp}.jsonl").exists())
        self.assertTrue(unrelated.is_file())
        self.assertTrue(keep_me.is_file())

    def test_the_family_table_drives_every_snapshot_name(self) -> None:
        snap = self.snapshot()

        self.assertEqual(
            {key: snap[key].name for key, _, _ in FAMILIES},
            {key: pattern.replace("*", snap["stamp"]) for key, pattern, _ in FAMILIES},
        )

    def test_offsite_retention_shares_the_keep_policy_and_protects_the_snapshot(self) -> None:
        offsite = self.tmp / "offsite"
        offsite.mkdir()
        old = "20200101-000000"
        for name in (f"tickets-{old}.sqlite", f"audit-{old}.jsonl"):
            (offsite / name).write_bytes(b"old")
        for name in (f"reports-{old}", f"attachments-{old}", f"evidence-{old}"):
            (offsite / name).mkdir()
            (offsite / name / "old.txt").write_text("old")
        unrelated = offsite / "notes-20200101-000000.txt"
        unrelated.write_text("keep me")
        keep_me = offsite / "keep-me.json"
        keep_me.write_text("{}")

        snap = self.snapshot(keep=1, offsite=offsite)

        # The same `keep` policy prunes the offsite copy, family by family.
        for key, pattern, _ in FAMILIES:
            old_path = offsite / pattern.replace("*", old)
            with self.subTest(family=key):
                self.assertFalse(old_path.exists(), old_path)
                self.assertTrue((offsite / snap[key].name).exists(), key)
        # The primary snapshot stays complete and strangers are never touched.
        for key, _, _ in FAMILIES:
            self.assertTrue(snap[key].exists(), key)
        self.assertTrue(unrelated.is_file())
        self.assertTrue(keep_me.is_file())
        self.assertEqual(
            sorted(path.name for path in snap["pruned"]),
            sorted(pattern.replace("*", old) for _, pattern, _ in FAMILIES),
        )

    def test_offsite_must_differ_from_the_snapshot_directory(self) -> None:
        with self.assertRaises(ValueError):
            self.snapshot(offsite=self.out)
        self.assertFalse(self.out.exists())

    def test_keep_zero_disables_retention(self) -> None:
        old = self.out / "tickets-20200101-000000.sqlite"
        self.out.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b"old")
        self.snapshot(keep=0)
        self.assertTrue(old.exists())


class DefaultSourceTests(unittest.TestCase):
    """A blank env var is unset, not `Path("")` -> `Path(".")` (the working directory)."""

    def setUp(self) -> None:
        self.previous = {name: os.environ.get(name) for name in DEFAULT_ENV}
        self.addCleanup(self._restore_env)

    def _restore_env(self) -> None:
        for name, value in self.previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def test_blank_env_values_fall_back_to_the_state_defaults(self) -> None:
        expected = {
            "T3_REPORTS_DIR": (default_reports_dir, STATE_DIR / "reports"),
            "T3_ATTACHMENTS_DIR": (default_attachments_dir, STATE_DIR / "attachments"),
            "T3_AUDIT_PATH": (default_audit_path, BRIDGE_STATE_DIR / "audit.jsonl"),
            "T3_EVIDENCE_DIR": (default_evidence_dir, STATE_DIR / "evidence"),
        }
        for blank in ("", "   ", "\t\n"):
            for name, (resolve, fallback) in expected.items():
                with self.subTest(env=name, value=repr(blank)):
                    os.environ[name] = blank
                    path = resolve()
                    self.assertEqual(path, fallback)
                    self.assertNotEqual(path, Path("."))
                    self.assertTrue(path.is_absolute(), path)

    def test_non_blank_env_value_is_honoured(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="backup-env-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        os.environ["T3_REPORTS_DIR"] = f"  {tmp / 'reports'}  "
        self.assertEqual(default_reports_dir(), tmp / "reports")

    def test_cli_with_blank_env_does_not_snapshot_the_working_directory(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="backup-blank-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        home = tmp / "home"
        home.mkdir()
        cwd = tmp / "cwd"
        cwd.mkdir()
        (cwd / "work-in-progress.txt").write_text("not evidence\n")
        config = tmp / "config.json"
        config.write_text(json.dumps(CONFIG))
        db = tmp / "t.sqlite"
        TicketStore(db, config).close()
        out = tmp / "backups"

        env = dict(os.environ, HOME=str(home))
        env.update({name: "" for name in DEFAULT_ENV})
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tickets/cli.py"), "--db", str(db),
             "--config", str(config), "backup", "--out", str(out)],
            capture_output=True, text=True, timeout=30, env=env, cwd=cwd,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(list(out.glob("tickets-*.sqlite")))
        # The blank sources resolve to the (empty) state layout, so they are skipped;
        # the working directory must never arrive as reports-<stamp>/ or attachments-<stamp>/.
        for family in ("reports-*", "attachments-*", "evidence-*", "audit-*.jsonl"):
            self.assertEqual(list(out.glob(family)), [], family)
        self.assertTrue((cwd / "work-in-progress.txt").is_file())


class BackupCliTests(unittest.TestCase):
    def test_cli_uses_state_environment_and_offsite(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="backup-cli-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        reports = tmp / "reports"
        attachments = tmp / "attachments"
        evidence = tmp / "evidence"
        reports.mkdir()
        attachments.mkdir()
        evidence.mkdir()
        (reports / "T-0001.md").write_text("# report\n")
        (attachments / "one.txt").write_bytes(b"attachment\n")
        (evidence / "T-0001.json").write_text('{"ticket":"T-0001"}\n')
        audit = tmp / "audit.jsonl"
        audit.write_text('{"action":"command"}\n')
        config = tmp / "config.json"
        config.write_text(json.dumps(CONFIG))
        db = tmp / "t.sqlite"
        store = TicketStore(db, config)
        store.add("one", "/tmp/p", attachments=[str(attachments / "one.txt")])
        store.close()

        env = dict(
            os.environ,
            T3_REPORTS_DIR=str(reports),
            T3_ATTACHMENTS_DIR=str(attachments),
            T3_EVIDENCE_DIR=str(evidence),
            T3_AUDIT_PATH=str(audit),
        )
        out = tmp / "backups"
        offsite = tmp / "offsite"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tickets/cli.py"), "--db", str(db),
             "--config", str(config), "backup", "--out", str(out),
             "--offsite", str(offsite), "--keep", "3"],
            capture_output=True, text=True, timeout=30, env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("backup:", proc.stdout)
        self.assertIn("offsite:", proc.stdout)
        for family in ("tickets-*.sqlite", "reports-*", "attachments-*", "evidence-*", "audit-*.jsonl"):
            self.assertTrue(list(out.glob(family)), family)
            self.assertTrue(list(offsite.glob(family)), family)

    def test_cli_offsite_failure_is_a_clean_error(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="backup-cli-fail-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        config = tmp / "config.json"
        config.write_text(json.dumps(CONFIG))
        db = tmp / "t.sqlite"
        TicketStore(db, config).close()
        blocker = tmp / "not-a-directory"
        blocker.write_text("occupied")
        env = dict(
            os.environ,
            T3_REPORTS_DIR=str(tmp / "no-reports"),
            T3_ATTACHMENTS_DIR=str(tmp / "no-attachments"),
            T3_EVIDENCE_DIR=str(tmp / "no-evidence"),
            T3_AUDIT_PATH=str(tmp / "no-audit.jsonl"),
        )
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tickets/cli.py"), "--db", str(db),
             "--config", str(config), "backup", "--out", str(tmp / "out"),
             "--offsite", str(blocker)],
            capture_output=True, text=True, timeout=30, env=env,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("backup failed:", proc.stderr)
        self.assertIn("not-a-directory", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_cli_reports_an_offsite_inside_the_snapshot_directory_cleanly(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="backup-cli-same-dir-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        config = tmp / "config.json"
        config.write_text(json.dumps(CONFIG))
        db = tmp / "t.sqlite"
        TicketStore(db, config).close()
        out = tmp / "out"
        env = dict(
            os.environ,
            T3_REPORTS_DIR=str(tmp / "no-reports"),
            T3_ATTACHMENTS_DIR=str(tmp / "no-attachments"),
            T3_EVIDENCE_DIR=str(tmp / "no-evidence"),
            T3_AUDIT_PATH=str(tmp / "no-audit.jsonl"),
        )
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tickets/cli.py"), "--db", str(db),
             "--config", str(config), "backup", "--out", str(out),
             "--offsite", str(out)],
            capture_output=True, text=True, timeout=30, env=env,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("backup failed: offsite must be a different directory", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertFalse(out.exists())

    def test_cli_rejects_blank_source_flags_and_writes_no_snapshot(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="backup-cli-blank-flag-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        config = tmp / "config.json"
        config.write_text(json.dumps(CONFIG))
        db = tmp / "t.sqlite"
        TicketStore(db, config).close()
        env = dict(
            os.environ,
            T3_REPORTS_DIR=str(tmp / "no-reports"),
            T3_ATTACHMENTS_DIR=str(tmp / "no-attachments"),
            T3_EVIDENCE_DIR=str(tmp / "no-evidence"),
            T3_AUDIT_PATH=str(tmp / "no-audit.jsonl"),
        )
        # A blank value used to become Path(".") and snapshot the working directory.
        for flag in ("--reports", "--attachments", "--evidence", "--audit", "--out"):
            with self.subTest(flag=flag):
                out = tmp / f"out-{flag.strip('-')}"
                proc = subprocess.run(
                    [sys.executable, str(ROOT / "tickets/cli.py"), "--db", str(db),
                     "--config", str(config), "backup", "--out", str(out), flag, ""],
                    capture_output=True, text=True, timeout=30, env=env,
                )
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn(flag, proc.stderr)
                self.assertIn("must not be blank", proc.stderr)
                self.assertFalse(out.exists(), "a rejected flag must not write a snapshot")


if __name__ == "__main__":
    unittest.main(verbosity=2)
