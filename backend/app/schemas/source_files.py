"""Staged source files as their workspace reads them, and the receipts of their commands."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import ConfigDict

from app.schemas.common import Closed, CommandReceiptRead, Digest

SOURCE_FILE_PAGE_MAX = 100


class SourceFileRead(Closed):
    """A staged source file, unparsed, with the time after which it is gone."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    original_name: str
    size_bytes: int
    sha256: Digest
    media_type: str
    staged_by: str
    created_at: datetime
    expires_at: datetime


class SourceFilePage(Closed):
    """One page of staged source files with a stable scoped cursor."""

    schema_version: Literal[1] = 1
    items: list[SourceFileRead]
    next_cursor: str | None


class SourceFileResultRead(Closed):
    """Reference to the staged source file a command staged or deleted."""

    kind: Literal["staged_source_file"]
    id: UUID


class SourceFileReceiptRead(CommandReceiptRead[SourceFileResultRead], Closed):
    """Reference-only receipt shared by first execution and retained replay."""
