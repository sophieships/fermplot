"""Choice evidence derived from a saved materialization's pins."""

from typing import Annotated
from uuid import UUID

from pydantic import Field

from app.schemas.analysis_choice_records import ChoiceRecord, RegisteredChoiceKey
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import Closed


@choice_bearing()
class ArtifactChoiceCount(Closed):
    """One distinct recorded choice and the number of displayed scalars that used it."""

    record: Annotated[ChoiceRecord, NotAChoice("Reports evidence from retained scalars.")]
    value_count: Annotated[int, NotAChoice("Counts displayed scalars."), Field(ge=1)]


@choice_bearing()
class ArtifactValueChoices(Closed):
    """Non-default choices for a displayed scalar, with references into the artifact union."""

    non_default_choices: Annotated[
        list[RegisteredChoiceKey], NotAChoice("Lists keys recorded by the retained scalar.")
    ]
    record_indices: Annotated[
        list[Annotated[int, Field(ge=0)]], NotAChoice("Locates records in the artifact union.")
    ]


@choice_bearing()
class ArtifactChoiceEvidence(Closed):
    """Choice evidence for the table cells or KPI contributors shown by this capture."""

    choices: Annotated[list[ArtifactChoiceCount], NotAChoice("Summarizes recorded choices.")]
    values: Annotated[
        dict[UUID, ArtifactValueChoices], NotAChoice("Identifies scalars by retained result ID.")
    ]
    choices_not_recorded: Annotated[
        int, NotAChoice("Counts values without retained choice records."), Field(ge=0)
    ]
