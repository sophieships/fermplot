"""Project retained result evidence for the study matrix."""

from collections.abc import Sequence
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import case, cast, func
from sqlalchemy.dialects.postgresql import JSONPATH
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.functions import Function

from app.models.domain import ExperimentResponseResult
from app.schemas.prepared_study import PreparedSpec
from app.schemas.retained_balance_results import RetainedBalanceResult


def _project(
    context: InstrumentedAttribute[JsonValue], key: str, fields: Sequence[str]
) -> Function[JsonValue]:
    return func.jsonb_build_object(
        *[item for field in fields for item in (field, context[key][field])]
    )


def retained_evidence(context: InstrumentedAttribute[JsonValue]) -> ColumnElement[JsonValue]:
    """Select the balance pins or the scalar evidence needed by a prepared cell."""
    output_unit = func.jsonb_path_query_first(
        context,
        cast("$.units[*] ? (@.id == $unit)", JSONPATH),
        func.jsonb_build_object("unit", context["spec"]["output"]["unit_id"]),
    )
    acquisition = case(
        (
            context["acquisition"]["id"].astext.is_not(None),
            _project(
                context,
                "acquisition",
                (
                    "id",
                    "source_kind",
                    "instrument_label",
                    "channel_label",
                    "technical_replicate_label",
                ),
            ),
        ),
        else_=None,
    )
    return case(
        (
            context["schema_version"].astext == "2",
            func.jsonb_build_object(
                "spec_version_id",
                context["spec_version_id"],
                "plan_digests",
                func.jsonb_path_query_array(context, cast("$.inputs.*.plan.plan_digest", JSONPATH)),
            ),
        ),
        else_=func.jsonb_build_object(
            "output",
            context["spec"]["output"],
            "output_unit",
            output_unit,
            "acquisition",
            acquisition,
            "metric_id",
            context["metric"]["id"],
            "metric_name",
            context["metric"]["name"],
            "window",
            _project(
                context,
                "window",
                (
                    "kind",
                    "instance_id",
                    "start_hours",
                    "end_hours",
                    "event_hours",
                    "reason",
                    "evidence",
                ),
            ),
            "selected_count",
            context["selected_count"],
            "resolver_exclusions",
            context["resolver_exclusions"],
            "rate",
            context["rate"],
        ),
    )


def balance_projection(
    payload: str,
    evidence: JsonValue,
    pointer: ExperimentResponseResult,
    consumed_spec: PreparedSpec,
    response_id: UUID,
) -> RetainedBalanceResult:
    """Read a balance result whose method and lineage match the retained pointer."""
    result = RetainedBalanceResult.model_validate_json(payload)
    if (
        result.run_id != pointer.run_id
        or result.method != pointer.method
        or result.implementation_digest != pointer.implementation_digest
        or consumed_spec.response_id != response_id
        or consumed_spec.spec.calculation.method != pointer.method
        or not isinstance(evidence, dict)
        or evidence.get("spec_version_id") != str(consumed_spec.id)
        or not isinstance(plans := evidence.get("plan_digests"), list)
        or any(plan != pointer.plan_digest for plan in plans)
    ):
        raise ValueError("Retained balance correspondence is invalid")
    return result
