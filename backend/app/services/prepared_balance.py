"""Project retained result evidence for the study matrix."""

from collections.abc import Sequence
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import case, cast, column, func, select
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.functions import Function

from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.models.domain import ExperimentResponseResult
from app.schemas.balance_result_evidence import Count
from app.schemas.common import ClosedStrict, Digest
from app.schemas.prepared_study import PreparedSpec
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.schemas.retained_inputs import ResolverReason
from app.services.scientific_balance_results import BalanceInputAccounting


class _InputPin(ClosedStrict):
    """Manifest counts and plan identity for one balance input."""

    selected_count: Count
    resolver_exclusions: dict[ResolverReason, Count]
    plan_digest: Digest


class _BalancePins(ClosedStrict):
    """Manifest correspondence and count evidence needed by a matrix cell."""

    spec_version_id: UUID
    selected_count: Count
    inputs: dict[str, _InputPin]


def _project(
    context: InstrumentedAttribute[JsonValue], key: str, fields: Sequence[str]
) -> Function[JsonValue]:
    return func.jsonb_build_object(
        *[item for field in fields for item in (field, context[key][field])]
    )


def retained_evidence(context: InstrumentedAttribute[JsonValue]) -> ColumnElement[JsonValue]:
    """Select the balance pins or the scalar evidence needed by a prepared cell."""
    inputs = func.jsonb_each(context["inputs"]).table_valued("key", column("value", JSONB))
    item = inputs.c.value
    input_pins = select(
        func.jsonb_object_agg(
            inputs.c.key,
            func.jsonb_build_object(
                "selected_count",
                item["selected_count"],
                "resolver_exclusions",
                item["resolver_exclusions"],
                "plan_digest",
                item["plan"]["plan_digest"],
            ),
        )
    ).scalar_subquery()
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
                "selected_count",
                context["selected_count"],
                "inputs",
                func.coalesce(input_pins, func.jsonb_build_object()),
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
            "censoring_bounds",
            context["censoring_bounds"],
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
    pins = _BalancePins.model_validate_json(canonical_bytes(evidence, ASCII_COMPACT_FINITE))
    if (
        result.run_id != pointer.run_id
        or result.method != pointer.method
        or result.implementation_digest != pointer.implementation_digest
        or consumed_spec.response_id != response_id
        or consumed_spec.spec.calculation.method != pointer.method
        or pins.spec_version_id != consumed_spec.id
        or any(item.plan_digest != pointer.plan_digest for item in pins.inputs.values())
        or not result.accounting.keys() <= pins.inputs.keys()
        or not set(result.unread_inputs) <= result.accounting.keys()
        or (
            result.outcome in {"value", "bounded"}
            and result.accounting.keys() != pins.inputs.keys()
        )
        or pins.selected_count != sum(item.selected_count for item in pins.inputs.values())
    ):
        raise ValueError("Retained balance correspondence is invalid")
    for key, buckets in result.accounting.items():
        pin = pins.inputs[key]
        counted = BalanceInputAccounting(**buckets)
        groups = result.repeat_groups.get(key, ())
        resolved = pin.selected_count - sum(pin.resolver_exclusions.values())
        expected = 0 if key in result.unread_inputs else resolved
        if (
            resolved < 0
            or counted.total != expected
            or counted.pooled_groups != len(groups)
            or counted.pooled_readings != sum(len(group["readings"]) for group in groups)
        ):
            raise ValueError("Retained balance accounting does not match the manifest")
    return result
