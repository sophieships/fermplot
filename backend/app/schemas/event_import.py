from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Base64Bytes, Field, field_validator

from app.core.layout_profile import EventColumns
from app.core.timezone import validate_iana_timezone
from app.schemas.common import Closed, Digest


class EventFile(Closed):
    filename: str = Field(min_length=1, max_length=255, pattern=r"^[^/\\]+\.(?i:csv|tsv|txt|xlsx)$")
    content: Base64Bytes
    sheet: str | None = None
    header_row: int = Field(default=1, ge=1, strict=True)
    columns: EventColumns | None = None
    timezone: str | None = None
    kinds: dict[str, str] = Field(default_factory=dict)

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value: str | None) -> str | None:
        if value is not None:
            validate_iana_timezone(value)
        return value


class EventConfirmation(EventFile):
    digest: Digest
    columns: EventColumns


class EventSource(Closed):
    filename: str
    sheet: str | None
    row: int
    sha256: Digest
    multiple: bool
    hours: float | None
    edited: bool = False


class EventValue(Closed):
    label: str
    kind: str
    raw: str
    instant: datetime | None
    timezone: str | None
    source: EventSource


class EventChange(Closed):
    run_id: UUID
    run_name: str
    event_id: UUID | None
    action: Literal["new", "changed", "gone", "unchanged"]
    before: EventValue | None
    after: EventValue | None
    keep: str | None
    affects_calculations: bool


class SkippedEvent(Closed):
    row: int
    reason: str


class EventPreview(Closed):
    sheets: list[str]
    header: tuple[str, ...]
    kinds: dict[str, str] = Field(default_factory=dict)
    changes: list[EventChange] = Field(default_factory=list)
    skipped: list[SkippedEvent] = Field(default_factory=list)
    digest: Digest | None = None
