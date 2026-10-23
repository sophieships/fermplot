"""Cursors keep decoding the bytes earlier releases issued; offset pages keep their key order."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from pydantic import Field, ValidationError

from app.core.listing import CursorInvalid, OffsetPage, decode_cursor, encode_cursor, escape_like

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


def test_escaped_text_carries_every_wildcard_and_the_escape_as_a_literal():
    assert escape_like("a\\b%c_d") == "a\\\\b\\%c\\_d"


class _Rows(OffsetPage):
    """Rows first, the window after them, then the flag."""

    paging_after = "rows"
    rows: list[int]
    limit: int = Field(ge=1, le=10)
    has_more: bool


def test_an_offset_page_puts_the_window_after_the_named_field():
    page = _Rows(rows=[7], total=1, limit=10, offset=0, has_more=False)

    assert page.model_dump_json() == (
        '{"rows":[7],"total":1,"limit":10,"offset":0,"has_more":false}'
    )
    assert _Rows.model_json_schema()["required"] == ["rows", "total", "limit", "offset", "has_more"]


def test_an_offset_page_keeps_the_bounds_its_subclass_states():
    with pytest.raises(ValidationError):
        _Rows(rows=[], total=0, limit=11, offset=0, has_more=False)
