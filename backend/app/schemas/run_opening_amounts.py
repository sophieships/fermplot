"""Reports and commands for zero opening amounts."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import Closed


@choice_bearing()
class RunOpeningAmountDeclare(Closed):
    """Declare that a species was absent at inoculation."""

    species: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=50)]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


@choice_bearing()
class RunOpeningAmountRead(BaseModel):
    """The stored zero declaration and its attribution."""

    id: Annotated[UUID, NotAChoice("Identifies the stored declaration.")]
    species: Annotated[str, NotAChoice("Reports the species that was declared absent.")]
    reason: Annotated[str, NotAChoice("Reports why zero was declared.")]
    actor_name: Annotated[str, NotAChoice("Identifies who made the declaration.")]
    declared_at: Annotated[datetime, NotAChoice("Records when the declaration was made.")]


@choice_bearing()
class OpeningInoculationMissing(BaseModel):
    """A run has no unique timed inoculation on its elapsed clock."""

    code: Annotated[
        Literal["inoculation_event_missing"], NotAChoice("Names the missing prerequisite.")
    ]
    inoculation_event_count: Annotated[int, NotAChoice("Counts recorded inoculation events.")]


@choice_bearing()
class OpeningAmountMissing(BaseModel):
    """A species has no recorded opening amount."""

    code: Annotated[
        Literal["opening_amount_missing"], NotAChoice("Names the missing prerequisite.")
    ]
    species: Annotated[str, NotAChoice("Identifies the species whose opening is missing.")]


@choice_bearing()
class OpeningAmountEvidence(BaseModel):
    """The evidence establishing an opening amount for run formation."""

    model_config = ConfigDict(frozen=True)

    source: Annotated[
        Literal["measured", "declared_zero", "supplied_later"],
        NotAChoice("Reports which opening amount the balance used."),
    ]
    time_hours: Annotated[float, NotAChoice("Reports the time at which formation starts.")]
    rule_id: Annotated[str | None, NotAChoice("Identifies the applied opening rule.")] = None
    rule_version: Annotated[int | None, NotAChoice("Reports the applied rule version.")] = None
    assay_origin: Annotated[str | None, NotAChoice("Identifies the opening assay.")] = None
    distance_hours: Annotated[
        float | None, NotAChoice("Reports the elapsed time from inoculation to the assay.")
    ] = None
    declaration: RunOpeningAmountRead | None = None
    overridden_declaration: RunOpeningAmountRead | None = None
    first_supply_hours: Annotated[
        float | None, NotAChoice("Reports when the substrate supply begins.")
    ] = None
