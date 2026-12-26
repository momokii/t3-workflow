#!/usr/bin/env python3
"""Documentation guards: public setup instructions and links must stay honest."""

from __future__ import annotations

import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ["README.md", "SECURITY.md", "AGENTS.md", "RESEARCH.md", "CHANGELOG.md"] + [
    f"docs/{path.name}" for path in sorted((ROOT / "docs").glob("*.md"))
]


def flatten(text: str) -> str:
    """Collapse every run of whitespace so prose assertions survive rewrapping."""
    return " ".join(text.split())


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)


def git_available() -> bool:
    """Whether a git binary can read this checkout (not true for an exported tree)."""
    try:
        return git("rev-parse", "--git-dir").returncode == 0
    except OSError:  # no git binary on PATH
        return False


def git_tracks(path: str) -> bool:
    """Whether `path` is in the index, so a clone or a CI checkout gets it too."""
    return git("ls-files", "--error-unmatch", "--", path).returncode == 0


class DocsTests(unittest.TestCase):
    def test_relative_links_resolve(self) -> None:
        broken = []
        for name in DOCS:
            path = ROOT / name
            for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", path.read_text()):
                if target.startswith(("http", "mailto:")):
                    continue
                if not (path.parent / target).exists() and not (ROOT / target).exists():
                    broken.append(f"{name} -> {target}")
        self.assertEqual(broken, [])

    def test_no_doc_repeats_a_level_two_heading(self) -> None:
        """One route or topic, one section: a duplicate `## ` heading is a stale copy left behind."""
        for name in DOCS:
            if name == "CHANGELOG.md":
                # Release notes repeat `## [Unreleased]` per released version block by design
                # of the file's history; a topic heading inside a chapter doc has no such excuse.
                continue
            headings = re.findall(
                r"(?m)^## (.+?)\s*$", (ROOT / name).read_text(encoding="utf-8")
            )
            duplicated = sorted({heading for heading in headings if headings.count(heading) > 1})
            self.assertEqual(duplicated, [], f"{name} repeats a `## ` heading")

    def test_public_install_path_names_the_required_t3_layer(self) -> None:
        install = (ROOT / "docs" / "installation.md").read_text()
        for needle in ("**T3 Code is required.**", "t3.codes/install.sh", "t3 project add",
                       "BOARD_HOST", "systemctl --user"):
            self.assertIn(needle, install)
        agent = (ROOT / "docs" / "agent-setup.md").read_text()
        for needle in ("T3 Code is required", "Phase 0", "Phase 7", "Completion report template",
                       "Never print secrets"):
            self.assertIn(needle, agent)

    def test_notifications_and_the_docker_caveat_are_documented(self) -> None:
        notes = (ROOT / "docs" / "notifications.md").read_text(encoding="utf-8")
        for needle in ("Telegram bridge", "OnFailure", "ticket approvals", "Docker",
                       "does **not** run systemd `OnFailure`", "audit.jsonl"):
            self.assertIn(needle, notes)
        docker = (ROOT / "docs" / "docker.md").read_text(encoding="utf-8")
        for needle in ("## Notifications", "does **not** run systemd `OnFailure`",
                       "${HOME}/.config/t3-bridge", "${HOME}/.local/state/t3-bridge"):
            self.assertIn(needle, docker)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("[docs/notifications.md](docs/notifications.md)", readme)
        self.assertIn("t3-wa-notify/config.json", notes)
        self.assertIn('"telegram":{"botToken"', notes)
        self.assertIn("chmod 600", notes)
        self.assertIn("Backup, alerts and rollback", docker)
        self.assertIn("docker tag t3-workflow:local t3-workflow:prev", docker)
        install = (ROOT / "docs" / "installation.md").read_text(encoding="utf-8")
        self.assertIn("The **board unit** reads", install)
        self.assertIn("bridge.allowWrites` to `false`", install)

    def test_second_brain_setup_is_documented(self) -> None:
        brain = (ROOT / "docs" / "second-brain.md").read_text()
        for needle in ("## Setup", "t3-brain", "00 Inbox", "BRAIN_VAULT", "brain list --json",
                       "make sync"):
            self.assertIn(needle, brain)

    def test_license_is_mit_with_the_repository_identity(self) -> None:
        license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        for needle in (
            "MIT License",
            "Copyright (c) 2026 Kelana Chandra Helyandika",
            "Permission is hereby granted, free of charge, to any person obtaining a copy",
            "The above copyright notice and this permission notice shall be included in all",
            "THE SOFTWARE IS PROVIDED \"AS IS\", WITHOUT WARRANTY OF ANY KIND",
        ):
            self.assertIn(needle, license_text)

    def test_security_policy_names_the_private_advisory_channel(self) -> None:
        policy = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
        self.assertIn("https://github.com/momokii/t3-workflow/security/advisories/new", policy)
        for needle in ("## Supported versions", "## Reporting a vulnerability", "## Scope",
                       "## Out of scope", "## Response"):
            self.assertIn(needle, policy)
        # Private reporting only: no personal or security email address is published.
        self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", policy))

    def test_readme_links_the_license_and_the_security_policy(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("## License", readme)
        self.assertIn("[MIT](LICENSE)", readme)
        self.assertIn("[SECURITY.md](SECURITY.md)", readme)

    def test_ci_is_read_only_and_bounded(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "check.yml").read_text(encoding="utf-8")
        self.assertIn("permissions:\n  contents: read", workflow)
        self.assertIn("timeout-minutes: 15", workflow)
        self.assertIn("run: make check", workflow)
        # No write scope, no privileged trigger and no Node/browser stack in CI.
        lowered = workflow.lower()
        for forbidden in ("contents: write", "pull_request_target", "node", "npm", "playwright"):
            self.assertNotIn(forbidden, lowered)
        # Every action is pinned to a full commit SHA, so a moved or retagged release cannot
        # change what CI runs; the release the SHA belongs to is named beside it.
        refs = re.findall(r"uses:\s*(\S+)", workflow)
        self.assertTrue(refs, "the workflow must use at least one action")
        for ref in refs:
            name, _, pin = ref.partition("@")
            self.assertRegex(pin, r"^[0-9a-f]{40}$", f"{name or ref} must be pinned to a commit SHA")
            self.assertRegex(
                workflow, rf"(?m){re.escape(ref)}[ \t]+#[ \t]*v\d+\.\d+\.\d+[ \t]*$",
                f"{name} must name its release in a trailing comment",
            )

    def test_the_audit_rotation_runbook_matches_the_script(self) -> None:
        operations = flatten((ROOT / "docs" / "operations.md").read_text(encoding="utf-8"))
        for needle in ("## Rotate the audit log", "scripts/rotate_audit.py", "--dry-run",
                       "--max-bytes", "--keep", "no timer",
                       "~/.local/state/t3-bridge/audit.jsonl",
                       "Mode 600 is intentional", "as the user that runs the bridge",
                       "never through `sudo`"):
            self.assertIn(needle, operations)
        script = (ROOT / "scripts" / "rotate_audit.py").read_text(encoding="utf-8")
        for flag in ("--path", "--max-bytes", "--keep", "--dry-run"):
            self.assertIn(f'"{flag}"', script, f"the script must implement {flag}")
        self.assertIn("10 * 1024 * 1024", script)
        self.assertIn("DEFAULT_KEEP = 7", script)
        # A log owned by another user must be refused, not silently re-owned: the runbook
        # tells the operator the same thing the error message says.
        self.assertIn("not with sudo", script)
        self.assertIn("not the current user", script)
        # Documented, scheduled by nobody: no timer and no unit runs the rotation.
        for name in ("Makefile", ".github/workflows/check.yml"):
            self.assertNotIn("rotate_audit", (ROOT / name).read_text(encoding="utf-8"), name)
        deploy = " ".join(
            path.read_text(encoding="utf-8")
            for path in sorted((ROOT / "deploy").rglob("*"))
            if path.is_file()
        ) if (ROOT / "deploy").is_dir() else ""
        self.assertNotIn("rotate_audit", deploy)

    def test_the_test_command_resource_limits_are_documented_as_optional(self) -> None:
        security = flatten((ROOT / "docs" / "security.md").read_text(encoding="utf-8"))
        for needle in ("systemd-run --user --scope", "MemoryMax", "CPUQuota", "exit 137",
                       "documented, not implemented", "The watcher applies no resource limit",
                       "TEST_TIMEOUT"):
            self.assertIn(needle, security)
        # The doc must not claim the limit is applied by this repository.
        self.assertNotIn("the watcher runs test commands in a scope", security.lower())

    def test_production_readiness_notes_are_repository_docs(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        names = (
            "docs/production-readiness-research.md",
            "docs/production-readiness-implementation-plan.md",
            "docs/public-release.md",
        )
        for name in names:
            self.assertTrue((ROOT / name).is_file(), f"{name} must exist")
            self.assertIn(f"({name})", readme, f"{name} must be in the README docs table")
        if not git_available():
            self.skipTest("git is unavailable, so `git ls-files` cannot prove the notes are committed")
        for name in names:
            self.assertTrue(git_tracks(name), f"{name} must be committed, not just present on disk")

    def test_the_browser_smoke_artifacts_exist_and_stay_optional(self) -> None:
        guide = (ROOT / "docs" / "browser-smoke.md").read_text(encoding="utf-8")
        script = ROOT / "tests" / "browser" / "smoke.js"
        self.assertTrue(script.is_file(), "tests/browser/smoke.js must be committed")
        for needle in ("T3_BASE_URL", "T3_REPORT_TICKET", "T3_CHROME", "tests/browser/smoke.js",
                       "NODE_PATH", "Playwright", "not in CI"):
            self.assertIn(needle, guide, needle)
        script_text = script.read_text()
        self.assertIn("chromium.launch", script_text)
        # The optional Chrome override is read from the environment and passed straight to
        # launch; unset, Playwright's own browser build stays the default.
        self.assertIn("process.env.T3_CHROME", script_text)
        self.assertIn("executablePath", script_text)
        self.assertIn("executablePath", guide, "the guide must name the launch option it sets")
        self.assertIn("(docs/browser-smoke.md)", (ROOT / "README.md").read_text(encoding="utf-8"))
        # Optional tooling: neither the local check nor CI may depend on Node or a browser.
        for name in ("Makefile", ".github/workflows/check.yml"):
            text = (ROOT / name).read_text(encoding="utf-8").lower()
            self.assertNotIn("tests/browser", text, f"{name} must not run the browser smoke test")
        if not git_available():
            self.skipTest(
                "git is unavailable, so `git ls-files` cannot prove the smoke artifacts are committed",
            )
        self.assertTrue(git_tracks("docs/browser-smoke.md"))
        self.assertTrue(git_tracks("tests/browser/smoke.js"))

    def test_the_research_note_records_that_the_license_is_present(self) -> None:
        research = (ROOT / "docs" / "production-readiness-research.md").read_text(encoding="utf-8")
        self.assertIn("resolved: MIT", research)
        self.assertIn("`LICENSE` now holds the MIT text", research)
        self.assertIn("MIT License", (ROOT / "LICENSE").read_text(encoding="utf-8"))

    def test_the_public_release_runbook_is_owner_gated_and_not_automated(self) -> None:
        runbook = (ROOT / "docs" / "public-release.md").read_text(encoding="utf-8")
        for needle in (
            "requires an explicit owner decision",
            "**Destroys:**",
            "git clone --mirror",
            "git filter-repo --invert-paths --path HANDOFF.md --path REVIEW.md",
            "git push --force --mirror origin",
            "refs/t3/orchestration-v2/checkpoints",
            "## 7. Rollback",
        ):
            self.assertIn(needle, runbook)
        # The run is recorded as executed, with the backup, the fresh clone and the retained T3 refs.
        flat = flatten(runbook)
        for needle in (
            "## Execution record",
            "2026-12-03",
            "public.bundle",
            "commit-map",
            "**Retained by design**",
            "git ls-remote --tags origin",
            "does **not** claim",
        ):
            self.assertIn(needle, flat)
        # No personal address is published in the release procedure.
        self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", runbook))
        self.assertNotIn("public-release", (ROOT / "Makefile").read_text(encoding="utf-8"))
        self.assertNotIn(
            "public-release",
            (ROOT / ".github" / "workflows" / "check.yml").read_text(encoding="utf-8"),
        )

    def test_the_history_rewrite_is_recorded_as_executed(self) -> None:
        """The rewrite ran on 2026-12-03; every doc must say so instead of asking for a decision."""
        research = flatten((ROOT / "docs" / "production-readiness-research.md").read_text())
        self.assertIn("resolved: rewritten 2026-12-03", research)
        for needle in (
            "**Resolved.** The owner authorized and ran the rewrite on **2026-12-03**",
            "`origin` now serves `b51c76f`",
            "rewritten from `fb6bbd2`",
            "A fresh `git clone` of the public repository",
            "refs/t3/orchestration-v2/checkpoints/",
            "pre-rewrite objects reachable for a while",
            "and forks, old clones, cached pages and pasted SHAs keep",
            "not secret removal",
        ):
            self.assertIn(needle, research, needle)
        # The old "not done yet" ask is gone; the finding stays only as measurement history.
        self.assertNotIn("has not been done", research)

        plan = flatten((ROOT / "docs" / "production-readiness-implementation-plan.md").read_text())
        self.assertIn("executed by the owner (2026-12-03), kept as a record", plan)
        self.assertIn("rather than a pending action", plan)
        self.assertNotIn("The history rewrite stays documented in [public-release.md]", plan)

        remediation = flatten((ROOT / "docs" / "code-review-remediation-plan.md").read_text())
        self.assertIn("The history force-push is no longer deferred", remediation)
        self.assertIn("**Executed, kept here as a record:**", remediation)
        # The conditional/P3 items are still deferred; only the history item changed state.
        self.assertIn("**Deferred, unchanged:** browser CI execution", remediation)

    def test_the_stale_passages_match_the_code(self) -> None:
        security = (ROOT / "docs" / "security.md").read_text(encoding="utf-8")
        self.assertIn("Images and text use the in-app preview dialog", security)
        self.assertNotIn("browser viewers in a new tab", security)
        verification = (ROOT / "docs" / "verification-assumptions.md").read_text(encoding="utf-8")
        self.assertIn("### 3.1 The stored run id is compared, and a second run blocks (closed)",
                      verification)
        self.assertNotIn("read nowhere", verification)
        self.assertNotIn("documented but not implemented", verification)

    def test_api_doc_documents_the_body_handling(self) -> None:
        api = flatten((ROOT / "docs" / "api.md").read_text(encoding="utf-8"))
        for needle in (
            "1 000 000 bytes",
            "a watcher run is already active",
            "a length that is missing, negative or not an integer is `400`",
            "`Content-Length: 0` is accepted",
            "parses as `{}`",
            "| `413` |",
        ):
            self.assertIn(needle, api)

    def test_api_doc_documents_the_health_alias_and_the_metrics_content_type(self) -> None:
        api = flatten((ROOT / "docs" / "api.md").read_text(encoding="utf-8"))
        self.assertIn("POST /healthz", api)
        self.assertIn("tokenless legacy alias", api)
        self.assertIn("POST /api/catalog", api)
        self.assertIn("text/plain; version=0.0.4; charset=utf-8", api)
        operations = flatten((ROOT / "docs" / "operations.md").read_text(encoding="utf-8"))
        self.assertIn("text/plain; version=0.0.4; charset=utf-8", operations)

    def test_the_readme_does_not_claim_every_post_needs_the_token(self) -> None:
        readme = flatten((ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertIn("Every mutating `POST` needs `X-Board-Token`", readme)
        self.assertNotIn("Every `POST` needs `X-Board-Token`", readme)
        # The read-only aliases are named where the rule is stated.
        self.assertIn("POST /healthz", readme)
        self.assertIn("POST /api/catalog", readme)
        ui = flatten((ROOT / "docs" / "ui-ticket-states.md").read_text(encoding="utf-8"))
        self.assertIn("the token is required on every mutating `POST`", ui)
        self.assertNotIn("the token is required on every `POST`", ui)

    def test_the_run_anchor_row_points_to_the_implemented_check(self) -> None:
        verification = (ROOT / "docs" / "verification-assumptions.md").read_text(encoding="utf-8")
        self.assertIn("the run anchors are now compared before the verdict is parsed", verification)
        self.assertIn("block when `latestRunId` differs from `verify_run_id`", verification)
        # The measured history stays, but the "unused field" verdict does not.
        self.assertNotIn("**real gap**", verification)
        self.assertNotIn("reads none of them", verification)

    def test_e2e_flow_guide_and_operations_are_current(self) -> None:
        root = ROOT
        e2e = (root / "docs" / "e2e-flow.md").read_text(encoding="utf-8")
        for needle in ("flow-e2e.svg", "flow-states.svg", "flow-next-step.svg", "flow-trust.svg",
                       "Next step", "nextStep.directBasePush", "verify_result", "deploy",
                       "Host verification", "source `host`"):
            self.assertIn(needle, e2e)
        architecture = (root / "docs" / "architecture.md").read_text(encoding="utf-8")
        for needle in ("next_steps", "tickets/next_step.py", "Next step stage",
                       "next-step-worktrees", "temporary worktree",
                       "tickets/verify_gate.py", "Host verification gate",
                       "verify_result_source", "verify_result_baseline"):
            self.assertIn(needle, architecture)
        api = (root / "docs" / "api.md").read_text(encoding="utf-8")
        for needle in ("GET /api/tickets/<id>/next-steps", "POST /api/tickets/<id>/next-steps",
                       "next_step_available", "next_step_reason", "confirmation_phrase",
                       "verify_result_source", "verify_result_command", "verify_result_duration_ms",
                       "approval_state", "next_step_reason"):
            self.assertIn(needle, api)
        operations = (root / "docs" / "operations.md").read_text(encoding="utf-8")
        for needle in ("next-step-worktrees", "next-step-N.md", "evidence-YYYYMMDD-HHMMSS",
                       "five stamp-matched paths", "Next step runs", "host verification BLOCKED",
                       "host verification failed"):
            self.assertIn(needle, operations)
        guide = (root / "board" / "static" / "guide.html").read_text(encoding="utf-8")
        for needle in ("flow-e2e.svg", "flow-states.svg", "flow-next-step.svg", "flow-trust.svg",
                       "next-step.png", "next-step-followup.png", "nextStep.directBasePush",
                       "five families", "auto-merge", "Host verification PASS / FAIL / BLOCKED",
                       "host-sourced verification"):
            self.assertIn(needle, guide)
        self.assertNotIn("currently CLI-manual", guide)
        self.assertNotIn("verify_result</code> is still manual today", guide)
        readme = (root / "README.md").read_text(encoding="utf-8")
        for needle in ("host verification", "spec/SPEC-verify-gate.md", "source `manual`"):
            self.assertIn(needle, readme)
        self.assertNotIn("Release stops at a pushed branch, a compare link and", guide)
        usage = (root / "docs" / "usage.md").read_text(encoding="utf-8")
        for needle in ("next_steps", "next-step-N.md", "nextStep.directBasePush", "Next step unavailable"):
            self.assertIn(needle, usage)
        # Every guide figure resolves to a real static asset.
        for src in re.findall(r'src="/static/shots/([^"]+)"', guide):
            self.assertTrue((root / "board" / "static" / "shots" / src).is_file(), src)

    def test_state_gallery_matrix_image_manifest_and_captions_are_current(self) -> None:
        root = ROOT
        canonical = [
            "backlog", "ready", "ready-approval-required", "ready-approval-pending",
            "ready-approval-approved", "ready-approval-rejected", "in-progress", "in-progress-no-thread",
            "in-progress-waiting", "in-progress-capture-pending",
            "testing", "testing-repo-owned", "testing-auto-discovered", "testing-discovery",
            "review", "review-queued", "review-running", "review-accepted-host-pending",
            "review-host-pass", "review-host-fail", "review-host-blocked",
            "review-reject", "review-infra", "done", "done-legacy", "done-unavailable",
            "done-next-step-available", "done-next-step-active", "done-next-step-completed",
            "done-next-step-blocked", "blocked",
        ]
        guide = (root / "board" / "static" / "guide.html").read_text(encoding="utf-8")
        e2e = (root / "docs" / "e2e-flow.md").read_text(encoding="utf-8")
        gallery = (root / "board" / "static" / "shots" / "state-card-gallery.svg").read_text(encoding="utf-8")
        self.assertIn('id="states"', guide)
        self.assertIn('href="#states"', guide)
        guide_states = set(re.findall(r'<tr[^>]*data-state="([^"]+)"', guide))
        self.assertEqual(guide_states, set(canonical))
        gallery_states = set(re.findall(r'data-state="([^"]+)"', gallery))
        self.assertEqual(gallery_states, set(canonical))
        self.assertIn("### State and action matrix", e2e)
        for state_id in canonical:
            self.assertIn(f"`{state_id}`", e2e, state_id)
            self.assertRegex(e2e, rf"(?m)^\| `{re.escape(state_id)}` \|", state_id)
        manifest = json.loads(
            (root / "board" / "static" / "shots" / "manifest.json").read_text(encoding="utf-8")
        )
        entries = {entry["file"]: entry for entry in manifest["images"]}
        self.assertEqual(len(entries), len(manifest["images"]))
        covered = set()
        for name, entry in entries.items():
            self.assertTrue((root / "board" / "static" / "shots" / name).is_file(), name)
            self.assertIn(entry["kind"], ("diagram", "live-screenshot", "fixture"), name)
            self.assertTrue(entry.get("updated"), name)
            self.assertTrue(set(entry.get("states", [])) <= set(canonical), name)
            covered.update(entry.get("states", []))
        self.assertEqual(covered, set(canonical))
        self.assertEqual(set(entries["state-card-gallery.svg"]["states"]), set(canonical))
        self.assertEqual(set(entries["state-card-gallery.svg"]["states"]), gallery_states)
        refs = set(re.findall(r'src="/static/shots/([^"]+)"', guide))
        self.assertEqual(refs, set(entries))
        files = {
            path.name for path in (root / "board" / "static" / "shots").iterdir()
            if path.suffix in (".png", ".svg")
        }
        self.assertEqual(files, set(entries))
        for entry in manifest["images"]:
            self.assertIn(entry["file"], refs, entry["file"])
        # Stale T-0011 / old caption facts must not return to the guide or flow map.
        for stale in (
            "not yet in snapshot families", "T-0011", "base main SHA a421c3f",
            "commit be3314e", "T-0020 explaining why a clean branch",
            "Real preview from the live ticket database and git state (T-0002)",
        ):
            self.assertNotIn(stale, guide, stale)
            self.assertNotIn(stale, e2e, stale)
        self.assertNotIn("T-0011", gallery)
        self.assertIn("Host verification", guide)
        self.assertIn("host verification", guide.lower())
        smoke_doc = (root / "docs" / "browser-smoke.md").read_text(encoding="utf-8")
        self.assertIn("capture_shots.js", smoke_doc)
        self.assertTrue((root / "tests" / "browser" / "capture_shots.js").is_file())
        # Guide card/action prose must not promise Edit on Done or omit Report/Next step.
        for phrase in ("Edit on non-Done", "Force move", "Next step", "Report",
                       "FAIL bounces to dev", "Approval rejected", "no thread recorded",
                       "Next step unavailable"):
            self.assertIn(phrase, guide, phrase)
        for phrase in ("FAIL bounces to dev", "Approval rejected", "no thread recorded",
                       "Next step unavailable"):
            self.assertIn(phrase, e2e, phrase)
        self.assertIn("Edit is never offered on Done", guide)
        readme = (root / "README.md").read_text(encoding="utf-8")
        self.assertIn("Done is final (no Edit)", readme)
        self.assertIn("State and action matrix", e2e)
        self.assertIn("state-card-gallery.svg", guide)
        self.assertIn("state-card-gallery.svg", e2e)

    def test_svg_diagrams_stay_within_their_viewboxes_and_match_guide_dimensions(self) -> None:
        import xml.etree.ElementTree as ET
        root = ROOT
        guide = (root / "board" / "static" / "guide.html").read_text(encoding="utf-8")
        for name in ("state-card-gallery.svg", "flow-e2e.svg", "flow-states.svg"):
            svg_text = (root / "board" / "static" / "shots" / name).read_text(encoding="utf-8")
            svg = ET.fromstring(svg_text)
            min_x, min_y, vb_w, vb_h = (float(part) for part in svg.attrib["viewBox"].split())
            self.assertEqual((min_x, min_y), (0.0, 0.0), name)
            for rect in svg.iter("{http://www.w3.org/2000/svg}rect"):
                x = float(rect.attrib.get("x", 0)); y = float(rect.attrib.get("y", 0))
                w = float(rect.attrib.get("width", 0)); h = float(rect.attrib.get("height", 0))
                self.assertGreaterEqual(x, 0, name)
                self.assertGreaterEqual(y, 0, name)
                self.assertLessEqual(x + w, vb_w + 1, f"{name} rect overflows width at x={x} w={w}")
                self.assertLessEqual(y + h, vb_h + 1, f"{name} rect overflows height at y={y} h={h}")
            for text in svg.iter("{http://www.w3.org/2000/svg}text"):
                x = float(text.attrib.get("x", 0)); y = float(text.attrib.get("y", 0))
                self.assertGreaterEqual(x, 0, name)
                self.assertLessEqual(x, vb_w, name)
                self.assertGreaterEqual(y, 0, name)
                self.assertLessEqual(y, vb_h, name)
            attrs = re.search(
                rf'<img src="/static/shots/{re.escape(name)}"[^>]*width="(\d+)" height="(\d+)"',
                guide,
            )
            self.assertIsNotNone(attrs, name)
            self.assertEqual(int(attrs.group(1)), int(vb_w), name)
            self.assertEqual(int(attrs.group(2)), int(vb_h), name)

    def test_docs_index_lists_every_tracked_doc_and_spec(self) -> None:
        """The public documentation map must not silently drop a tracked guide or contract."""
        if not git_available():
            self.skipTest("git is unavailable, so tracked docs cannot be enumerated")
        index = ROOT / "docs" / "README.md"
        self.assertTrue(index.is_file(), "docs/README.md must exist as the full documentation map")
        linked = set()
        for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", index.read_text(encoding="utf-8")):
            if target.startswith(("http", "mailto:")):
                continue
            resolved = (index.parent / target).resolve()
            try:
                linked.add(resolved.relative_to(ROOT.resolve()).as_posix())
            except ValueError:
                continue
        tracked = [
            path for path in git("ls-files", "docs", "spec").stdout.splitlines()
            if path.endswith(".md") and path != "docs/README.md"
        ]
        self.assertTrue(tracked, "git ls-files returned no tracked docs/spec files")
        missing = [path for path in tracked if path not in linked]
        self.assertEqual(missing, [], "docs/README.md is missing tracked docs/spec entries")

    def test_config_example_is_valid_and_safe(self) -> None:
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(data["models"], {})
        self.assertFalse(data["release"]["enabled"])
        self.assertFalse(data["release"]["pullRequest"]["enabled"])
        self.assertFalse(data["release"]["autoMerge"]["enabled"])
        self.assertTrue(data["release"]["mergePoll"]["enabled"])
        self.assertEqual(data["release"]["mergePoll"]["maxAttempts"], 360)
        self.assertFalse(data["deploy"]["enabled"])
        self.assertEqual(data["deploy"]["projects"], {})
        self.assertEqual(data["deploy"]["minTrust"], "T3")
        self.assertFalse(data["nextStep"]["directBasePush"])
        self.assertEqual(data["risk"]["defaultTier"], "high")
        self.assertEqual(data["trust"]["default"], "T0")
        self.assertEqual(data["verification"]["timeoutMinutes"], 20)
        self.assertEqual(data["retry"]["maxTestAttempts"], 3)
        self.assertTrue(data["evals"]["requireDifferentJudge"])
        self.assertIn("CHANGE_ME", data["t3"]["cli"])
        self.assertIn("CHANGE_ME", data["t3"]["dbPath"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
