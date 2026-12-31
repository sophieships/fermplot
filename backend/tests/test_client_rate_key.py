"""The address a per-client request budget is keyed by."""

import pytest
from starlette.requests import Request

from app.core.rate_limit import client_rate_key


@pytest.mark.parametrize(
    ("address", "key"),
    [
        ("203.0.113.20", "203.0.113.20"),
        ("::ffff:203.0.113.20", "203.0.113.20"),
        ("2001:db8:1:1::1", "2001:db8:1:1::/64"),
        ("2001:db8:1:1:ffff::2", "2001:db8:1:1::/64"),
        ("2001:db8:1:2::1", "2001:db8:1:2::/64"),
    ],
)
def test_an_ipv6_subscriber_and_a_mapped_address_share_one_budget(address, key):
    request = Request({"type": "http", "headers": [(b"x-real-ip", address.encode())]})

    assert client_rate_key(request) == key
