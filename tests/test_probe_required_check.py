"""Intentional failing probe for T-0009: required check must block merge."""


def test_probe_must_fail():
    assert False, "T-0009 probe: required check is intentionally red"
