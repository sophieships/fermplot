"""Scoped keyset cursors keep decoding the bytes earlier releases issued."""

from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.core.listing import CursorInvalid, decode_cursor, encode_cursor

ISSUED = "YXJ0aWZhY3RzOmFsbHwyMDI2LTEwLTIyVDA5OjMwOjAwLjEyMzQ1NiswMDowMHw2ZjFjMmE0ZS0wYjdkLTRjMWUtOWE1NS0zZDJmOGU3YjZjMTA"
MOMENT = datetime(2026, 10, 22, 9, 30, 0, 123456, tzinfo=UTC)
IDENTITY = UUID("6f1c2a4e-0b7d-4c1e-9a55-3d2f8e7b6c10")


def test_a_previously_issued_cursor_decodes_to_its_row_key():
    assert decode_cursor("artifacts:all", ISSUED) == (MOMENT, IDENTITY)


def test_encoding_reproduces_the_issued_bytes():
    assert encode_cursor("artifacts:all", MOMENT, IDENTITY) == ISSUED


@pytest.mark.parametrize("cursor", [ISSUED, "not-a-cursor", "", "%%%"])
def test_a_foreign_or_malformed_cursor_is_refused_as_invalid(cursor):
    with pytest.raises(CursorInvalid) as refused:
        decode_cursor("artifacts:active", cursor)
    assert refused.value.status == 422
    assert refused.value.detail == {"code": "invalid_cursor"}
