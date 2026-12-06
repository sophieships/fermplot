"""Stamp the effective scientific specification choices at authoring."""

from collections.abc import Sequence

from pydantic import JsonValue
from sqlalchemy.orm import Session

from app.core.analysis_choices import ChoiceKey
from app.core.choice_records import choice_record, person_origin
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.models.domain import ExperimentChange, ExperimentResponseSpecVersion
from app.schemas.analysis_choice_records import (
    CHOICE_RECORDS,
    ChoiceRecord,
    GuaranteeOrigin,
    PersonOrigin,
)


def specification_choices(
    spec: dict,
    authored: PersonOrigin | GuaranteeOrigin,
    previous: Sequence[ChoiceRecord] = (),
) -> list[ChoiceRecord]:
    """Stamp changed choices and preserve origins of unchanged choices."""
    inputs, selection = spec["input"], spec["selection"]
    acquisition, window = inputs["acquisition_selection"], selection["window"]
    method, parameters = spec["calculation"]["method"], spec["calculation"]["parameters"]
    values: dict[ChoiceKey, tuple[JsonValue, bool]] = {
        "response_input": (
            {key: inputs[key] for key in ("metric_id", "source_kind", "assay_method")},
            False,
        ),
        "response_method": (method, False),
        "response_output_unit": (spec["output"], False),
        "response_acquisition": (
            acquisition,
            acquisition["policy"] == "unique_eligible_acquisition:v1",
        ),
        "response_qualities": (selection["quality"], selection["quality"] == ["good"]),
        "response_window": (window, window["kind"] == "all"),
    }
    if method == "rate:v1":
        values["rate_fit"] = (parameters["fit"], parameters["fit"] == "linear")
        values["rate_input_basis"] = (parameters["input_basis"], False)
    if method == "event_value:v1":
        values["event_value_matching"] = (parameters["selection"], False)
        values["event_value_tolerance"] = (
            parameters["tolerance_hours"],
            parameters["selection"] == "exact",
        )
    prior = {choice.key: choice for choice in previous}
    return [
        prior[key]
        if key in prior and prior[key].value == value
        else choice_record(
            key,
            value,
            None if default else authored,
            facts={"event_selection": parameters.get("selection")},
        )
        for key, (value, default) in values.items()
    ]


def version_choices(db: Session, version: ExperimentResponseSpecVersion) -> list[ChoiceRecord]:
    """Read stamps or recover authorship from a legacy specification's immutable change."""
    if version.choices is not None:
        return CHOICE_RECORDS.validate_json(canonical_bytes(version.choices, ASCII_COMPACT_FINITE))
    change = db.get_one(ExperimentChange, version.change_id)
    principal = change.actor_principal_id
    authored = (
        person_origin(change.actor_name, principal, change.created_at, "response")
        if principal is not None
        else GuaranteeOrigin(kind="guarantee")
    )
    return specification_choices(version.spec, authored)
