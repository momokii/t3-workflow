"""Intentional failing probe for T-0009: required check must block merge."""

import unittest


class RequiredCheckProbe(unittest.TestCase):
    def test_probe_must_fail(self):
        self.fail("T-0009 probe: required check is intentionally red")
