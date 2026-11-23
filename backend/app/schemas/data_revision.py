"""The wire form of a run's scientific freshness revision."""

import re
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

POSTGRES_BIGINT_MAX = 2**63 - 1
DATA_REVISION_WIRE_PATTERN = re.compile(r"^(0|[1-9][0-9]{0,18})$")

DataRevision = Annotated[
    int,
    Field(strict=True, ge=0, le=POSTGRES_BIGINT_MAX),
    PlainSerializer(str, return_type=str, when_used="json"),
]


def parse_data_revision_wire(value: str) -> int:
    """Parse one canonical JSON/query-wire revision without accepting numeric aliases."""
    if not DATA_REVISION_WIRE_PATTERN.fullmatch(value):
        raise ValueError("rev must be a canonical nonnegative decimal revision")
    revision = int(value)
    if revision > POSTGRES_BIGINT_MAX:
        raise ValueError("rev exceeds PostgreSQL BIGINT")
    return revision


class RunDataRevision(BaseModel):
    """One run and its resulting persisted scientific freshness revision."""

    model_config = ConfigDict(frozen=True)

    run_id: UUID
    data_revision: DataRevision
