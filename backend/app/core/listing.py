"""Paging toolkit for list endpoints: keyset cursors and pages, literal search, offset pages."""

import base64
from datetime import datetime
from typing import Annotated, Any, ClassVar
from uuid import UUID

from fastapi import Query
from pydantic import BaseModel
from sqlalchemy import Select, literal, tuple_
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.core.digests import sha256_hex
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


def after_cursor[RowT: tuple[object, ...]](
    statement: Select[RowT],
    scope: str,
    cursor: str | None,
    moment: InstrumentedAttribute[datetime],
    identity: InstrumentedAttribute[UUID],
) -> Select[RowT]:
    """Keep rows strictly older than the cursor's key and order them newest first.

    Raises:
        CursorInvalid: The cursor is malformed or was scoped to a different listing.
    """
    if cursor is not None:
        at, key = decode_cursor(scope, cursor)
        statement = statement.where(tuple_(moment, identity) < tuple_(literal(at), literal(key)))
    return statement.order_by(moment.desc(), identity.desc())


def keyset_page[RowT](
    db: Session,
    statement: Select[tuple[RowT]],
    *,
    scope: str,
    cursor: str | None,
    limit: int,
    moment: InstrumentedAttribute[datetime],
    identity: InstrumentedAttribute[UUID],
) -> tuple[list[RowT], str | None]:
    """Read one newest-first page after the cursor and the cursor for the page after it.

    Raises:
        CursorInvalid: The cursor is malformed or was scoped to a different listing.
    """
    ordered = after_cursor(statement, scope, cursor, moment, identity)
    rows = list(db.scalars(ordered.limit(limit + 1)).all())
    page = rows[:limit]
    if len(rows) <= limit or not page:
        return page, None
    last = page[-1]
    return page, encode_cursor(scope, getattr(last, moment.key), getattr(last, identity.key))


def escape_like(text: str) -> str:
    """Make user text match literally inside an ``ILIKE`` pattern escaped with a backslash."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_keyset[RowT: tuple[object, ...]](
    statement: Select[RowT], scope: str, column: InstrumentedAttribute[str], search: str | None
) -> tuple[Select[RowT], str]:
    """Filter a listing by literal substring and bind its cursor to the search text."""
    if search is None:
        return statement, scope
    pattern = f"%{escape_like(search)}%"
    return statement.where(
        column.ilike(pattern, escape="\\")
    ), f"{scope}:{sha256_hex(search.encode())}"


MAX_OFFSET = 2**31 - 1
Offset = Annotated[int, Query(ge=0, le=MAX_OFFSET)]
Page = Annotated[int, Query(ge=1, le=MAX_OFFSET // 100)]


_PAGING_FIELDS = ("total", "limit", "offset")


class OffsetPaging(BaseModel):
    """Key order for an offset list response that declares ``total``, ``limit`` and ``offset``.

    A subclass that names a field in ``paging_after`` places the paging fields right after
    it, so the envelope keeps the key order clients already read. Frozen pages derive from
    this base directly: redeclaring the writable fields of ``OffsetPage`` in a frozen model
    would narrow them to read-only.
    """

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
        paging = {name: fields[name] for name in _PAGING_FIELDS}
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


class OffsetPage(OffsetPaging):
    """The complete count and the window every offset list response carries."""

    total: int
    limit: int
    offset: int
