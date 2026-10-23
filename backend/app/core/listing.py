"""Paging toolkit for list endpoints: scoped keyset cursors, literal search and offset pages."""

import base64
from datetime import datetime
from uuid import UUID

from app.kernel.refusals import Refusal, RefusalKind


class CursorInvalid(Refusal):
    """A list cursor did not belong to this scoped listing."""

    def __init__(self) -> None:
        super().__init__(RefusalKind.INVALID, "invalid_cursor")


def encode_cursor(scope: str, moment: datetime, identity: UUID) -> str:
    """Encode one opaque cursor bound to the listing scope that produced it."""
    raw = f"{scope}|{moment.isoformat()}|{identity}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(scope: str, cursor: str) -> tuple[datetime, UUID]:
    """Decode a cursor, refusing one minted for another listing, workspace or parent.

    Raises:
        CursorInvalid: The cursor is malformed or was scoped to a different listing.
    """
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        prefix, moment, identity = base64.urlsafe_b64decode(padded).decode().split("|")
        if prefix != scope:
            raise CursorInvalid()
        return datetime.fromisoformat(moment), UUID(identity)
    except CursorInvalid:
        raise
    except (ValueError, UnicodeDecodeError) as exc:
        raise CursorInvalid() from exc


def escape_like(text: str) -> str:
    """Make user text match literally inside an ``ILIKE`` pattern escaped with a backslash."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
