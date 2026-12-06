"""Sample storage facts declared by a person or source."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.choice_coverage import NotAChoice, choice_bearing

STORAGE_LABEL_LIMIT = 255
StorageOrigin = Literal["lab_preset", "measured"]


@choice_bearing()
class StorageLabel(BaseModel):
    """A sample's recorded storage condition in words."""

    model_config = ConfigDict(extra="forbid")

    label: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=STORAGE_LABEL_LIMIT),
        NotAChoice("Records how the sample was stored."),
    ]


@choice_bearing()
class StorageTemperature(BaseModel):
    """A sample's storage temperature and the source of that value."""

    model_config = ConfigDict(extra="forbid")

    temperature_c: Annotated[
        float, Field(strict=True, allow_inf_nan=False), NotAChoice("Records degrees Celsius.")
    ]
    origin: Annotated[StorageOrigin, NotAChoice("Records how the temperature was obtained.")]


StorageCondition = StorageLabel | StorageTemperature
