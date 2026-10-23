"""Paging toolkit for list endpoints: scoped keyset cursors, literal search and offset pages."""

import base64
from datetime import datetime
from typing import Any, ClassVar
from uuid import UUID

from pydantic import BaseModel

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


class OffsetPage(BaseModel):
    """The complete count and the window every offset list response carries.

    A subclass that names a field in ``paging_after`` places ``total``, ``limit`` and
    ``offset`` right after it, so the envelope keeps the key order clients already read.
    """

    total: int
    limit: int
    offset: int

    paging_after: ClassVar[str | None] = None

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        """Move the paging fields after ``paging_after`` and rebuild the schema in that order."""
        super().__pydantic_init_subclass__(**kwargs)
        if cls.paging_after is None:
            return
        fields = cls.__pydantic_fields__
        if cls.paging_after not in fields:
            raise TypeError(f"{cls.__name__}.paging_after names no field: {cls.paging_after}")
        paging = {name: fields[name] for name in OffsetPage.__pydantic_fields__}
        ordered = {}
        for name, field in fields.items():
            if name in paging:
                continue
            ordered[name] = field
            if name == cls.paging_after:
                ordered.update(paging)
        cls.__pydantic_fields__ = ordered
        if cls.__pydantic_complete__:
            cls.model_rebuild(force=True)
