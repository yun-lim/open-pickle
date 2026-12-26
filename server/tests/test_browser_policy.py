from __future__ import annotations

import pytest

from app.tools.browser_worker import is_domain_allowed


@pytest.mark.parametrize(
    ("host", "allowed", "expected"),
    [
        ("example.com", [], False),
        ("example.com", ["example.com"], True),
        ("mail.example.com", ["example.com"], True),
        ("notexample.com", ["example.com"], False),
        ("example.com.evil.test", ["example.com"], False),
    ],
)
def test_domain_allowlist(host, allowed, expected):
    assert is_domain_allowed(host, allowed) is expected
