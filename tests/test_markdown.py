#!/usr/bin/env python3
"""The note preview is a deliberately small, escaping Markdown renderer."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tickets"))

from store import markdown_to_html  # noqa: E402


class MarkdownTests(unittest.TestCase):
    def test_common_shapes_render(self) -> None:
        html = markdown_to_html(
            "# Title\n\n- one\n- two\n\n1. first\n\n> quote\n\n---\n\n"
            "| A | B |\n|---|---|\n| 1 | 2 |\n\n**bold** and *italic* and `code`\n"
        )
        for fragment in ("<h1>Title</h1>", "<ul>", "<ol>", "<blockquote>", "<hr>",
                         "<table>", "<th>A</th>", "<td>1</td>", "<strong>bold</strong>",
                         "<em>italic</em>", "<code>code</code>"):
            self.assertIn(fragment, html)

    def test_html_is_escaped(self) -> None:
        html = markdown_to_html('<script>alert("x")</script>\n\n[x](javascript:alert(1))')
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn('href="javascript:', html)
        table = markdown_to_html("| A | B |\n|---|---|\n| <img src=x onerror=alert(1)> | ok |")
        self.assertNotIn("<img", table)
        self.assertIn("&lt;img", table)

    def test_external_links_and_wikilinks_are_safe_text(self) -> None:
        html = markdown_to_html("[site](https://example.com) and [[A Note]]")
        self.assertIn('<a href="https://example.com" rel="noopener">site</a>', html)
        self.assertIn("[[A Note]]", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
