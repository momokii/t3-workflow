#!/usr/bin/env python3
"""Small text helpers shared by proof/report/PR rendering (stdlib only)."""

from __future__ import annotations

import re

# CSI (colors, cursor), OSC (titles/hyperlinks), and other 2-byte ESC controls.
_ESCAPE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-Z\\-_])"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def strip_control(value: str) -> str:
    """Remove terminal escape/control sequences; keep newlines and tabs readable."""
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _ESCAPE.sub("", text)
    return _CONTROL.sub("", text)
