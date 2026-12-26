#!/usr/bin/env python3
"""API tests for the kanban board."""

from __future__ import annotations

import http.client
import importlib.util
import datetime
import io
import json
import re
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from store import TicketStore  # noqa: E402

SPEC = importlib.util.spec_from_file_location("board_server", ROOT / "board/server.py")
board = importlib.util.module_from_spec(SPEC)
sys.modules["board_server"] = board
SPEC.loader.exec_module(board)

CONFIG = {
    "models": {"fast": {"provider": "pi", "model": "opencode-go/deepseek-v4.1-flash"}},
    "defaults": {"profile": "fast"},
    "projects": {"t3-workflow": {"test_cmd": "make check", "profile": "fast"}},
}


class BoardApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        board.Handler.token = "secret"
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), board.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    def setUp(self) -> None:
        """A fresh database per test so test order cannot interfere."""
        for name in ("T3_REPORTS_DIR", "T3_BACKUPS_DIR", "T3_ATTACHMENTS_DIR"):
            self.keep_env(name)
        self.tmp = Path(tempfile.mkdtemp(prefix="board-"))
        os.environ["T3_REPORTS_DIR"] = str(self.tmp / "reports")
        os.environ["T3_BACKUPS_DIR"] = str(self.tmp / "backups")
        self.config = self.tmp / "config.json"
        self.fake_cli = self.tmp / "fake-t3"
        self.args_file = self.tmp / "t3-args.txt"
        self.fake_cli.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' \"$@\" > \"$T3_ARGS_FILE\"\n"
            "case \"$*\" in\n"
            "  *'thread show'*) printf '%s\\n' '{\"thread\":{\"title\":\"t\",\"status\":\"running\",\"model\":\"pi/m\",\"runCount\":1,\"link\":\"\"},\"messages\":[{\"role\":\"assistant\",\"runId\":\"r1\",\"text\":\"working on it\"}]}'; exit 0 ;;\n"
            "  *fail*) echo 'first line of the failure'; echo 'second line with /a/path'; exit 1 ;;\n"
            "esac\n"
        )
        self.fake_cli.chmod(0o755)
        config = json.loads(json.dumps(CONFIG))
        config["t3"] = {"cli": str(self.fake_cli)}
        self.config.write_text(json.dumps(config))
        self.db = self.tmp / "t.sqlite"
        store = TicketStore(self.db, self.config)
        store.add("ticket one", "t3-workflow", model_profile="fast", test_cmd="true", status="backlog")
        store.add("ticket two", "t3-workflow", model_profile="fast", status="ready")
        store.close()
        board.Handler.store_path = self.db
        board.Handler.config_path = self.config

        # fake T3 database: two projects, one thread
        self.t3_db = self.tmp / "t3.sqlite"
        con = sqlite3.connect(self.t3_db)
        con.executescript(
            "create table projection_projects (project_id text, title text, workspace_root text, deleted_at text);"
            "create table orchestration_v2_projection_threads"
            " (thread_id text, project_id text, title text, created_at text, payload_json text);"
            "create table orchestration_v2_projection_runs (run_id text, thread_id text, ordinal integer, status text);"
            "create table orchestration_v2_projection_messages"
            " (message_id text, thread_id text, role text, created_at text, payload_json text);"
            "create table orchestration_v2_projection_turn_items"
            " (turn_item_id text, thread_id text, ordinal integer, type text, status text,"
            " updated_at text, payload_json text);"
        )
        con.execute("insert into projection_projects values ('p1','t3-workflow','/tmp/p',null)")
        con.execute(
            "insert into orchestration_v2_projection_threads values"
            " ('th-1','p1','Thread lama','2026-11-01','{\"modelSelection\":{\"model\":\"pi/m\"}}')"
        )
        con.execute("insert into orchestration_v2_projection_runs values ('r1','th-1',1,'completed')")
        con.commit()
        con.close()
        board.Handler.t3_db_path = self.t3_db

        # fake model catalogue: one active provider, one disabled
        self.catalog_dir = self.tmp / "caches"
        self.catalog_dir.mkdir()
        (self.catalog_dir / "pi.json").write_text(json.dumps({
            "instanceId": "pi", "displayName": "Pi", "driver": "pi",
            "enabled": True, "installed": True, "status": "ready",
            "checkedAt": "2026-11-26T16:34:25.065Z",
            "models": [{"slug": "opencode-go/deepseek-v4.1-flash", "name": "DeepSeek"},
                       {"slug": "opencode-go/qwen3.8-max", "name": "Qwen"}],
        }))
        (self.catalog_dir / "claudeAgent.json").write_text(json.dumps({
            "instanceId": "claudeAgent", "displayName": "Claude", "driver": "claudeAgent",
            "enabled": False, "installed": False, "status": "disabled",
            "models": [{"slug": "claude-opus-5-5", "name": "Opus"}],
        }))
        board.Handler.catalog_dir = self.catalog_dir

        # Second Brain fixtures: a small vault, a fake brain CLI and fixed JSON documents.
        # Tests must not depend on the live ~/brain vault.
        self.brain_dir = self.tmp / "brain"
        vault = self.brain_dir / "vault"
        (vault / "00 Inbox").mkdir(parents=True)
        (vault / "Home.md").write_text("# Home\n")
        (vault / "00 Inbox" / "Alpha.md").write_text("# Alpha\n\nLinks to [[Beta]].\n")
        (vault / "00 Inbox" / "Beta.md").write_text("# Beta\n")
        outside = self.tmp / "outside.md"
        outside.write_text("# Secret\n")
        (vault / "escape.md").symlink_to(outside)
        self.brain_notes = [
            {"path": "Home.md", "basename": "Home", "type": "index", "title": "Home",
             "project": "", "zone": "root", "generated": True, "updated": "",
             "modified": "2026-11-28T07:00:00Z", "size": 8},
            {"path": "00 Inbox/Alpha.md", "basename": "Alpha", "type": "note", "title": "Alpha",
             "project": "demo", "zone": "00 Inbox", "generated": False, "updated": "",
             "modified": "2026-11-28T08:00:00Z", "size": 30},
            {"path": "00 Inbox/Beta.md", "basename": "Beta", "type": "note", "title": "Beta",
             "project": "demo", "zone": "00 Inbox", "generated": False, "updated": "",
             "modified": "2026-11-28T09:00:00Z", "size": 8},
        ]
        self.brain_graph = {
            "version": 1,
            "nodes": [
                {"id": "Home.md", "label": "Home", "type": "index", "project": "",
                 "zone": "root", "generated": True, "degree": 0},
                {"id": "00 Inbox/Alpha.md", "label": "Alpha", "type": "note", "project": "demo",
                 "zone": "00 Inbox", "generated": False, "degree": 1},
                {"id": "00 Inbox/Beta.md", "label": "Beta", "type": "note", "project": "demo",
                 "zone": "00 Inbox", "generated": False, "degree": 1},
            ],
            "edges": [
                {"source": "00 Inbox/Alpha.md", "target": "00 Inbox/Beta.md"},
            ],
            "unresolved": [],
            "stats": {"nodes": 3, "edges": 1, "unresolved": 0},
        }
        self.brain_note = {
            "path": "00 Inbox/Alpha.md", "basename": "Alpha",
            "frontmatter": {"type": "note", "title": "Alpha", "project": "demo", "tags": ["one", "two"]},
            "body": "# Alpha\n\nLinks to [[Beta]].\n",
        }
        (self.brain_dir / "list.json").write_text(json.dumps(self.brain_notes))
        (self.brain_dir / "graph.json").write_text(json.dumps(self.brain_graph))
        (self.brain_dir / "note.json").write_text(json.dumps(self.brain_note))
        self.brain_cli = self.tmp / "fake-brain"
        self.brain_cli.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            f"base = Path({str(self.brain_dir)!r})\n"
            f"expected_vault = {str(vault)!r}\n"
            "args = sys.argv[1:]\n"
            "if args[-1:] != ['--json']:\n"
            "    print('missing --json', file=sys.stderr); raise SystemExit(2)\n"
            "if os.environ.get('BRAIN_VAULT') != expected_vault:\n"
            "    print('wrong BRAIN_VAULT', file=sys.stderr); raise SystemExit(2)\n"
            "if 'T3_BOARD_TOKEN' in os.environ:\n"
            "    print('board token leaked', file=sys.stderr); raise SystemExit(2)\n"
            "cmd = args[0] if args else ''\n"
            "if cmd == 'list':\n"
            "    print((base / 'list.json').read_text())\n"
            "elif cmd == 'graph':\n"
            "    print((base / 'graph.json').read_text())\n"
            "elif cmd == 'get':\n"
            "    data = json.loads((base / 'note.json').read_text())\n"
            "    if len(args) < 2 or args[1] != data['path']:\n"
            "        print('note not found', file=sys.stderr)\n"
            "        raise SystemExit(1)\n"
            "    print(json.dumps(data))\n"
            "else:\n"
            "    raise SystemExit(2)\n"
        )
        self.brain_cli.chmod(0o755)
        board.Handler.brain_vault = vault
        board.Handler.brain_bin = str(self.brain_cli)
        board._BRAIN_CACHE.clear()
        board._BRAIN_LAST_REFRESH.clear()
        board.Handler.rate_limiter.clear()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def keep_env(self, name: str) -> None:
        """Restore `name` after the test, even when it was unset before it ran.

        The board reads `T3_BACKUPS_DIR` per request and the store reads `T3_REPORTS_DIR`,
        so an override left behind would point every later test (and every later suite)
        at this test's temporary directory instead of its own fixture.
        """
        previous = os.environ.get(name)

        def restore() -> None:
            if previous is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = previous

        self.addCleanup(restore)

    def request(self, method: str, path: str, body: dict | None = None, token: str | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-Board-Token"] = token
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        response = conn.getresponse()
        raw = response.read().decode()
        conn.close()
        return response, raw

    def write_heartbeat(self, seconds_ago: int, *, interval: int = 60, status: str = "ok") -> None:
        at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=seconds_ago)
        Path(self.db).with_name("watcher.json").write_text(json.dumps({
            "at": at.isoformat(), "interval": interval, "status": status,
            "message": "test heartbeat",
        }))

    def write_backup(self, seconds_ago: int) -> Path:
        """A file with the store's snapshot name; the route reads its UTC stamp."""
        backups = Path(os.environ["T3_BACKUPS_DIR"])
        backups.mkdir(parents=True, exist_ok=True)
        added = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=seconds_ago)
        path = backups / f"tickets-{added.strftime('%Y%m%d-%H%M%S')}.sqlite"
        path.write_bytes(b"")
        return path

    def metric_samples(self, raw: str) -> dict[str, float]:
        samples = {}
        for line in raw.splitlines():
            if not line or line.startswith("#"):
                continue
            name, value = line.rsplit(" ", 1)
            samples[name] = float(value)
        return samples

    # ---------------------------------------------------------------- Second Brain

    def test_brain_routes_require_the_token(self) -> None:
        for path in ("/api/brain/notes", "/api/brain/graph",
                     "/api/brain/note?path=Home.md"):
            without, _ = self.request("GET", path)
            self.assertEqual(without.status, 401, path)
            wrong, _ = self.request("GET", path, token="wrong")
            self.assertEqual(wrong.status, 401, path)

    def test_brain_routes_stay_closed_without_a_configured_token(self) -> None:
        configured = board.Handler.token
        board.Handler.token = ""
        try:
            response, _ = self.request("GET", "/api/brain/notes")
            self.assertEqual(response.status, 401)
            response, _ = self.request("GET", "/api/brain/note?path=Home.md")
            self.assertEqual(response.status, 401)
        finally:
            board.Handler.token = configured

    def test_brain_notes_and_graph_are_proxied_unchanged(self) -> None:
        response, raw = self.request("GET", "/api/brain/notes", token="secret")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw), self.brain_notes)
        response, raw = self.request("GET", "/api/brain/graph", token="secret")
        self.assertEqual(response.status, 200)
        graph = json.loads(raw)
        self.assertEqual(graph, self.brain_graph)
        self.assertEqual(graph["stats"], {"nodes": 3, "edges": 1, "unresolved": 0})

    def test_brain_refresh_bypasses_the_cache(self) -> None:
        first, raw = self.request("GET", "/api/brain/notes", token="secret")
        self.assertEqual(first.status, 200)
        self.assertEqual(len(json.loads(raw)), 3)
        (self.brain_dir / "list.json").write_text(json.dumps(self.brain_notes[:1]))
        cached, raw = self.request("GET", "/api/brain/notes", token="secret")
        self.assertEqual(cached.status, 200)
        self.assertEqual(len(json.loads(raw)), 3)
        fresh, raw = self.request("GET", "/api/brain/notes?refresh=1", token="secret")
        self.assertEqual(fresh.status, 200)
        self.assertEqual(len(json.loads(raw)), 1)

    def test_brain_token_is_not_forwarded_to_the_cli(self) -> None:
        os.environ["T3_BOARD_TOKEN"] = "must-not-leak"
        try:
            response, _ = self.request("GET", "/api/brain/notes", token="secret")
        finally:
            os.environ.pop("T3_BOARD_TOKEN", None)
        self.assertEqual(response.status, 200)

    def test_brain_empty_vault_setting_falls_back_to_the_default(self) -> None:
        self.assertEqual(board.brain_vault_path(""), Path.home() / "brain")
        self.assertEqual(board.brain_vault_path("   "), Path.home() / "brain")

    def test_brain_route_timeout_is_503(self) -> None:
        slow = self.tmp / "slow-brain-route"
        slow.write_text("#!/bin/sh\nsleep 2\n")
        slow.chmod(0o755)
        board.Handler.brain_bin = str(slow)
        board.Handler.brain_timeout = 0.05
        board._BRAIN_CACHE.clear()
        try:
            response, raw = self.request("GET", "/api/brain/notes", token="secret")
        finally:
            board.Handler.brain_timeout = 10.0
        self.assertEqual(response.status, 503)
        self.assertIn("timed out", json.loads(raw)["error"])

    def test_brain_refresh_is_coalesced(self) -> None:
        self.request("GET", "/api/brain/notes", token="secret")
        (self.brain_dir / "list.json").write_text(json.dumps(self.brain_notes[:1]))
        response, raw = self.request("GET", "/api/brain/notes?refresh=1", token="secret")
        self.assertEqual(response.status, 200)
        self.assertEqual(len(json.loads(raw)), 1)
        (self.brain_dir / "list.json").write_text(json.dumps(self.brain_notes[:2]))
        response, raw = self.request("GET", "/api/brain/notes?refresh=1", token="secret")
        self.assertEqual(response.status, 200)
        self.assertEqual(len(json.loads(raw)), 1, "a second immediate refresh must be coalesced")

    def test_brain_timeout_is_503(self) -> None:
        slow = self.tmp / "slow-brain"
        slow.write_text("#!/bin/sh\nsleep 2\n")
        slow.chmod(0o755)
        status, payload = board.brain_json(
            str(slow), self.brain_dir / "vault", ["list"], timeout=0.05
        )
        self.assertEqual(status, 503)
        self.assertIn("timed out", payload["error"])

    def test_brain_empty_vault_returns_empty_documents(self) -> None:
        (self.brain_dir / "list.json").write_text("[]")
        (self.brain_dir / "graph.json").write_text(json.dumps({
            "version": 1, "nodes": [], "edges": [], "unresolved": [],
            "stats": {"nodes": 0, "edges": 0, "unresolved": 0},
        }))
        board._BRAIN_CACHE.clear()
        response, raw = self.request("GET", "/api/brain/notes", token="secret")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw), [])
        response, raw = self.request("GET", "/api/brain/graph", token="secret")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw)["nodes"], [])

    def test_brain_missing_binary_is_503(self) -> None:
        board.Handler.brain_bin = str(self.tmp / "no-such-brain")
        response, raw = self.request("GET", "/api/brain/note?path=Home.md", token="secret")
        self.assertEqual(response.status, 503)
        self.assertIn("not executable", json.loads(raw)["error"])

    def test_brain_note_returns_frontmatter_and_body(self) -> None:
        response, raw = self.request(
            "GET", "/api/brain/note?path=00%20Inbox%2FAlpha.md", token="secret"
        )
        self.assertEqual(response.status, 200)
        note = json.loads(raw)
        self.assertEqual(note["path"], self.brain_note["path"])
        self.assertEqual(note["frontmatter"], self.brain_note["frontmatter"])
        self.assertEqual(note["body"], self.brain_note["body"])
        self.assertIn("<h1>Alpha</h1>", note["html"])

    def test_brain_note_rejects_traversal_and_non_markdown(self) -> None:
        cases = (
            "../outside.md",
            "%2e%2e%2foutside.md",
            "/etc/passwd",
            "00%20Inbox%2F..%2F..%2Foutside.md",
            "00%20Inbox%2F.%2FBeta.md",
            "Home.txt",
            "",
        )
        for case in cases:
            response, raw = self.request("GET", f"/api/brain/note?path={case}", token="secret")
            self.assertEqual(response.status, 400, case)
            self.assertIn("error", json.loads(raw), case)

    def test_brain_note_rejects_a_symlink_escape(self) -> None:
        response, raw = self.request("GET", "/api/brain/note?path=escape.md", token="secret")
        self.assertEqual(response.status, 400)
        self.assertIn("symbolic", json.loads(raw)["error"])

    def test_brain_missing_note_is_404(self) -> None:
        response, raw = self.request("GET", "/api/brain/note?path=nothere.md", token="secret")
        self.assertEqual(response.status, 404)
        self.assertIn("error", json.loads(raw))

    def test_brain_cli_failure_is_503_not_a_traceback(self) -> None:
        failing = self.tmp / "failing-brain"
        failing.write_text("#!/bin/sh\necho 'brain exploded' >&2\nexit 1\n")
        failing.chmod(0o755)
        board.Handler.brain_bin = str(failing)
        board._BRAIN_CACHE.clear()
        response, raw = self.request("GET", "/api/brain/notes", token="secret")
        self.assertEqual(response.status, 503)
        payload = json.loads(raw)
        self.assertEqual(payload["error"], "brain exploded")
        self.assertNotIn("Traceback", raw)

    def test_brain_page_mounts_nav_list_graph_and_vendored_library(self) -> None:
        response, raw = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        for marker in ("Second Brain", 'href="#brain"', 'id="brain-view"',
                       'id="brain-list-pane"', 'id="brain-graph"', 'data-mobile-pane="list"',
                       'id="brain-color"', 'aria-pressed="true"', 'id="brain-hover-toggle"',
                       'id="brain-help"', 'id="brain-help-inline"', 'id="brain-hover"',
                       'id="note-preview"', 'id="note-backlinks-search"',
                       'id="note-backlinks-clear"', 'id="note-backlinks-more"',
                       'id="theme-toggle"', 'id="custom-test"', 'id="attachment-add-path"',
                       'aria-label="Sections"', 'id="nav-board"', 'href="#board"',
                       "/static/brain.js", "/static/vendor/cytoscape.min.js"):
            self.assertIn(marker, raw, marker)
        script, js = self.request("GET", "/static/brain.js")
        self.assertEqual(script.status, 200)
        self.assertIn("javascript", script.headers.get("Content-Type", ""))
        self.assertNotIn("innerHTML", js)
        vendor, _ = self.request("GET", "/static/vendor/cytoscape.min.js")
        self.assertEqual(vendor.status, 200)
        self.assertIn("javascript", vendor.headers.get("Content-Type", ""))
        self.assertTrue((board.STATIC / "vendor" / "cytoscape.LICENSE").is_file())

    def test_guide_page_is_served(self) -> None:
        response, raw = self.request("GET", "/guide")
        self.assertEqual(response.status, 200)
        self.assertIn("text/html", response.headers.get("Content-Type", ""))
        self.assertIn("Ticket lifecycle", raw)
        self.assertIn("Test command", raw)

    def test_every_response_carries_security_headers(self) -> None:
        response, raw = self.request("GET", "/")
        csp = response.headers.get("Content-Security-Policy", "")
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertIn("script-src 'self' 'nonce-", csp)
        self.assertNotIn("script-src 'self' 'unsafe-inline'", csp)
        self.assertIn("camera=()", response.headers.get("Permissions-Policy", ""))
        nonce = re.search(r"'nonce-([^']+)'", csp).group(1)
        scripts = re.findall(r"<script([^>]*)>", raw)
        self.assertTrue(scripts)
        for attrs in scripts:
            self.assertIn(f'nonce="{nonce}"', attrs)
        response, _ = self.request("GET", "/api/tickets")
        self.assertEqual(response.headers.get("Referrer-Policy"), "no-referrer")
        response, _ = self.request("GET", "/metrics")
        self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'", response.headers.get("Content-Security-Policy", ""))

    def test_a_sent_response_does_not_leave_its_nonce_behind(self) -> None:
        """A nonce belongs to one response: a later JSON/metrics answer must not reuse it.

        A unit seam, because the server speaks HTTP/1.0 and closes the connection after every
        response, so a real keep-alive sequence cannot be produced here.
        """
        handler = object.__new__(board.Handler)
        headers: dict = {}
        handler.wfile = io.BytesIO()
        handler.send_response = lambda status: None
        handler.send_header = lambda name, value: headers.setdefault(name, value)
        handler.end_headers = lambda: None
        body = board.tag_with_nonce(b"<script></script>", handler._new_csp_nonce())
        handler._send(200, body, "text/html; charset=utf-8")
        self.assertIn("'nonce-", headers["Content-Security-Policy"])
        self.assertEqual(handler._csp_nonce, "", "an HTML response must not leave its nonce behind")
        # The next answer on a connection advertises no nonce at all.
        headers.clear()
        handler._send(200, b"{}", "application/json; charset=utf-8")
        self.assertNotIn("'nonce-", headers["Content-Security-Policy"])

    def test_csp_drops_the_inline_style_exception(self) -> None:
        """Styles are nonce-only: `style-src` must not accept inline attributes."""
        for path in ("/", "/guide"):
            response, raw = self.request("GET", path)
            self.assertEqual(response.status, 200, path)
            csp = response.headers.get("Content-Security-Policy", "")
            self.assertNotIn("unsafe-inline", csp, path)
            style_src = re.search(r"style-src ([^;]+);", csp)
            self.assertIsNotNone(style_src, path)
            # A nonce plus the one exact vendor stylesheet hash; nothing else.
            self.assertRegex(
                style_src.group(1),
                r"^'self' 'nonce-[^']+' 'sha256-[A-Za-z0-9+/=]+'$",
                path,
            )
            nonce = re.search(r"'nonce-([^']+)'", csp).group(1)
            styles = re.findall(r"<style([^>]*)>", raw)
            self.assertTrue(styles, path)
            for attrs in styles:
                self.assertIn(f'nonce="{nonce}"', attrs, path)
            for attrs in re.findall(r"<script([^>]*)>", raw):
                self.assertIn(f'nonce="{nonce}"', attrs, path)

    def test_each_html_response_tags_its_elements_exactly_once(self) -> None:
        """Every tag carries one nonce, and it is the one in that response's header."""
        for path in ("/", "/guide", "/static/index.html"):
            nonces = []
            for stage in ("first", "second"):
                response, raw = self.request("GET", path)
                self.assertEqual(response.status, 200, (path, stage))
                csp = response.headers.get("Content-Security-Policy", "")
                nonce = re.search(r"'nonce-([^']+)'", csp).group(1)
                nonces.append(nonce)
                tags = re.findall(r"<(?:script|style)([^>]*)>", raw)
                self.assertTrue(tags, path)
                for attrs in tags:
                    self.assertEqual(attrs.count("nonce="), 1, (path, stage, attrs))
                    self.assertIn(f'nonce="{nonce}"', attrs, (path, stage))
            # A nonce is per response: reusing one across responses defeats its purpose.
            self.assertNotEqual(nonces[0], nonces[1], path)

    def test_nonce_tagging_leaves_an_already_tagged_element_alone(self) -> None:
        """Tagging twice must not produce a duplicate attribute the browser would drop."""
        body = b'<script nonce="abc" src="/x.js"></script><style nonce="abc">b</style>'
        self.assertEqual(board.tag_with_nonce(body, "abc"), body)
        self.assertEqual(board.tag_with_nonce(body, "other"), body)

    def test_nonce_tagging_ignores_attributes_that_merely_end_in_nonce(self) -> None:
        body = b'<script data-nonce="x"></script>'
        self.assertEqual(
            board.tag_with_nonce(body, "abc"),
            b'<script nonce="abc" data-nonce="x"></script>',
        )

    def test_nonce_tagging_covers_every_script_and_style_open_tag(self) -> None:
        body = (
            b'<script src="a.js"></script>\n<style>\nb {}\n</style>\n'
            b'<script type="module">x()</script>'
        )
        tagged = board.tag_with_nonce(body, "n1")
        self.assertEqual(tagged.count(b'nonce="n1"'), 3)
        for attrs in re.findall(r"<(?:script|style)([^>]*)>", tagged.decode()):
            self.assertIn('nonce="n1"', attrs)

    def test_csp_allows_the_cytoscape_stylesheet_by_hash(self) -> None:
        """Cytoscape injects an unnonceable `<style>`; only its exact hash is allowed."""
        response, _ = self.request("GET", "/")
        csp = response.headers.get("Content-Security-Policy", "")
        self.assertIn("'sha256-pgvDUBa4IjFA2yuSJ2cqcyxmNYJMborsd0ORcRv9vw8='", csp)
        self.assertEqual(csp.count("sha256-"), 1, csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("unsafe-inline", csp.split("script-src")[1])
        self.assertRegex(csp, r"script-src 'self' 'nonce-[^']+';")

    def test_pages_have_no_inline_style_attributes(self) -> None:
        """Every former `style=` attribute is a class, or the CSP would drop it."""
        for path in ("/", "/guide", "/static/index.html"):
            response, raw = self.request("GET", path)
            self.assertEqual(response.status, 200, path)
            self.assertNotIn("unsafe-inline", response.headers.get("Content-Security-Policy", ""), path)
            offenders = [tag for tag in re.findall(r"<[a-zA-Z][^>]*>", raw)
                         if re.search(r"\sstyle\s*=", tag)]
            self.assertEqual(offenders, [], path)

    def test_former_inline_styles_are_named_classes(self) -> None:
        """The former inline styles are classes: styled in the sheet and used by the markup."""
        source = (board.STATIC / "index.html").read_text(encoding="utf-8")
        for selector in (".board-note {", ".dialog-note {", ".chip.approvals {"):
            self.assertIn(selector, source, selector)

        def classes(tag: str) -> set[str]:
            """The `class` tokens of one tag, independent of attribute order or quoting."""
            match = re.search(r"class\s*=\s*([\"'])(.*?)\1", tag)
            return set(match.group(2).split()) if match else set()

        # `board-note` is a modifier on the hint paragraph; no element carries it alone.
        hinted = [tag for tag in re.findall(r"<p\b[^>]*>", source) if "board-note" in classes(tag)]
        self.assertTrue(hinted, "board-note must style at least one paragraph")
        for tag in hinted:
            self.assertTrue({"hint", "board-note"} <= classes(tag), tag)
        # The explanatory note is dialog copy: every use must sit inside a `<dialog>` block,
        # however many notes the markup grows.
        notes = [match.start() for match in re.finditer(r"<p\b[^>]*>", source)
                 if "dialog-note" in classes(match.group(0))]
        self.assertTrue(notes, "dialog-note must style at least one paragraph")
        dialogs = [(match.start(), source.find("</dialog>", match.start()))
                   for match in re.finditer(r"<dialog\b", source)]
        for offset in notes:
            self.assertTrue(
                any(start < offset < end for start, end in dialogs),
                "a dialog-note paragraph must sit inside a <dialog>",
            )
        chips = [tag for tag in re.findall(r"<span\b[^>]*>", source)
                 if "approvals" in classes(tag)]
        self.assertTrue(chips, "the approvals chip must be a span carrying `approvals`")
        for tag in chips:
            self.assertIn("chip", classes(tag), tag)

    def test_home_page_links_to_the_guide(self) -> None:
        response, raw = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        self.assertIn('href="/guide"', raw)
        self.assertIn('name="brain-vault" content="vault"', raw)

    def test_guide_embeds_screenshots_that_exist(self) -> None:
        response, raw = self.request("GET", "/guide")
        self.assertEqual(response.status, 200)
        sources = re.findall(r'<img src="(/static/shots/[^"]+)"', raw)
        self.assertGreaterEqual(len(sources), 3)
        for src in sources:
            self.assertTrue((board.STATIC / "shots" / Path(src).name).is_file(), src)
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("GET", src)
            image = conn.getresponse()
            body = image.read()
            conn.close()
            self.assertEqual(image.status, 200, src)
            expected_type = "image/svg+xml" if src.endswith(".svg") else "image/png"
            self.assertEqual(image.headers.get("Content-Type"), expected_type, src)
            self.assertGreater(len(body), 1000, src)

    def test_dialogs_explain_their_fields(self) -> None:
        _, raw = self.request("GET", "/")
        # The adopt dialog repeats the test-command explanation and links to the guide.
        self.assertEqual(raw.count('href="/guide#test-command"'), 2)
        for phrase in (
            "Point at the repository root",
            "The 40 most recent T3 threads",
            "The label shown in ticket dialogs",
            "The T3 harness that runs the thread",
        ):
            self.assertIn(phrase, raw)

    def test_guide_button_is_visually_distinct(self) -> None:
        _, raw = self.request("GET", "/")
        self.assertIn('class="btn guide"', raw)
        self.assertIn('aria-label="Open the guide', raw)

    def test_tickets_expose_the_verdict_but_not_the_review_prose(self) -> None:
        store = TicketStore(self.db, self.config)
        store.attach_verifier("T-0001", "rev-1", "run-1", "pi", "m", "baseline-hash")
        store.record_verdict("T-0001", "ACCEPT", "internal reviewer note")
        store.close()
        response, raw = self.request("GET", "/api/tickets")
        self.assertEqual(response.status, 200)
        payload = json.loads(raw)
        ticket = next(item for item in payload["tickets"] if item["id"] == "T-0001")
        self.assertEqual(ticket["verify_verdict"], "ACCEPT")
        for hidden in ("verify_findings", "verify_baseline", "verify_run_id"):
            self.assertNotIn(hidden, ticket)
        self.assertEqual(payload["verification"]["maxAttempts"], 2)

    def test_tickets_expose_host_verification_provenance_but_hide_internal_fields(self) -> None:
        store = TicketStore(self.db, self.config)
        store.attach_verifier("T-0001", "rev-1", "run-1", "pi", "m", "tree-b")
        store.record_verdict("T-0001", "ACCEPT", "ok")
        store.record_host_verification(
            "T-0001", "PASS", detail="host verification passed: exit 0 (5 ms)",
            baseline="tree-b", command="make check", exit_code=0,
            duration_ms=5, output="secret tail",
        )
        store.close()
        response, raw = self.request("GET", "/api/tickets")
        self.assertEqual(response.status, 200)
        ticket = next(item for item in json.loads(raw)["tickets"] if item["id"] == "T-0001")
        self.assertEqual(ticket["verify_result"], "PASS")
        self.assertEqual(ticket["verify_result_source"], "host")
        self.assertEqual(ticket["verify_result_command"], "make check")
        self.assertEqual(ticket["verify_result_exit_code"], 0)
        self.assertEqual(ticket["verify_result_duration_ms"], 5)
        self.assertEqual(ticket["verify_result_detail"], "host verification passed: exit 0 (5 ms)")
        self.assertTrue(ticket["verify_result_at"])
        for hidden in ("verify_result_baseline", "verify_result_output", "verify_baseline"):
            self.assertNotIn(hidden, ticket, hidden)

    def test_project_defaults_do_not_fill_the_test_command(self) -> None:
        response, raw = self.request("GET", "/api/tickets")
        payload = json.loads(raw)
        self.assertEqual(payload["projectDefaults"]["t3-workflow"]["test_cmd"], "make check")
        response, raw = self.request(
            "POST", "/api/tickets",
            {"title": "one line", "project": "t3-workflow", "profile": "fast"},
            token="secret",
        )
        self.assertEqual(response.status, 200, raw)
        ticket = json.loads(raw)["ticket"]
        self.assertEqual(ticket["test_cmd"], "")
        self.assertEqual(ticket["test_discovery"], 0)

    def test_ticket_risk_and_trust_are_created_validated_and_edited(self) -> None:
        response, raw = self.request(
            "POST", "/api/tickets",
            {"title": "low change", "project": "t3-workflow", "profile": "fast",
             "risk_tier": "low", "trust_level": "T2"},
            token="secret",
        )
        self.assertEqual(response.status, 200, raw)
        ticket = json.loads(raw)["ticket"]
        self.assertEqual((ticket["risk_tier"], ticket["trust_level"]), ("low", "T0"))
        response, raw = self.request(
            "POST", "/api/tickets",
            {"title": "bad", "project": "t3-workflow", "profile": "fast", "risk_tier": "critical"},
            token="secret",
        )
        self.assertEqual(response.status, 409, raw)
        response, raw = self.request(
            "POST", f"/api/tickets/{ticket['id']}/edit",
            {"risk_tier": "medium", "trust_level": "T3"}, token="secret",
        )
        self.assertEqual(response.status, 200, raw)
        edited = json.loads(raw)["ticket"]
        self.assertEqual((edited["risk_tier"], edited["trust_level"]), ("medium", "T0"))

    def test_edit_endpoint_updates_a_ticket(self) -> None:
        response, raw = self.request(
            "POST", "/api/tickets/T-0001/edit",
            {"title": "edited", "priority": 1}, token="secret",
        )
        self.assertEqual(response.status, 200, raw)
        self.assertEqual(json.loads(raw)["ticket"]["title"], "edited")

    def test_delete_requires_confirm_and_keeps_the_report(self) -> None:
        response, raw = self.request("POST", "/api/tickets/T-0001/delete", {}, token="secret")
        self.assertEqual(response.status, 400)
        response, raw = self.request(
            "POST", "/api/tickets/T-0001/delete", {"confirm": True}, token="secret"
        )
        self.assertEqual(response.status, 200, raw)
        self.assertEqual(json.loads(raw)["deleted"]["id"], "T-0001")
        report, body = self.request("GET", "/api/report/T-0001")
        self.assertEqual(report.status, 200)
        self.assertIn("T-0001", body)

    def test_the_board_offers_edit_and_delete(self) -> None:
        response, raw = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        for needle in ("/edit", "/delete", "Delete", "confirm: true", "edit", "Save changes"):
            self.assertIn(needle, raw)

    def test_a_ticket_whose_project_left_t3_is_marked(self) -> None:
        store = TicketStore(self.db, self.config)
        store.add("orphan", "no-such-project", model_profile="fast", status="backlog")
        store.close()
        response, raw = self.request("GET", "/api/tickets")
        payload = json.loads(raw)
        by_project = {ticket["project"]: ticket for ticket in payload["tickets"]}
        self.assertTrue(by_project["no-such-project"]["project_missing"])
        self.assertFalse(by_project["t3-workflow"]["project_missing"])

    def test_folder_picker_requires_the_token_and_refuses_system_paths(self) -> None:
        response, _ = self.request("GET", "/api/fs?path=")
        self.assertEqual(response.status, 401)
        folder = Path(tempfile.mkdtemp(prefix="fs-"))
        (folder / "child").mkdir()
        response, raw = self.request("GET", f"/api/fs?path={folder}", token="secret")
        self.assertEqual(response.status, 200, raw)
        payload = json.loads(raw)
        self.assertEqual(payload["path"], str(folder.resolve()))
        self.assertIn("child", [entry["name"] for entry in payload["directories"]])
        # The temp folder itself is outside home, so the outside-home path is already
        # covered without listing all of /tmp (which can hold tens of thousands of dirs).
        self.assertFalse(str(folder).startswith(str(Path.home()) + "/"))
        # system and hidden trees are refused before any listing
        for blocked in ("/proc", "/sys", f"{folder}/.hidden"):
            response, _ = self.request("GET", f"/api/fs?path={blocked}", token="secret")
            self.assertEqual(response.status, 403, blocked)

    def test_the_board_has_a_visible_test_gate_and_honest_help(self) -> None:
        response, raw = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        for marker in (
            'id="test-gate-label"', 'id="test-gate-help"', 'id="custom-test"',
            'id="custom-test-fields"', 'id="test-source"', 'id="test-warning"',
            'id="auto-test-hint"', 'aria-describedby="test-gate-help test-mode-help"',
            'role="alert"',
        ):
            self.assertIn(marker, raw)
        self.assertIn("not accepted as auto-merge proof", raw)
        self.assertNotIn('id="custom-test-fields" hidden', raw)

    def test_the_board_has_readers_for_reports_threads_and_folders(self) -> None:
        _, raw = self.request("GET", "/")
        for element in ("dlg-report", "dlg-thread", "dlg-fs", "data-browse", "test-warning", "project-rows"):
            self.assertIn(element, raw)
        # Copy is compared with normalised whitespace, so wrapping the source cannot break a test.
        text = " ".join(raw.split())
        for phrase in ("How projects and tickets relate", "ALL of its threads"):
            self.assertIn(phrase, text)

    def test_removing_a_project_needs_the_exact_title_and_runs_force(self) -> None:
        os.environ["T3_ARGS_FILE"] = str(self.args_file)
        response, _ = self.request("POST", "/api/projects/p1/remove", {}, token="secret")
        self.assertEqual(response.status, 400)
        response, _ = self.request(
            "POST", "/api/projects/p1/remove", {"confirm": "wrong title"}, token="secret"
        )
        self.assertEqual(response.status, 400)
        response, raw = self.request(
            "POST", "/api/projects/p1/remove", {"confirm": "t3-workflow"}, token="secret"
        )
        self.assertEqual(response.status, 200, raw)
        args = self.args_file.read_text().split()
        self.assertEqual(args[:3], ["project", "remove", "p1"])
        self.assertIn("--force", args)
        response, _ = self.request(
            "POST", "/api/projects/missing/remove", {"confirm": "x"}, token="secret"
        )
        self.assertEqual(response.status, 404)

    def test_project_removal_needs_the_token(self) -> None:
        response, _ = self.request("POST", "/api/projects/p1/remove", {"confirm": "t3-workflow"})
        self.assertEqual(response.status, 401)

    def test_report_html_is_escaped_and_carries_the_review(self) -> None:
        store = TicketStore(self.db, self.config)
        store.update("T-0001", title="<script>alert(1)</script>")
        store.attach_verifier("T-0001", "rev-1", "run-1", "pi", "m", "baseline")
        store.record_verdict("T-0001", "ACCEPT", "looks right")
        store.close()
        response, raw = self.request("GET", "/api/report/T-0001?format=html")
        self.assertEqual(response.status, 200)
        self.assertIn("text/html", response.headers.get("Content-Type", ""))
        # A live request is a full document, exactly like the archived page: a head, the board's
        # own favicon and one nonced `<style>` (the CSP is nonce-only, so an unnonced page is
        # unstyled and the browser asks for a /favicon.ico the board does not serve).
        self.assertTrue(raw.startswith("<!doctype html>"), raw[:40])
        self.assertIn('<link rel="icon" type="image/svg+xml" href="/static/favicon.svg">', raw)
        self.assertIn("<main>", raw)
        self.assertRegex(raw, r'<style nonce="[^"]+">')
        self.assertIn("Independent review", raw)
        self.assertIn("Started", raw)   # the two renderers share one fact list
        self.assertIn("&lt;script&gt;", raw)
        self.assertNotIn("<script>alert(1)</script>", raw)

    def test_the_payload_carries_a_review_label(self) -> None:
        store = TicketStore(self.db, self.config)
        store.attach_verifier("T-0001", "rev-1", "run-1", "pi", "m", "base")
        store.record_verdict("T-0001", "ACCEPT", "ok")
        store.close()
        _, raw = self.request("GET", "/api/tickets")
        ticket = next(item for item in json.loads(raw)["tickets"] if item["id"] == "T-0001")
        self.assertEqual(ticket["review_label"], "accept · first attempt")

    def test_a_deleted_tickets_html_report_is_served_from_disk(self) -> None:
        store = TicketStore(self.db, self.config)
        store.delete("T-0001")           # writes the markdown and the page first
        store.close()
        response, raw = self.request("GET", "/api/report/T-0001?format=html")
        self.assertEqual(response.status, 200)
        self.assertIn("T-0001", raw)
        self.assertIn("href=\"/static/favicon.svg\"", raw)

    def test_report_pages_carry_the_response_nonce_on_their_style(self) -> None:
        """Live and archived report pages both carry the response nonce on their `<style>`."""
        store = TicketStore(self.db, self.config)
        store.attach_verifier("T-0001", "rev-1", "run-1", "pi", "m", "baseline")
        store.close()

        def html_page(stage: str) -> tuple[str, str]:
            response, raw = self.request("GET", "/api/report/T-0001?format=html")
            self.assertEqual(response.status, 200, stage)
            self.assertIn("text/html", response.headers.get("Content-Type", ""), stage)
            csp = response.headers.get("Content-Security-Policy", "")
            self.assertNotIn("unsafe-inline", csp, stage)
            # Only `_nonced_html` sets the response nonce, so a nonce in the header proves this
            # HTML body went through it — both the live document and the archived page carry a
            # `<style>` of their own, and it must declare that nonce.
            match = re.search(r"'nonce-([^']+)'", csp)
            self.assertIsNotNone(match, stage)
            styles = re.findall(r"<style([^>]*)>", raw)
            self.assertTrue(styles, stage)
            for attrs in styles:
                self.assertIn(f'nonce="{match.group(1)}"', attrs, stage)
            return match.group(1), raw

        _, live = html_page("live")
        # The live page is a document, not the dialog's fragment: the head is what lets a browser
        # opened straight at this route find the favicon and apply the nonced stylesheet.
        self.assertTrue(live.startswith("<!doctype html>"), live[:40])
        self.assertIn('<link rel="icon" type="image/svg+xml" href="/static/favicon.svg">', live)
        self.assertLess(live.index('<link rel="icon"'), live.index("</head>"))

        store = TicketStore(self.db, self.config)
        store.delete("T-0001")           # writes the archived page before removing the row
        store.close()
        nonce, raw = html_page("deleted")
        # The archived report is a full document, un-nonced until `_nonced_html` tags it:
        # `style-src 'self' 'nonce-…'` drops an unnonced `<style>` and the page renders unstyled.
        styles = re.findall(r"<style([^>]*)>", raw)
        self.assertTrue(styles)
        for attrs in styles:
            self.assertIn(f'nonce="{nonce}"', attrs)
        # Markdown is not HTML: it is served untouched and gets no nonce at all.
        response, raw = self.request("GET", "/api/report/T-0001")
        self.assertEqual(response.status, 200)
        self.assertIn("text/markdown", response.headers.get("Content-Type", ""))
        self.assertNotIn("nonce-", response.headers.get("Content-Security-Policy", ""))
        self.assertNotIn("nonce=", raw)

    def test_the_board_explains_its_own_labels(self) -> None:
        _, raw = self.request("GET", "/")
        text = " ".join(raw.split())
        for phrase in ("What the board means", "Priority", "urgent", "later",
                       "project missing", "review", "Force move"):
            self.assertIn(phrase, text)
        self.assertIn('aria-label="What the columns, priorities and badges mean"', raw)

    def test_the_layout_contract_that_keeps_the_actions_reachable(self) -> None:
        _, raw = self.request("GET", "/")
        style = raw.split("</style>")[0]
        for rule in ("position: sticky", "max-height: 88dvh", "max-height: 26dvh",
                     "dialog label { display: block; font-size", "dialog label > input, dialog label > select"):
            self.assertIn(rule, style)
        self.assertIn('name="priority" required', raw)
        # inside the project dialog, the scrollable list comes before the sticky action row
        dialog = raw[raw.index('id="dlg-project"'):]
        dialog = dialog[:dialog.index("</dialog>")]
        self.assertLess(dialog.index('id="project-rows"'), dialog.index('class="row actions"'))

    def test_registering_the_same_folder_twice_is_refused_clearly(self) -> None:
        con = sqlite3.connect(self.t3_db)
        con.execute("insert into projection_projects values ('p9','brain','%s',null)" % self.tmp)
        con.commit(); con.close()
        response, raw = self.request(
            "POST", "/api/projects",
            {"title": "brain-obsidian", "path": str(self.tmp)}, token="secret",
        )
        self.assertEqual(response.status, 409, raw)
        self.assertIn("already the project 'brain'", json.loads(raw)["error"])

    def test_a_cli_failure_is_reported_as_one_line(self) -> None:
        os.environ["T3_ARGS_FILE"] = str(self.args_file)
        folder = Path(tempfile.mkdtemp(prefix="new-project-"))
        response, raw = self.request(
            "POST", "/api/projects",
            {"title": "fail", "path": str(folder)}, token="secret",
        )
        self.assertEqual(response.status, 409, raw)
        self.assertEqual(json.loads(raw)["error"], "first line of the failure")

    def test_waits_show_a_progress_bar_and_a_spinner(self) -> None:
        _, raw = self.request("GET", "/")
        for needle in ('id="progress"', "spinner", "is-busy", "withBusy"):
            self.assertIn(needle, raw)

    def test_projects_report_the_test_command_they_declare(self) -> None:
        workspace = Path(tempfile.mkdtemp(prefix="declared-"))
        (workspace / "Makefile").write_text("check:\n\ttrue\n")
        con = sqlite3.connect(self.t3_db)
        con.execute("insert into projection_projects values ('p7','declared','%s',null)" % workspace)
        con.commit(); con.close()
        _, raw = self.request("GET", "/api/projects")
        project = next(item for item in json.loads(raw)["projects"] if item["title"] == "declared")
        self.assertEqual(project["test_command"], "make check")
        self.assertIn("Makefile", project["test_command_source"])

    def test_a_new_ticket_starts_without_a_test_command(self) -> None:
        workspace = Path(tempfile.mkdtemp(prefix="declared-"))
        (workspace / "Makefile").write_text("check:\n\ttrue\n")
        con = sqlite3.connect(self.t3_db)
        con.execute("insert into projection_projects values ('p8','declared2','%s',null)" % workspace)
        con.commit(); con.close()
        response, raw = self.request(
            "POST", "/api/tickets",
            {"title": "one line", "project": "declared2", "profile": "fast",
             "test_cmd": "custom-check"},
            token="secret",
        )
        self.assertEqual(response.status, 200, raw)
        self.assertEqual(json.loads(raw)["ticket"]["test_cmd"], "custom-check")

    def test_a_project_that_needs_setup_is_not_auto_filled(self) -> None:
        workspace = Path(tempfile.mkdtemp(prefix="needs-setup-"))
        (workspace / "Makefile").write_text("check:\n\ttrue\n")
        tests = workspace / "tests"
        tests.mkdir()
        (tests / "conftest.py").write_text("DATABASE_URL = 'postgresql://x'\n")
        con = sqlite3.connect(self.t3_db)
        con.execute("insert into projection_projects values ('p10','needs-setup','%s',null)" % workspace)
        con.commit(); con.close()
        _, raw = self.request("GET", "/api/projects")
        project = next(item for item in json.loads(raw)["projects"] if item["title"] == "needs-setup")
        self.assertTrue(project["test_command_needs_setup"])
        response, raw = self.request(
            "POST", "/api/tickets",
            {"title": "one line", "project": "needs-setup", "profile": "fast"},
            token="secret",
        )
        self.assertEqual(response.status, 200, raw)
        self.assertEqual(json.loads(raw)["ticket"]["test_cmd"], "")

    def test_the_payload_carries_watcher_liveness(self) -> None:
        heartbeat = self.db.with_name("watcher.json")
        heartbeat.write_text(json.dumps({
            "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "interval": 120, "status": "ok", "message": "no ticket is ready",
        }))
        _, raw = self.request("GET", "/api/tickets")
        watcher = json.loads(raw)["watcher"]
        self.assertFalse(watcher["stale"])
        self.assertEqual(watcher["interval"], 120)
        self.assertLess(watcher["ageSeconds"], 60)

    def test_live_status_reads_the_t3_database(self) -> None:
        con = sqlite3.connect(self.db)
        con.execute("update tickets set thread_id='th-1' where id='T-0002'")
        con.commit(); con.close()
        con = sqlite3.connect(self.t3_db)
        con.execute("insert into orchestration_v2_projection_runs values ('r2','th-1',2,'running')")
        con.execute(
            "insert into orchestration_v2_projection_messages values"
            " ('m1','th-1','assistant','2026-11-28T09:09:50Z',"
            " '{\"text\":\"working on it\"}')"
        )
        con.execute(
            "insert into orchestration_v2_projection_turn_items values"
            " ('t1','th-1',1,'command_execution','completed','2026-11-28T09:09:51Z',"
            " '{\"title\":\"pytest -q\"}')"
        )
        con.commit(); con.close()
        response, raw = self.request("GET", "/api/tickets/T-0002/live", token="secret")
        self.assertEqual(response.status, 200, raw)
        payload = json.loads(raw)
        implementation = next(item for item in payload["threads"] if item["role"] == "implementation")
        self.assertEqual(implementation["thread"]["status"], "running")
        self.assertEqual(implementation["thread"]["model"], "pi/m")
        self.assertIn("working on it", implementation["messages"][0]["text"])
        self.assertEqual(implementation["activity"][0]["type"], "command_execution")

    def test_live_status_needs_a_thread(self) -> None:
        response, _ = self.request("GET", "/api/tickets/T-0001/live", token="secret")
        self.assertEqual(response.status, 400)

    def test_an_uploaded_attachment_is_stored_and_returned(self) -> None:
        os.environ["T3_ATTACHMENTS_DIR"] = str(self.tmp / "attachments")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/attachments", body=b"hello file",
                     headers={"X-Board-Token": "secret", "X-Filename": "spec%20note.txt"})
        response = conn.getresponse()
        raw = response.read().decode()
        conn.close()
        self.assertEqual(response.status, 200, raw)
        payload = json.loads(raw)
        self.assertEqual(payload["name"], "spec note.txt")
        self.assertTrue(Path(payload["path"]).is_file())
        self.assertEqual(Path(payload["path"]).read_bytes(), b"hello file")

    def test_an_attachment_can_be_opened_with_the_token(self) -> None:
        directory = self.tmp / "attachments"
        os.environ["T3_ATTACHMENTS_DIR"] = str(directory)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/attachments", body=b"hello attachment",
                     headers={"X-Board-Token": "secret", "X-Filename": "note.txt"})
        response = conn.getresponse()
        payload = json.loads(response.read().decode())
        conn.close()
        path = payload["path"]
        response, raw = self.request("GET", "/api/attachments?path=" + path, token="secret")
        self.assertEqual(response.status, 200, raw)
        self.assertEqual(response.headers.get("Content-Type"), "text/plain; charset=utf-8")
        self.assertIn("inline", response.headers.get("Content-Disposition", ""))
        without, _ = self.request("GET", "/api/attachments?path=" + path)
        self.assertEqual(without.status, 401)
        outside, _ = self.request("GET", "/api/attachments?path=/etc/passwd", token="secret")
        self.assertEqual(outside.status, 400)
        missing, _ = self.request("GET", "/api/attachments?path=" + str(directory / "gone.txt"),
                                  token="secret")
        self.assertEqual(missing.status, 404)

    def test_attachment_symlink_escape_is_rejected(self) -> None:
        directory = self.tmp / "attachments"
        directory.mkdir()
        outside = self.tmp / "outside.txt"
        outside.write_text("secret")
        (directory / "link.txt").symlink_to(outside)
        os.environ["T3_ATTACHMENTS_DIR"] = str(directory)
        response, _ = self.request(
            "GET", "/api/attachments?path=" + quote(str(directory / "link.txt")), token="secret"
        )
        self.assertEqual(response.status, 400)

    def test_attachment_unicode_filename_and_tokenless_post(self) -> None:
        directory = self.tmp / "attachments"
        os.environ["T3_ATTACHMENTS_DIR"] = str(directory)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/attachments", body=b"photo",
                     headers={"X-Board-Token": "secret", "X-Filename": "%E7%85%A7%E7%89%87.txt"})
        response = conn.getresponse()
        payload = json.loads(response.read().decode())
        conn.close()
        self.assertEqual(response.status, 200)
        response, _ = self.request("GET", "/api/attachments?path=" + quote(payload["path"]), token="secret")
        self.assertEqual(response.status, 200)
        self.assertIn("filename*=UTF-8''", response.headers.get("Content-Disposition", ""))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/attachments", body=b"x", headers={"X-Filename": "x.txt"})
        response = conn.getresponse(); response.read(); conn.close()
        self.assertEqual(response.status, 401)

    def test_attachment_html_is_downloaded_not_inlined(self) -> None:
        directory = self.tmp / "attachments"
        os.environ["T3_ATTACHMENTS_DIR"] = str(directory)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/attachments", body=b"<script>alert(1)</script>",
                     headers={"X-Board-Token": "secret", "X-Filename": "page.html"})
        response = conn.getresponse()
        payload = json.loads(response.read().decode())
        conn.close()
        response, _ = self.request("GET", "/api/attachments?path=" + quote(payload["path"]), token="secret")
        self.assertEqual(response.status, 200)
        self.assertIn("text/html", response.headers.get("Content-Type"))
        self.assertIn("attachment", response.headers.get("Content-Disposition", ""))
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")

    def test_attachment_uploads_are_rate_limited(self) -> None:
        directory = self.tmp / "attachments"
        os.environ["T3_ATTACHMENTS_DIR"] = str(directory)
        old = board.Handler.rate_limits["attachments"]
        board.Handler.rate_limits["attachments"] = (1, 60)
        board.Handler.rate_limiter.clear()
        try:
            results = []
            for body in (b"one", b"two"):
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                conn.request("POST", "/api/attachments", body=body,
                             headers={"X-Board-Token": "secret", "X-Filename": "x.txt"})
                response = conn.getresponse()
                results.append(response.status)
                response.read()
                conn.close()
        finally:
            board.Handler.rate_limits["attachments"] = old
            board.Handler.rate_limiter.clear()
        self.assertEqual(results, [200, 429])

    def test_new_ticket_hides_manual_model_fields_for_a_preset(self) -> None:
        _, raw = self.request("GET", "/")
        for needle in ('id="manual-model-fields"', 'aria-controls="manual-model-fields"',
                       'id="preset-hint"', 'function syncPresetFields',
                       'fields.hidden = !show'):
            self.assertIn(needle, raw)

    def test_the_board_has_confirm_dialogs_and_a_drop_zone(self) -> None:
        _, raw = self.request("GET", "/")
        for needle in ('id="dlg-confirm"', 'id="attachment-drop"', 'id="watcher"',
                       'id="dlg-live"', 'id="live-thread"', 'id="live-answer"', 'id="report-intro"', 'id="report-page"', 'id="dlg-attachment"', 'id="attachment-body"',
                       'id="attachment-preview"', 'id="timezone"', 'class="req"'):
            self.assertIn(needle, raw)

    def test_list_public_does_not_ship_release_details(self) -> None:
        store = TicketStore(self.db, self.config)
        store.set_release_changes("T-0001", "abc", [{"status": "M", "path": "src/app.py"}], "1 file changed")
        store.close()
        _, raw = self.request("GET", "/api/tickets")
        ticket = next(item for item in json.loads(raw)["tickets"] if item["id"] == "T-0001")
        self.assertNotIn("changed_files", ticket)
        self.assertNotIn("change_stat", ticket)

    def test_report_without_compare_url_says_so(self) -> None:
        store = TicketStore(self.db, self.config)
        store.set_branch("T-0001", "ticket/t-0001", "")
        store.attach_thread("T-0001", "mcp:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        store.close()
        _, raw = self.request("GET", "/api/report/T-0001?format=json")
        sections = {section["id"]: section for section in json.loads(raw)["sections"]}
        self.assertIn("no compare URL was recorded", sections["deliverables"]["html"])

    def test_release_change_set_is_idempotent(self) -> None:
        store = TicketStore(self.db, self.config)
        store.set_release_changes("T-0001", "abc", [{"status": "M", "path": "src/app.py"}], "1 file")
        first = [event for event in store.events("T-0001") if event["kind"] == "changes"]
        store.set_release_changes("T-0001", "abc", [{"status": "M", "path": "src/app.py"}], "1 file")
        second = [event for event in store.events("T-0001") if event["kind"] == "changes"]
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        store.close()

    def test_report_result_and_deliverables_are_rendered_and_linked(self) -> None:
        store = TicketStore(self.db, self.config)
        store.record_event("T-0001", "edited", "first line\n## forged section")
        store.record_dev_outcomes("T-0001", [
            {"run_id": "run-1", "ordinal": 1, "text": "## Ringkasan\n\nv5 recommendation"},
            {"run_id": "run-2", "ordinal": 2, "text": "review fix <script>alert(1)</script>"},
        ])
        store.set_release_changes(
            "T-0001", "abc123",
            [{"status": "A", "path": "docs/V5.md"}, {"status": "M", "path": "src/app.py"}],
            "2 files changed, 10 insertions(+)",
        )
        store.set_branch(
            "T-0001", "ticket/t-0001-v5",
            "https://github.com/owner/repo/compare/main...ticket/t-0001-v5?expand=1",
        )
        markdown = store.report("T-0001")
        store.close()
        response, raw = self.request("GET", "/api/report/T-0001?format=json")
        self.assertEqual(response.status, 200, raw)
        sections = {section["id"]: section for section in json.loads(raw)["sections"]}
        self.assertEqual(
            list(sections),
            ["summary", "test", "result", "deliverables", "evidence", "history"],
        )
        self.assertIn("v5 recommendation", sections["result"]["html"])
        self.assertIn("<h5>Ringkasan</h5>", sections["result"]["html"])
        self.assertNotIn("<h2>Ringkasan", sections["result"]["html"])
        self.assertIn("##### Ringkasan", markdown)
        self.assertNotIn("\n## forged section", markdown)
        self.assertIn("first line / ## forged section", markdown)
        self.assertIn("review fix", sections["result"]["html"])
        self.assertIn("Run 1", sections["result"]["html"])
        self.assertIn("Run 2", sections["result"]["html"])
        self.assertNotIn("run:thread", sections["result"]["html"])
        self.assertNotIn("<script>alert(1)</script>", sections["result"]["html"])
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", sections["result"]["html"])
        self.assertIn("docs/V5.md", sections["deliverables"]["html"])
        self.assertIn("src/app.py", sections["deliverables"]["html"])
        self.assertIn("href=", sections["deliverables"]["html"])
        self.assertIn("ticket/t-0001-v5", sections["summary"]["html"])
        self.assertIn("Compare / PR", sections["summary"]["html"])
        self.assertIn("2 files changed", sections["summary"]["html"])

    def test_outcome_fenced_heading_is_not_demoted(self) -> None:
        store = TicketStore(self.db, self.config)
        store.record_dev_outcomes("T-0001", [
            {"run_id": "run-1", "ordinal": 1,
             "text": "```bash\n# install deps\n```\n\n## Ringkasan"},
        ])
        markdown = store.report("T-0001")
        store.close()
        self.assertIn("# install deps", markdown)
        self.assertNotIn("### install deps", markdown)
        self.assertIn("##### Ringkasan", markdown)
        response, raw = self.request("GET", "/api/report/T-0001?format=json")
        self.assertEqual(response.status, 200, raw)
        result = {section["id"]: section for section in json.loads(raw)["sections"]}["result"]
        self.assertIn("# install deps", result["html"])
        self.assertNotIn("<h3>install deps</h3>", result["html"])

    def test_report_outcomes_have_a_total_cap(self) -> None:
        store = TicketStore(self.db, self.config)
        store.record_dev_outcomes("T-0001", [
            {"run_id": f"r{i}", "ordinal": i, "text": "x" * 20000} for i in range(1, 6)
        ])
        outcomes = store.report_outcomes("T-0001")
        self.assertLessEqual(sum(len(row["text"]) for row in outcomes), 64000)
        self.assertEqual(outcomes[-1]["run_id"], "(omitted runs)")
        markdown = store.report("T-0001")
        self.assertNotIn("### Run 1000000000", markdown)
        self.assertIn("_…", markdown)
        self.assertTrue(any("truncated" in row["text"] or "omitted" in row["text"] for row in outcomes))
        store.close()

    def test_report_without_outcomes_has_explicit_empty_states(self) -> None:
        _, raw = self.request("GET", "/api/report/T-0001?format=json")
        sections = {section["id"]: section for section in json.loads(raw)["sections"]}
        self.assertIn("No dev-run outcome was captured", sections["result"]["html"])
        self.assertIn("No release change set was recorded", sections["deliverables"]["html"])
        markdown = TicketStore(self.db, self.config).report("T-0001")
        self.assertIn("## Result", markdown)
        self.assertIn("No dev-run outcome was captured", markdown)
        self.assertIn("## Deliverables", markdown)
        self.assertIn("No release change set was recorded", markdown)

    def test_the_report_is_available_as_named_sections(self) -> None:
        response, raw = self.request("GET", "/api/report/T-0001?format=json")
        self.assertEqual(response.status, 200, raw)
        sections = json.loads(raw)["sections"]
        self.assertEqual([section["id"] for section in sections][0], "summary")
        self.assertIn("history", [section["id"] for section in sections])
        for section in sections:
            self.assertTrue(section["title"])
            self.assertTrue(section["lead"])

    def test_tickets_carry_a_live_state_per_thread(self) -> None:
        con = sqlite3.connect(self.db)
        con.execute("update tickets set thread_id='th-1' where id='T-0002'")
        con.commit(); con.close()
        con = sqlite3.connect(self.t3_db)
        con.execute("insert into orchestration_v2_projection_runs values ('r2','th-1',2,'running')")
        con.execute(
            "insert into orchestration_v2_projection_turn_items values"
            " ('t1','th-1',1,'command_execution','running','2026-11-28T09:09:51Z','{}')"
        )
        con.commit(); con.close()
        _, raw = self.request("GET", "/api/tickets")
        ticket = next(item for item in json.loads(raw)["tickets"] if item["id"] == "T-0002")
        self.assertEqual(ticket["thread_state"]["status"], "running")
        self.assertEqual(ticket["thread_state"]["last_type"], "command_execution")

    def test_the_board_has_report_tabs_and_a_list_view(self) -> None:
        _, raw = self.request("GET", "/")
        for needle in ('id="report-tabs"', 'id="list-view"', 'id="view-toggle"',
                       "renderReportTabs", "renderList"):
            self.assertIn(needle, raw)

    def test_the_board_focus_shell_states_and_card_actions(self) -> None:
        _, raw = self.request("GET", "/")
        for marker in (
            'class="top-wrap"', 'id="board-toolbar"', 'id="toggle-backlog"', 'id="toggle-done"',
            'id="q-clear"', 'id="result-count"', 'id="gate-rail"', 'id="board-scroll"',
            'id="board-status"', 'id="load-error"', 'id="retry-load"', 'id="empty-state"',
            'id="empty-new-ticket"', 'id="no-match"', 'id="clear-filters"', 'id="blocked-alert"',
            'id="hidden-match-hint"', 'id="no-match-title"', 'id="no-match-text"',
            'id="active-empty"', 'id="active-empty-text"', 'id="active-empty-backlog"',
            'id="active-empty-done"', 'id="active-empty-new"',
            'aria-label="Show parked or finished columns"', 'aria-controls="shelf-band-backlog"',
            'aria-controls="shelf-band-done"', 'aria-expanded="false"', 'id="shelf-band-backlog"',
            'id="shelf-band-done"', 'id="shelf-grid-backlog"', 'id="shelf-grid-done"',
            'id="dlg-next-step"', 'id="next-step-run"', 'id="next-step-confirm-input"',
            'openNextStepDialog', 'runNextStep',
            "const ACTIVE_STATUSES", "function writeBoardUrl", "function renderGateRail",
            "function renderBoard", "function renderHiddenHint", "card-title-btn", "more-button",
        ):
            self.assertIn(marker, raw)
        # The legend copy moved into the dialog so the board itself stays quiet.
        self.assertIn('class="hint board-note"', raw)

    def test_findings_are_rendered_but_escaped(self) -> None:
        store = TicketStore(self.db, self.config)
        store.attach_verifier("T-0001", "rev-1", "run-1", "pi", "m", "base")
        store.record_verdict("T-0001", "REJECT", "**Wrong**\n\n- `app.py:1` fails\n- <script>x</script>")
        store.close()
        _, raw = self.request("GET", "/api/report/T-0001?format=json")
        review = next(section for section in json.loads(raw)["sections"] if section["id"] == "review")
        self.assertIn("<strong>Wrong</strong>", review["html"])
        self.assertIn("<li><code>app.py:1</code> fails</li>", review["html"])
        self.assertNotIn("**Wrong**", review["html"])
        self.assertIn("&lt;script&gt;", review["html"])

    def test_an_answer_resumes_a_blocked_ticket(self) -> None:
        os.environ["T3_ARGS_FILE"] = str(self.args_file)
        con = sqlite3.connect(self.db)
        con.execute("update tickets set status='blocked', thread_id='th-1' where id='T-0001'")
        con.commit(); con.close()
        response, raw = self.request(
            "POST", "/api/tickets/T-0001/answer", {"thread": "implementation", "text": "use PostgreSQL"},
            token="secret",
        )
        self.assertEqual(response.status, 200, raw)
        ticket = json.loads(raw)["ticket"]
        self.assertEqual(ticket["status"], "in-progress")
        events = TicketStore(self.db, self.config).events("T-0001")
        answered = next(event for event in events if event["kind"] == "answered")
        self.assertIn("use PostgreSQL", answered["detail"])
        self.assertIn("th-1", self.args_file.read_text() or "")

    def test_an_answer_refuses_a_dirty_blocked_workspace_and_records_start_sha_when_clean(self) -> None:
        os.environ["T3_ARGS_FILE"] = str(self.args_file)
        repo = self.tmp / "answer-repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        con = sqlite3.connect(self.t3_db)
        con.execute("update projection_projects set workspace_root=? where title='t3-workflow'", (str(repo),))
        con.commit(); con.close()
        con = sqlite3.connect(self.db)
        con.execute("update tickets set status='blocked', thread_id='th-1' where id='T-0001'")
        con.commit(); con.close()
        (repo / "dirty.txt").write_text("unowned\n")
        response, raw = self.request(
            "POST", "/api/tickets/T-0001/answer",
            {"thread": "implementation", "text": "use PostgreSQL"}, token="secret",
        )
        self.assertEqual(response.status, 409, raw)
        self.assertIn("workspace dirty", raw)
        store = TicketStore(self.db, self.config)
        self.assertEqual(store.get("T-0001")["status"], "blocked")
        self.assertNotIn("answered", [event["kind"] for event in store.events("T-0001")])
        store.close()
        (repo / "dirty.txt").unlink()
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "base"], cwd=repo, check=True)
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
        response, raw = self.request(
            "POST", "/api/tickets/T-0001/answer",
            {"thread": "implementation", "text": "use PostgreSQL"}, token="secret",
        )
        self.assertEqual(response.status, 200, raw)
        store = TicketStore(self.db, self.config)
        self.assertEqual(store.get("T-0001")["start_sha"], head)
        store.close()

    def test_list_tickets(self) -> None:
        response, raw = self.request("GET", "/api/tickets")
        self.assertEqual(response.status, 200)
        data = json.loads(raw)
        self.assertEqual(len(data["tickets"]), 2)
        self.assertIn("transitions", data)
        self.assertEqual(data["profiles"], ["fast"])

    def test_move_allowed_without_token_is_rejected(self) -> None:
        response, _ = self.request("POST", "/api/tickets/T-0001/move", {"status": "ready"})
        self.assertEqual(response.status, 401)

    def test_move_allowed_with_token(self) -> None:
        response, raw = self.request("POST", "/api/tickets/T-0001/move", {"status": "ready"}, token="secret")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw)["ticket"]["status"], "ready")

    def test_move_invalid_transition_is_rejected(self) -> None:
        response, raw = self.request("POST", "/api/tickets/T-0002/move", {"status": "done"}, token="secret")
        self.assertEqual(response.status, 409)
        self.assertIn("not allowed", json.loads(raw)["error"])

    def test_force_move_is_allowed_and_recorded(self) -> None:
        response, raw = self.request(
            "POST", "/api/tickets/T-0002/move", {"status": "done", "force": True}, token="secret"
        )
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw)["ticket"]["status"], "done")
        store = TicketStore(self.db, self.config)
        kinds = [event["kind"] for event in store.events("T-0002")]
        store.close()
        self.assertIn("forced", kinds)

    def test_an_oversized_json_body_is_refused_without_being_read(self) -> None:
        # The length is advertised but no body is sent: a 413 must arrive without the server
        # waiting for (or allocating) a megabyte of JSON.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(
            "POST", "/api/tickets/T-0001/move", body=None,
            headers={
                "X-Board-Token": "secret",
                "Content-Type": "application/json",
                "Content-Length": str(board.Handler.max_json_bytes + 1),
            },
        )
        response = conn.getresponse()
        raw = response.read().decode()
        conn.close()
        self.assertEqual(response.status, 413, raw)
        self.assertIn("larger", json.loads(raw)["error"])
        _, tickets_raw = self.request("GET", "/api/tickets")
        statuses = {ticket["id"]: ticket["status"] for ticket in json.loads(tickets_raw)["tickets"]}
        self.assertEqual(statuses["T-0001"], "backlog")

    def test_a_body_without_a_usable_content_length_is_rejected(self) -> None:
        cases = {"missing": {}, "negative": {"Content-Length": "-1"},
                 "not an integer": {"Content-Length": "lots"}}
        for label, headers in cases.items():
            with self.subTest(label):
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                conn.putrequest("POST", "/api/tickets/T-0001/move", skip_accept_encoding=True)
                conn.putheader("X-Board-Token", "secret")
                for key, value in headers.items():
                    conn.putheader(key, value)
                conn.endheaders()
                response = conn.getresponse()
                raw = response.read().decode()
                conn.close()
                self.assertEqual(response.status, 400, f"{label}: {raw}")

    def test_a_body_that_is_not_utf8_json_is_rejected(self) -> None:
        cases = {"invalid json": b"{not json", "invalid utf-8": b'{"text": "\xff"}',
                 "not an object": b"[1, 2]"}
        for label, body in cases.items():
            with self.subTest(label):
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                conn.request("POST", "/api/tickets/T-0001/move", body=body,
                             headers={"X-Board-Token": "secret", "Content-Type": "application/json"})
                response = conn.getresponse()
                raw = response.read().decode()
                conn.close()
                self.assertEqual(response.status, 400, f"{label}: {raw}")

    def test_an_empty_body_is_still_an_empty_payload(self) -> None:
        # Content-Length: 0 keeps the historical {} payload; the delete route's own message
        # proves the body was parsed rather than rejected.
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/tickets/T-0001/delete", body=b"",
                     headers={"X-Board-Token": "secret", "Content-Type": "application/json"})
        response = conn.getresponse()
        raw = response.read().decode()
        conn.close()
        self.assertEqual(response.status, 400, raw)
        self.assertIn("confirm", json.loads(raw)["error"])

    def test_a_second_watcher_run_is_refused_while_one_is_active(self) -> None:
        self.assertEqual(board.Handler.timeout, 30)
        board.Handler.watcher_lock.acquire()
        try:
            response, raw = self.request("POST", "/api/watcher/run", {}, token="secret")
            self.assertEqual(response.status, 409, raw)
            self.assertIn("already", json.loads(raw)["error"])
        finally:
            board.Handler.watcher_lock.release()
        # A released lock leaves ordinary answer routes working; the fake CLI answers.
        con = sqlite3.connect(self.db)
        con.execute("update tickets set status='blocked', thread_id='th-1' where id='T-0001'")
        con.commit()
        con.close()
        os.environ["T3_ARGS_FILE"] = str(self.args_file)
        response, raw = self.request(
            "POST", "/api/tickets/T-0001/answer",
            {"thread": "implementation", "text": "use PostgreSQL"}, token="secret",
        )
        self.assertEqual(response.status, 200, raw)

    def test_the_watcher_lock_is_held_during_a_run_and_released_after(self) -> None:
        observed = {}

        def fake_run(*args, **kwargs):
            acquired = board.Handler.watcher_lock.acquire(blocking=False)
            observed["held"] = not acquired
            if acquired:
                board.Handler.watcher_lock.release()
            return subprocess.CompletedProcess(args[0], 0, stdout="ok\n", stderr="")

        original = board.subprocess.run
        board.subprocess.run = fake_run
        try:
            response, raw = self.request("POST", "/api/watcher/run", {}, token="secret")
        finally:
            board.subprocess.run = original
        self.assertEqual(response.status, 200, raw)
        self.assertTrue(observed.get("held"), "the lock must be held while the watcher runs")
        free = board.Handler.watcher_lock.acquire(blocking=False)
        self.assertTrue(free, "the lock must be released when the run finishes")
        if free:
            board.Handler.watcher_lock.release()

    def test_report_endpoint_returns_markdown(self) -> None:
        response, raw = self.request("GET", "/api/report/T-0001")
        self.assertEqual(response.status, 200)
        self.assertIn("text/markdown", response.getheader("Content-Type"))
        self.assertIn("# T-0001", raw)
        self.assertIn("## History", raw)

    def test_report_unknown_ticket_is_404(self) -> None:
        response, _ = self.request("GET", "/api/report/T-9999")
        self.assertEqual(response.status, 404)

    def test_tickets_include_pending_approvals(self) -> None:
        store = TicketStore(self.db, self.config)
        approval = store.request_approval("T-0001", "mulai?")
        store.close()
        response, raw = self.request("GET", "/api/tickets")
        data = json.loads(raw)
        self.assertEqual(data["approvalCount"], 1)
        self.assertEqual(data["approvals"][0]["approval_id"], approval["approval_id"])

    def test_decide_approval_requires_token(self) -> None:
        store = TicketStore(self.db, self.config)
        approval = store.request_approval("T-0001", "mulai?")
        store.close()
        response, _ = self.request("POST", f"/api/approvals/{approval['approval_id']}/decide", {"approved": True})
        self.assertEqual(response.status, 401)

    def test_decide_approval_then_second_attempt_conflicts(self) -> None:
        store = TicketStore(self.db, self.config)
        approval = store.request_approval("T-0001", "mulai?")
        store.close()
        path = f"/api/approvals/{approval['approval_id']}/decide"
        first, _ = self.request("POST", path, {"approved": True}, token="secret")
        self.assertEqual(first.status, 200)
        second, raw = self.request("POST", path, {"approved": False}, token="secret")
        self.assertEqual(second.status, 409)
        self.assertIn("already", json.loads(raw)["error"])

    def test_healthz_reports_ticket_count(self) -> None:
        response, raw = self.request("GET", "/healthz")
        self.assertEqual(response.status, 200)
        data = json.loads(raw)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["tickets"], 2)

    def test_healthz_reports_ages_and_pending_approvals_without_paths(self) -> None:
        store = TicketStore(self.db, self.config)
        store.request_approval("T-0001", "start?")
        store.close()
        self.write_heartbeat(90)
        self.write_backup(600)
        response, raw = self.request("GET", "/healthz")
        self.assertEqual(response.status, 200)
        data = json.loads(raw)
        self.assertAlmostEqual(data["heartbeat_age_seconds"], 90, delta=2)
        self.assertEqual(data["pending_approvals"], 1)
        self.assertAlmostEqual(data["last_backup_age_seconds"], 600, delta=2)
        # The tailnet can read this route: it carries aggregate numbers, not locations.
        self.assertNotIn(str(self.tmp), raw)
        self.assertNotIn("watcher.json", raw)
        self.assertNotIn("tickets-2", raw)

    def test_healthz_reports_null_ages_without_a_heartbeat_or_backup(self) -> None:
        response, raw = self.request("GET", "/healthz")
        self.assertEqual(response.status, 200)
        data = json.loads(raw)
        self.assertIsNone(data["heartbeat_age_seconds"])
        self.assertEqual(data["pending_approvals"], 0)
        self.assertIsNone(data["last_backup_age_seconds"])

    def test_healthz_reports_a_stale_heartbeat(self) -> None:
        self.write_heartbeat(3600, interval=60, status="checking")
        response, raw = self.request("GET", "/healthz")
        self.assertEqual(response.status, 200)
        self.assertGreaterEqual(json.loads(raw)["heartbeat_age_seconds"], 3595)
        _, raw = self.request("GET", "/api/tickets")
        self.assertTrue(json.loads(raw)["watcher"]["stale"])

    def test_heartbeat_with_a_naive_timestamp_is_read_as_utc(self) -> None:
        at = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        at -= datetime.timedelta(seconds=30)
        Path(self.db).with_name("watcher.json").write_text(json.dumps({
            "at": at.isoformat(), "interval": 60, "status": "ok",
        }))
        response, raw = self.request("GET", "/healthz")
        self.assertEqual(response.status, 200)
        self.assertAlmostEqual(json.loads(raw)["heartbeat_age_seconds"], 30, delta=2)

    def test_healthz_post_returns_the_same_payload_as_get(self) -> None:
        store = TicketStore(self.db, self.config)
        store.request_approval("T-0001", "start?")
        store.close()
        self.write_heartbeat(120)
        self.write_backup(600)
        _, get_raw = self.request("GET", "/healthz")
        response, post_raw = self.request("POST", "/healthz")
        self.assertEqual(response.status, 200)
        get_data, post_data = json.loads(get_raw), json.loads(post_raw)
        self.assertEqual(sorted(get_data), sorted(post_data))
        for key in ("status", "tickets", "summary", "pending_approvals"):
            self.assertEqual(get_data[key], post_data[key], key)
        for key in ("heartbeat_age_seconds", "last_backup_age_seconds"):
            self.assertAlmostEqual(get_data[key], post_data[key], delta=2, msg=key)
        self.assertNotIn(str(self.tmp), post_raw)

    def test_malformed_heartbeat_interval_does_not_break_health_or_metrics(self) -> None:
        at = datetime.datetime.now(datetime.timezone.utc).isoformat()
        for interval in ("every-minute", float("inf")):
            with self.subTest(interval=repr(interval)):
                Path(self.db).with_name("watcher.json").write_text(json.dumps({
                    "at": at, "interval": interval, "status": "ok",
                }))
                response, raw = self.request("GET", "/healthz")
                self.assertEqual(response.status, 200)
                self.assertIsNone(json.loads(raw)["heartbeat_age_seconds"])
                response, raw = self.request("GET", "/metrics")
                self.assertEqual(response.status, 200)
                self.assertNotIn("t3_board_heartbeat_age_seconds", self.metric_samples(raw))

    def test_health_and_metrics_publish_one_shared_snapshot(self) -> None:
        """Both routes render one aggregate read, so their numbers cannot drift apart."""
        store = TicketStore(self.db, self.config)
        store.request_approval("T-0001", "start?")
        store.close()
        self.write_heartbeat(45)
        self.write_backup(300)
        calls = []
        original = board.board_snapshot

        def spy(store, store_path, backup_dir):
            calls.append(store_path)
            return original(store, store_path, backup_dir)

        board.board_snapshot = spy
        try:
            health_response, health_raw = self.request("GET", "/healthz")
            _, metrics_raw = self.request("GET", "/metrics")
        finally:
            board.board_snapshot = original
        self.assertEqual(len(calls), 2, "one snapshot per endpoint")
        # Neither route is HTML, so neither may acquire a nonce on the way.
        self.assertNotIn("nonce-", health_response.headers.get("Content-Security-Policy", ""))
        health = json.loads(health_raw)
        samples = self.metric_samples(metrics_raw)
        per_status = {key: value for key, value in samples.items()
                     if key.startswith("t3_board_tickets{")}
        self.assertEqual(int(sum(per_status.values())), health["tickets"])
        for status, count in health["summary"].items():
            self.assertEqual(int(per_status[f't3_board_tickets{{status="{status}"}}']), int(count))
        self.assertEqual(samples["t3_board_pending_approvals"], health["pending_approvals"])
        self.assertAlmostEqual(samples["t3_board_heartbeat_age_seconds"],
                               health["heartbeat_age_seconds"], delta=2)
        self.assertAlmostEqual(samples["t3_board_last_backup_age_seconds"],
                               health["last_backup_age_seconds"], delta=2)

    def test_metrics_export_aggregates_as_prometheus_text(self) -> None:
        self.write_heartbeat(120)
        self.write_backup(900)
        response, raw = self.request("GET", "/metrics")
        self.assertEqual(response.status, 200)
        self.assertTrue(
            response.headers.get("Content-Type", "").startswith("text/plain; version=0.0.4"),
            response.headers.get("Content-Type"),
        )
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertIn("# TYPE t3_board_tickets gauge", raw)
        samples = self.metric_samples(raw)
        self.assertEqual(samples['t3_board_tickets{status="backlog"}'], 1)
        self.assertEqual(samples['t3_board_tickets{status="ready"}'], 1)
        for status in ("in-progress", "testing", "review", "done", "blocked"):
            self.assertEqual(samples[f't3_board_tickets{{status="{status}"}}'], 0)
        self.assertAlmostEqual(samples["t3_board_heartbeat_age_seconds"], 120, delta=2)
        self.assertEqual(samples["t3_board_pending_approvals"], 0)
        self.assertAlmostEqual(samples["t3_board_last_backup_age_seconds"], 900, delta=2)
        self.assertGreaterEqual(samples["t3_board_uptime_seconds"], 0)
        self.assertNotIn(str(self.tmp), raw)

    def test_metrics_export_risk_gate_events_and_manual_false_accept(self) -> None:
        store = TicketStore(self.db, self.config)
        store.set_verification_result("T-0001", "BLOCKED", "fixture missing")
        store.record_verdict("T-0001", "ACCEPT", "ok")
        store.set_eval_result("T-0001", "PASS", "eval.json")
        store.record_false_accept("T-0001", "escaped defect")
        store.record_event("T-0001", "metrics", "wall_seconds=42 dev_attempts=2 eval=PASS")
        store.set_auto_merge("T-0001", "requested", "queued")
        store.close()
        response, raw = self.request("GET", "/metrics")
        self.assertEqual(response.status, 200)
        samples = self.metric_samples(raw)
        self.assertEqual(samples['t3_workflow_eval_results{result="PASS"}'], 1)
        self.assertEqual(samples['t3_workflow_auto_merge{status="requested"}'], 1)
        self.assertEqual(samples["t3_workflow_false_accept_total"], 1)
        self.assertEqual(samples["t3_workflow_wall_seconds_total"], 42)
        self.assertEqual(samples['t3_workflow_reviewer_verdicts{verdict="ACCEPT"}'], 1)
        self.assertIn("t3_workflow_retries_total", samples)
        self.assertGreaterEqual(samples['t3_workflow_events_total{kind="eval"}'], 1)
        self.assertNotIn("fixture missing", raw)

    def test_metrics_omit_ages_without_a_heartbeat_or_backup(self) -> None:
        response, raw = self.request("GET", "/metrics")
        self.assertEqual(response.status, 200)
        samples = self.metric_samples(raw)
        self.assertNotIn("t3_board_heartbeat_age_seconds", samples)
        self.assertNotIn("t3_board_last_backup_age_seconds", samples)
        self.assertEqual(samples["t3_board_pending_approvals"], 0)
        self.assertIn("t3_board_uptime_seconds", samples)

    def test_metrics_ignore_backup_names_that_do_not_carry_a_stamp(self) -> None:
        backups = Path(os.environ["T3_BACKUPS_DIR"])
        backups.mkdir(parents=True, exist_ok=True)
        (backups / "tickets-latest.sqlite").write_bytes(b"")
        (backups / "reports-20260101-000000").mkdir()
        response, raw = self.request("GET", "/metrics")
        self.assertEqual(response.status, 200)
        self.assertNotIn("t3_board_last_backup_age_seconds", self.metric_samples(raw))

    def test_lists_t3_projects_and_threads(self) -> None:
        response, raw = self.request("GET", "/api/projects")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw)["projects"][0]["title"], "t3-workflow")
        response, raw = self.request("GET", "/api/threads")
        data = json.loads(raw)
        self.assertEqual(data["threads"][0]["thread_id"], "th-1")
        self.assertEqual(data["threads"][0]["status"], "completed")

    def test_create_ticket_from_board(self) -> None:
        body = {"title": "from the board", "project": "t3-workflow", "profile": "fast", "priority": 2}
        response, raw = self.request("POST", "/api/tickets", body, token="secret")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(raw)["ticket"]["title"], "from the board")
        response, _ = self.request("POST", "/api/tickets", {"title": "x", "project": "p"})
        self.assertEqual(response.status, 401)

    def test_create_ticket_rejects_unknown_profile(self) -> None:
        body = {"title": "x", "project": "t3-workflow", "profile": "no-such-profile"}
        response, raw = self.request("POST", "/api/tickets", body, token="secret")
        self.assertEqual(response.status, 409)
        self.assertIn("profile", json.loads(raw)["error"])

    def test_adopt_existing_thread(self) -> None:
        body = {"title": "Thread lama", "project": "t3-workflow", "profile": "fast"}
        response, raw = self.request("POST", "/api/threads/th-1/adopt", body, token="secret")
        self.assertEqual(response.status, 200)
        ticket = json.loads(raw)["ticket"]
        self.assertEqual(ticket["thread_id"], "th-1")
        self.assertEqual(ticket["status"], "ready")  # the watcher continues this thread

    def test_create_ticket_accepts_body_and_attachment(self) -> None:
        body = {
            "title": "with attachment", "project": "t3-workflow", "profile": "fast",
            "body": "long context", "attachment_path": "/tmp/spec.pdf",
        }
        response, raw = self.request("POST", "/api/tickets", body, token="secret")
        self.assertEqual(response.status, 200)
        ticket = json.loads(raw)["ticket"]
        self.assertEqual(ticket["body"], "long context")
        self.assertEqual(ticket["attachment_path"], "/tmp/spec.pdf")
        self.assertEqual(ticket["attachments"], ["/tmp/spec.pdf"])

    def test_attachments_report_whether_they_can_be_opened(self) -> None:
        directory = self.tmp / "attachments"
        os.environ["T3_ATTACHMENTS_DIR"] = str(directory)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/attachments", body=b"stored",
                     headers={"X-Board-Token": "secret", "X-Filename": "stored.txt"})
        response = conn.getresponse(); uploaded = json.loads(response.read().decode()); conn.close()
        body = {
            "title": "openable", "project": "t3-workflow", "profile": "fast",
            "attachments": [uploaded["path"], "/tmp/manual.pdf"],
        }
        response, raw = self.request("POST", "/api/tickets", body, token="secret")
        ticket = json.loads(raw)["ticket"]
        _, raw = self.request("GET", "/api/tickets")
        row = next(item for item in json.loads(raw)["tickets"] if item["id"] == ticket["id"])
        self.assertEqual(row["attachments_openable"], {uploaded["path"]: True, "/tmp/manual.pdf": False})

    def test_multiple_attachments_persist_and_can_be_removed(self) -> None:
        body = {
            "title": "with PRDs", "project": "t3-workflow", "profile": "fast",
            "attachments": ["/tmp/a.pdf", "/tmp/b.md"],
        }
        response, raw = self.request("POST", "/api/tickets", body, token="secret")
        self.assertEqual(response.status, 200, raw)
        ticket = json.loads(raw)["ticket"]
        self.assertEqual(ticket["attachments"], ["/tmp/a.pdf", "/tmp/b.md"])
        response, raw = self.request(
            "POST", f"/api/tickets/{ticket['id']}/edit",
            {"attachments": ["/tmp/b.md"]}, token="secret",
        )
        self.assertEqual(response.status, 200, raw)
        self.assertEqual(json.loads(raw)["ticket"]["attachments"], ["/tmp/b.md"])

    def test_catalog_lists_providers_with_models(self) -> None:
        response, raw = self.request("GET", "/api/catalog")
        self.assertEqual(response.status, 200)
        data = json.loads(raw)
        ids = {p["instanceId"]: p for p in data["providers"]}
        self.assertTrue(ids["pi"]["enabled"])
        self.assertFalse(ids["claudeAgent"]["enabled"])
        self.assertEqual(len(ids["pi"]["models"]), 2)
        self.assertEqual([p["name"] for p in data["presets"]], ["fast"])

    def test_create_ticket_with_explicit_harness_and_model(self) -> None:
        body = {"title": "choose model", "project": "t3-workflow",
                "provider": "pi", "model": "opencode-go/qwen3.8-max"}
        response, raw = self.request("POST", "/api/tickets", body, token="secret")
        self.assertEqual(response.status, 200)
        ticket = json.loads(raw)["ticket"]
        self.assertEqual(ticket["provider"], "pi")
        self.assertEqual(ticket["model"], "opencode-go/qwen3.8-max")

    def test_create_ticket_rejects_disabled_provider_and_unknown_model(self) -> None:
        for provider, model in (("claudeAgent", "claude-opus-5-5"), ("pi", "no-such-model"), ("pi", "")):
            with self.subTest(provider=provider, model=model):
                body = {"title": "x", "project": "t3-workflow", "provider": provider, "model": model}
                response, raw = self.request("POST", "/api/tickets", body, token="secret")
                self.assertEqual(response.status, 409)
                self.assertIn("error", json.loads(raw))

    def test_tickets_expose_profile_details(self) -> None:
        response, raw = self.request("GET", "/api/tickets")
        details = json.loads(raw)["profileDetails"]
        self.assertEqual(details[0]["name"], "fast")
        self.assertEqual(details[0]["provider"], "pi")

    def test_register_project_validates_path(self) -> None:
        response, raw = self.request(
            "POST", "/api/projects", {"title": "new", "path": "/not/here"}, token="secret"
        )
        self.assertEqual(response.status, 400)
        self.assertIn("path", json.loads(raw)["error"])

    def _make_next_step_repo(self, *, stacked: bool = False) -> tuple[str, str]:
        repo = self.tmp / "next-step-repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
        remote = self.tmp / "next-step-remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        subprocess.run(["git", "remote", "add", "origin", str(remote)], cwd=repo, check=True)
        (repo / "app.py").write_text("print('one')\n")
        subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", "base"], cwd=repo, check=True)
        base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
        subprocess.run(["git", "push", "-qu", "origin", "main"], cwd=repo, check=True)
        subprocess.run(["git", "checkout", "-qb", "ticket/t-0003-stacked", "main"], cwd=repo, check=True)
        for index in range(2 if stacked else 1):
            (repo / "work.py").write_text(f"value = {index}\n")
            subprocess.run(["git", "add", "work.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", f"work {index}"], cwd=repo, check=True)
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
        subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        store = TicketStore(self.db, self.config)
        ticket = store.add("Next step API", str(repo), model_profile="fast", test_cmd="true", status="done")
        store.set_branch(ticket["id"], "ticket/t-0003-stacked")
        store.set_release_changes(ticket["id"], sha, [{"status": "M", "path": "work.py"}], "1 file changed")
        store.close()
        return ticket["id"], base

    def test_done_without_branch_exposes_all_unavailable_reasons(self) -> None:
        store = TicketStore(self.db, self.config)
        ticket = store.add("Legacy done", "t3-workflow", model_profile="fast", status="done")
        store.close()
        response, raw = self.request("GET", "/api/tickets")
        self.assertEqual(response.status, 200)
        row = next(item for item in json.loads(raw)["tickets"] if item["id"] == ticket["id"])
        self.assertFalse(row["next_step_available"])
        self.assertEqual(row["next_step"], None)
        self.assertIn("no recorded branch/commit_sha", row["next_step_reason"])

    def test_done_unavailable_reasons_cover_integrated_and_missing_remote(self) -> None:
        ticket_id, _base = self._make_next_step_repo(stacked=False)
        repo = self.tmp / "next-step-repo"
        subprocess.run(
            ["git", "merge", "--ff-only", "ticket/t-0003-stacked"], cwd=repo, check=True,
            capture_output=True, text=True,
        )
        response, raw = self.request("GET", "/api/tickets")
        self.assertEqual(response.status, 200)
        row = next(item for item in json.loads(raw)["tickets"] if item["id"] == ticket_id)
        self.assertFalse(row["next_step_available"])
        self.assertIn("already integrated", row["next_step_reason"])
        subprocess.run(["git", "remote", "remove", "origin"], cwd=repo, check=True)
        response, raw = self.request("GET", "/api/tickets")
        self.assertEqual(response.status, 200)
        row = next(item for item in json.loads(raw)["tickets"] if item["id"] == ticket_id)
        self.assertFalse(row["next_step_available"])
        self.assertIn("has no remote 'origin'", row["next_step_reason"])

    def test_force_move_from_done_is_recorded_as_forced_event(self) -> None:
        store = TicketStore(self.db, self.config)
        ticket = store.add("Done override", "t3-workflow", model_profile="fast", status="done")
        store.close()
        response, raw = self.request(
            "POST", f"/api/tickets/{ticket['id']}/move",
            {"status": "ready", "force": True}, token="secret",
        )
        self.assertEqual(response.status, 200, raw)
        self.assertEqual(json.loads(raw)["ticket"]["status"], "ready")
        store = TicketStore(self.db, self.config)
        kinds = [event["kind"] for event in store.events(ticket["id"])]
        store.close()
        self.assertIn("forced", kinds)

    def test_public_next_step_reason_redacts_paths_and_dirty_filenames(self) -> None:
        repo = self.tmp / "dirty-repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
        (repo / "base.txt").write_text("base\n")
        subprocess.run(["git", "add", "base.txt"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
        (repo / "private-draft.txt").write_text("dirty\n")
        missing = self.tmp / "missing-project-dir"
        store = TicketStore(self.db, self.config)
        dirty_ticket = store.add("Dirty done", str(repo), model_profile="fast", status="done")
        store.set_branch(dirty_ticket["id"], "ticket/dirty")
        store.set_release_changes(dirty_ticket["id"], "a" * 40, [{"status": "A", "path": "x"}], "1 file")
        missing_ticket = store.add("Missing done", str(missing), model_profile="fast", status="done")
        store.set_branch(missing_ticket["id"], "ticket/missing")
        store.set_release_changes(missing_ticket["id"], "b" * 40, [{"status": "A", "path": "x"}], "1 file")
        store.close()
        response, raw = self.request("GET", "/api/tickets")
        self.assertEqual(response.status, 200)
        rows = {item["id"]: item for item in json.loads(raw)["tickets"]}
        dirty_reason = rows[dirty_ticket["id"]]["next_step_reason"]
        self.assertIn("workspace is dirty", dirty_reason)
        self.assertNotIn("private-draft.txt", dirty_reason)
        self.assertNotIn(str(repo), dirty_reason)
        missing_reason = rows[missing_ticket["id"]]["next_step_reason"]
        self.assertEqual(missing_reason, "project directory is missing")
        self.assertNotIn(str(missing), missing_reason)

    def test_completed_next_step_has_no_duplicate_unavailable_reason(self) -> None:
        store = TicketStore(self.db, self.config)
        ticket = store.add("Completed next step", "t3-workflow", model_profile="fast", status="done")
        step = store.create_next_step(
            ticket["id"], "reapply", base_branch="main", base_sha="b" * 40,
            source_branch="ticket/old", source_sha="s" * 40,
        )
        store.update_next_step(step["next_step_id"], state="done", followup_ticket_id="T-0099",
                               note="follow-up T-0099 created")
        store.close()
        response, raw = self.request("GET", "/api/tickets")
        self.assertEqual(response.status, 200)
        row = next(item for item in json.loads(raw)["tickets"] if item["id"] == ticket["id"])
        self.assertEqual(row["next_step"]["state"], "done")
        self.assertEqual(row["next_step"]["followup_ticket_id"], "T-0099")
        self.assertFalse(row["next_step_available"])
        self.assertEqual(row["next_step_reason"], "")

    def test_tickets_expose_approval_state_for_all_decisions(self) -> None:
        store = TicketStore(self.db, self.config)
        store.update("T-0002", requires_approval=True)
        store.update("T-0001", requires_approval=True)
        response, raw = self.request("GET", "/api/tickets")
        rows = {item["id"]: item for item in json.loads(raw)["tickets"]}
        self.assertEqual(rows["T-0002"]["approval_state"], "none")
        approval = store.request_approval("T-0002", "start?")
        response, raw = self.request("GET", "/api/tickets")
        rows = {item["id"]: item for item in json.loads(raw)["tickets"]}
        self.assertEqual(rows["T-0002"]["approval_state"], "pending")
        store.decide_approval(approval["approval_id"], True, "owner")
        rejected = store.request_approval("T-0001", "start?")
        store.decide_approval(rejected["approval_id"], False, "owner")
        response, raw = self.request("GET", "/api/tickets")
        rows = {item["id"]: item for item in json.loads(raw)["tickets"]}
        self.assertEqual(rows["T-0002"]["approval_state"], "approved")
        self.assertEqual(rows["T-0001"]["approval_state"], "rejected")
        store.close()

    def test_card_state_truth_markers_are_served(self) -> None:
        response, raw = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        for marker in (
            "outcome-line", "no thread recorded", "review: ", "verify: ",
            "Next step available:", "Next step unavailable:", "Next step · ",
            "host verification pending", "host verification PASS",
            "running repo-owned test command",
            "running auto-discovered test command (not auto-merge proof)",
            "Approval required before the watcher starts", "Approval approved",
            "approval_state", "Open final report", "Force move…",
            "Next step · ", "Report", "no thread recorded",
            "next step", "State</th>", "Next step</th>",
        ):
            self.assertIn(marker, raw, marker)

    def test_next_step_api_token_confirm_queue_and_payload(self) -> None:
        ticket_id, _base = self._make_next_step_repo(stacked=True)
        response, _ = self.request("GET", f"/api/tickets/{ticket_id}/next-steps")
        self.assertEqual(response.status, 401)
        response, _ = self.request("POST", f"/api/tickets/{ticket_id}/next-steps",
                                   {"kind": "reapply", "confirm": True})
        self.assertEqual(response.status, 401)
        response, raw = self.request("GET", f"/api/tickets/{ticket_id}/next-steps", token="secret")
        self.assertEqual(response.status, 200, raw)
        payload = json.loads(raw)
        self.assertEqual([item["kind"] for item in payload["candidates"]], ["reapply"])
        self.assertEqual(payload["active"], None)
        store = TicketStore(self.db, self.config)
        self.assertEqual(store.list_next_steps(ticket_id), [])
        store.close()
        response, raw = self.request("POST", f"/api/tickets/{ticket_id}/next-steps",
                                     {"kind": "reapply", "confirm": False}, token="secret")
        self.assertEqual(response.status, 400)
        response, raw = self.request("POST", f"/api/tickets/{ticket_id}/next-steps",
                                     {"kind": "reapply", "confirm": True}, token="secret")
        self.assertEqual(response.status, 200, raw)
        queued = json.loads(raw)["next_step"]
        self.assertEqual(queued["state"], "queued")
        self.assertEqual(queued["kind"], "reapply")
        response, raw = self.request("POST", f"/api/tickets/{ticket_id}/next-steps",
                                     {"kind": "reapply", "confirm": True}, token="secret")
        self.assertEqual(response.status, 409)
        response, raw = self.request("GET", "/api/tickets")
        payload = json.loads(raw)
        ticket = next(item for item in payload["tickets"] if item["id"] == ticket_id)
        self.assertTrue(ticket["next_step_available"])
        self.assertEqual(ticket["next_step_kind"], "reapply")
        self.assertEqual(ticket["next_step"]["state"], "queued")
        self.assertEqual(ticket["next_step"]["kind"], "reapply")

    def test_next_step_unavailable_reason_is_exposed_without_action(self) -> None:
        ticket_id, _base = self._make_next_step_repo(stacked=False)
        response, raw = self.request("GET", "/api/tickets")
        self.assertEqual(response.status, 200)
        ticket = next(item for item in json.loads(raw)["tickets"] if item["id"] == ticket_id)
        self.assertFalse(ticket["next_step_available"])
        self.assertEqual(ticket["next_step_kind"], "")
        self.assertIn("directBasePush", ticket["next_step_reason"])
        response, raw = self.request("GET", f"/api/tickets/{ticket_id}/next-steps", token="secret")
        self.assertEqual(response.status, 200, raw)
        preview = json.loads(raw)
        self.assertEqual(preview["candidates"], [])
        self.assertIn("directBasePush", " ".join(preview["reasons"]))

    def test_next_step_integrate_api_requires_typed_confirmation(self) -> None:
        config = json.loads(self.config.read_text())
        config["nextStep"] = {"directBasePush": True}
        self.config.write_text(json.dumps(config))
        ticket_id, _base = self._make_next_step_repo(stacked=False)
        response, raw = self.request("GET", f"/api/tickets/{ticket_id}/next-steps", token="secret")
        self.assertEqual(response.status, 200, raw)
        candidate = json.loads(raw)["candidates"][0]
        self.assertEqual(candidate["kind"], "integrate")
        phrase = candidate["confirmation_phrase"]
        response, raw = self.request("POST", f"/api/tickets/{ticket_id}/next-steps",
                                     {"kind": "integrate", "confirm": True}, token="secret")
        self.assertEqual(response.status, 400)
        self.assertIn("confirmation", json.loads(raw)["error"])
        response, raw = self.request("POST", f"/api/tickets/{ticket_id}/next-steps",
                                     {"kind": "integrate", "confirm": True, "confirmation": "wrong"},
                                     token="secret")
        self.assertEqual(response.status, 400)
        response, raw = self.request("POST", f"/api/tickets/{ticket_id}/next-steps",
                                     {"kind": "integrate", "confirm": True, "confirmation": phrase},
                                     token="secret")
        self.assertEqual(response.status, 200, raw)
        queued = json.loads(raw)["next_step"]
        self.assertEqual(queued["kind"], "integrate")
        self.assertEqual(queued["confirmation"], phrase)

    def test_page_is_served(self) -> None:
        response, raw = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        self.assertIn("Ticket Board", raw)
        self.assertIn("2.5.7", raw)
        for marker in ('id="sort"', 'id="risk-filter"', 'id="priority-filter"',
                       'id="toggle-archived"', 'id="done-show-all"', 'ship-line',
                       'archiveTicket', 'RECENT_DONE_CAP', 'sortTickets', '/archive'):
            self.assertIn(marker, raw)
        script = raw.split("const RECENT_DONE_CAP", 1)[1]
        self.assertIn("state.showAllDone", script)

    def test_archive_endpoint_requires_token_and_hides_archived_by_default(self) -> None:
        response, _ = self.request("POST", "/api/tickets/T-0001/archive", {"archived": True})
        self.assertEqual(response.status, 401)
        response, raw = self.request("POST", "/api/tickets/T-0001/archive", {"archived": True})
        # no token (helper passes token=None); use explicit token below
        self.assertEqual(response.status, 401)
        response, raw = self.request("POST", "/api/tickets/T-0001/archive",
                                     {"archived": True}, token="secret")
        self.assertEqual(response.status, 200, raw)
        ticket = json.loads(raw)["ticket"]
        self.assertTrue(ticket["archived_at"])
        self.assertEqual(ticket["status"], "backlog")
        response, raw = self.request("GET", "/api/tickets")
        ids = [item["id"] for item in json.loads(raw)["tickets"]]
        self.assertNotIn("T-0001", ids)
        response, raw = self.request("GET", "/api/tickets?archived=1")
        payload = json.loads(raw)["tickets"]
        archived_ticket = next(item for item in payload if item["id"] == "T-0001")
        self.assertTrue(archived_ticket["archived_at"])
        # Archive is limited to finished/parked tickets.
        response, raw = self.request("POST", "/api/tickets/T-0002/archive",
                                     {"archived": True}, token="secret")
        self.assertEqual(response.status, 409)
        # Unarchive restores it in the default projection.
        response, raw = self.request("POST", "/api/tickets/T-0001/archive",
                                     {"archived": False}, token="secret")
        self.assertEqual(response.status, 200, raw)
        self.assertEqual(json.loads(raw)["ticket"]["archived_at"], "")
        response, raw = self.request("GET", "/api/tickets")
        self.assertIn("T-0001", [item["id"] for item in json.loads(raw)["tickets"]])

    def test_tickets_expose_merge_deploy_observations_without_private_command_output(self) -> None:
        store = TicketStore(self.db, self.config)
        try:
            ticket = store.add("shipped", "t3-workflow", model_profile="fast",
                               test_cmd="true", status="review")
            store.attach_proof(ticket["id"], True, "ok")
            store.move(ticket["id"], "done", "test setup")
            store.record_merge_observation(
                ticket["id"], state="merged", detail="PR merged",
                merged_at="2026-12-24T06:00:00Z", merge_commit="a" * 40, attempts=1,
                checks="check: SUCCESS",
            )
            store.record_deploy_state(
                ticket["id"], state="deployed", detail="deploy passed; verification passed",
                command="deploy --secret-token should-not-leak",
                output="sensitive deploy output", commit="a" * 40,
                started_at="2026-12-24T06:01:00Z", finished_at="2026-12-24T06:02:00Z",
                exit_code=0, attempts=1,
            )
        finally:
            store.close()
        response, raw = self.request("GET", "/api/tickets")
        self.assertEqual(response.status, 200)
        payload = json.loads(raw)
        ticket = next(item for item in payload["tickets"] if item["id"] == "T-0003")
        self.assertEqual(ticket["merge_state"], "merged")
        self.assertEqual(ticket["merge_commit"], "a" * 40)
        self.assertEqual(ticket["deploy_state"], "deployed")
        self.assertEqual(ticket["deploy_exit_code"], 0)
        self.assertNotIn("deploy_command", ticket)
        self.assertNotIn("deploy_output", ticket)
        self.assertNotIn("merge_poll_errors", ticket)
        self.assertNotIn("should-not-leak", raw)
        self.assertNotIn("sensitive deploy output", raw)


if __name__ == "__main__":
    unittest.main(verbosity=2)
