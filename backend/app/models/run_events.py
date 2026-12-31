"""Run events and the global vocabularies used by run facts."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ColumnElement,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP, UUID
from sqlalchemy.engine import Connection
from sqlalchemy.engine.default import DefaultExecutionContext
from sqlalchemy.orm import InstrumentedAttribute, Mapped, mapped_column
from sqlalchemy.sql import text

from app.core.run_event_limits import (
    EVENT_KIND_RULE,
    EVENT_KIND_RULE_VERSION,
    EVENT_TS_RAW_MAX,
    EVENT_TYPE_MAX,
    TIME_SOURCE_MAX,
    TIMEZONE_MAX,
    TRIGGER_EVENT_KINDS,
)
from app.models.base import Base


class _CatalogRow:
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    aliases: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    retired_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))


class EventKind(_CatalogRow, Base):
    """A stable global code for classifying run events by their meaning."""

    __tablename__ = "event_kinds"


class OperationMode(_CatalogRow, Base):
    """A stable global code for the operating regime declared for a run."""

    __tablename__ = "operation_modes"


def event_kind_aliases(connection: Connection) -> dict[str, str]:
    """Read active aliases as a mapping from source labels to event kind codes."""
    rows = connection.execute(
        select(EventKind.code, EventKind.aliases).where(EventKind.retired_at.is_(None))
    )
    return {alias: code for code, aliases in rows for alias in aliases}


def event_kind_from_label(source_label: str, aliases: dict[str, str]) -> str:
    """Classify the case-folded, trimmed source label by exact alias match."""
    return aliases.get(source_label.casefold().strip(), "unassigned")


def event_kind_rule_origin(source_label: str) -> dict[str, str | int]:
    """Record the rule version and the original label it read."""
    return {
        "kind": "default_rule",
        "rule_id": EVENT_KIND_RULE,
        "version": EVENT_KIND_RULE_VERSION,
        "source_label": source_label,
    }


def _kind_default(context: DefaultExecutionContext) -> str:
    return event_kind_from_label(
        context.get_current_parameters()["event_type"], event_kind_aliases(context.connection)
    )


def _origin_default(context: DefaultExecutionContext) -> dict[str, str | int]:
    return event_kind_rule_origin(context.get_current_parameters()["event_type"])


class RunEvent(Base):
    """Time-stamped events within a run (inoculation, induction, harvest, etc.).

    Attributes:
        event_type: Source label as recorded.
        event_kind: Catalog code for the meaning of the event.
        kind_origin: Evidence for the event kind.
        trigger: Declared reason the event happened, for transfer and induction.
    """

    __tablename__ = "run_events"
    __table_args__ = (
        CheckConstraint(
            "(jsonb_typeof(kind_origin) = 'object' "
            "AND kind_origin->>'kind' IN ('default_rule', 'person')) IS TRUE",
            name="ck_run_events_kind_origin_shape",
        ),
        CheckConstraint(
            "trigger IS NULL OR (jsonb_typeof(trigger) = 'object' "
            "AND trigger->>'kind' IN ('time', 'criterion')) IS TRUE",
            name="ck_run_events_trigger_shape",
        ),
        CheckConstraint(
            f"trigger IS NULL OR event_kind IN {TRIGGER_EVENT_KINDS}",
            name="ck_run_events_trigger_kind",
        ),
        Index("idx_run_events_event_ts", "event_ts_utc"),
        Index("idx_run_events_run_id", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(EVENT_TYPE_MAX), nullable=False)
    event_kind: Mapped[str] = mapped_column(
        ForeignKey("event_kinds.code"), nullable=False, default=_kind_default
    )
    kind_origin: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=_origin_default
    )
    trigger: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    event_ts_utc: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    event_ts_raw: Mapped[str | None] = mapped_column(String(EVENT_TS_RAW_MAX), nullable=True)
    time_source: Mapped[str] = mapped_column(
        String(TIME_SOURCE_MAX), nullable=False, server_default="export"
    )
    timezone: Mapped[str | None] = mapped_column(String(TIMEZONE_MAX), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    import_source: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    event_metadata: Mapped[Any | None] = mapped_column("metadata", JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)


def event_order() -> tuple[ColumnElement[object] | InstrumentedAttribute[object], ...]:
    """Order equal-time imports by source row even after a revised file moves a row."""
    return (
        func.coalesce(RunEvent.import_source["hours"].as_float(), float("inf")),
        func.coalesce(RunEvent.import_source["row"].as_integer(), 2147483647),
        RunEvent.created_at,
        RunEvent.id,
    )
