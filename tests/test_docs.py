#!/usr/bin/env python3
"""Documentation guards: public setup instructions and links must stay honest."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ["README.md", "AGENTS.md", "RESEARCH.md", "CHANGELOG.md"] + [
    f"docs/{path.name}" for path in sorted((ROOT / "docs").glob("*.md"))
]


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

    def test_public_install_path_names_the_required_t3_layer(self) -> None:
        install = (ROOT / "docs" / "installation.md").read_text()
        for needle in ("**T3 Code is required.**", "t3.codes/install.sh", "t3 project add",
                       "BOARD_HOST", "systemctl --user"):
            self.assertIn(needle, install)
        agent = (ROOT / "docs" / "agent-setup.md").read_text()
        for needle in ("T3 Code is required", "Phase 0", "Phase 7", "Completion report template",
                       "Never print secrets"):
            self.assertIn(needle, agent)

    def test_second_brain_setup_is_documented(self) -> None:
        brain = (ROOT / "docs" / "second-brain.md").read_text()
        for needle in ("## Setup", "t3-brain", "00 Inbox", "BRAIN_VAULT", "brain list --json",
                       "make sync"):
            self.assertIn(needle, brain)

    def test_config_example_is_valid_and_safe(self) -> None:
        data = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(data["models"], {})
        self.assertFalse(data["release"]["enabled"])
        self.assertIn("CHANGE_ME", data["t3"]["cli"])
        self.assertIn("CHANGE_ME", data["t3"]["dbPath"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
