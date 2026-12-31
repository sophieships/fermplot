"""Project scientific history from the result and its immutable input manifest."""

import json
from uuid import UUID

from sqlalchemy import Row

from app.core.digests import ASCII_COMPACT_FINITE, canonical_digest
from app.schemas.response_history import (
    ResponseHistoryBalanceScience,
    ResponseHistoryScience,
    ResponseInputEvidence,
)
from app.schemas.retained_balance import BalanceManifestContext
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.schemas.retained_inputs import RetainedManifestContext, RetainedScalarResult, RetainedUnit


def _consumed_units(context: RetainedManifestContext) -> list[RetainedUnit]:
    units = {unit.id: unit for unit in context.units}
    consumed = set()
    roots = [context.spec.output.unit_id, context.plan.consumed_approval.canonical_unit_id]
    if context.spec.formula:
        roots.append(context.spec.formula.input_unit_id)
        if context.spec.formula.right:
            roots.append(context.spec.formula.right.unit_id)
    if context.rate is not None:
        roots.extend(
            [
                context.rate.approval.input_basis.unit_id,
                context.rate.relation.numerator_unit_id,
                *context.plan.consumed_approval.source_unit_ids,
            ]
        )
    for root in roots:
        while root is not None and root in units and root not in consumed:
            consumed.add(root)
            root = units[root].base_unit_id
    return [units[identity] for identity in sorted(consumed)]


def _input_evidence[*Columns](row: Row[*Columns]) -> ResponseInputEvidence:
    chunks = row.input_chunks or []
    return ResponseInputEvidence(
        digest=canonical_digest(
            {"chunks": chunks, "sources": row.input_sources or []}, ASCII_COMPACT_FINITE
        ),
        observation_count=sum(
            item["record_count"] for item in chunks if item["kind"] == "observations"
        ),
        provenance_count=sum(
            item["record_count"] for item in chunks if item["kind"] == "provenance"
        ),
    )


def history_science[*Columns](
    row: Row[*Columns], workspace_id: UUID, run_id: UUID
) -> tuple[
    RetainedManifestContext | BalanceManifestContext,
    ResponseHistoryScience | ResponseHistoryBalanceScience,
]:
    """Read the scientific evidence only if its stored identities agree."""
    payload = json.dumps(row.context)  # noqa: TID251 - Scalar history preserves stored key order.
    output = json.dumps(row.scalar_outputs)  # noqa: TID251 - Match the retained response encoding.
    context: RetainedManifestContext | BalanceManifestContext
    science: ResponseHistoryScience | ResponseHistoryBalanceScience
    if row.spec.get("schema_version") == 2:
        context = BalanceManifestContext.model_validate_json(payload)
        balance = RetainedBalanceResult.model_validate_json(output)
        if (
            context.spec_version_id != row.spec_version_id
            or balance.method != context.spec.calculation.method
            or any(item.plan.plan_digest != row.plan_digest for item in context.inputs.values())
        ):
            raise ValueError("Retained balance history correspondence is invalid")
        science = ResponseHistoryBalanceScience(
            spec=context.spec,
            input_evidence=_input_evidence(row),
            scalar=balance,
            choices=context.choices,
            units=context.units,
            inputs=context.inputs,
            convention_version=context.convention_version,
            convention_digest=context.convention_digest,
            selected_count=context.selected_count,
            run_origin_ts_utc=context.run_origin_ts_utc,
            run_origin_kind=context.run_origin_kind,
        )
    else:
        context = RetainedManifestContext.model_validate_json(payload)
        scalar = RetainedScalarResult.model_validate_json(output)
        metric_name = context.metric.get("name")
        if (
            (scalar != context.result and scalar != context.result.for_matrix())
            or context.plan.plan_digest != row.plan_digest
            or not isinstance(metric_name, str)
        ):
            raise ValueError("Retained scalar history correspondence is invalid")
        units = _consumed_units(context)
        science = ResponseHistoryScience(
            spec=context.spec,
            choices=context.choices,
            scalar=context.result,
            units=units,
            rate=context.rate,
            input_evidence=_input_evidence(row),
            output_unit=next(
                (unit for unit in units if unit.id == context.spec.output.unit_id), None
            ),
            metric_id=context.spec.input.metric_id,
            metric_name=metric_name,
            acquisition=context.acquisition,
            acquisition_reason=context.acquisition_reason,
            eligible_acquisition_count=context.eligible_acquisition_count,
            output_unit_reason=context.output_unit_reason,
            window=context.window,
            selected_count=context.selected_count,
            resolver_exclusions=context.resolver_exclusions,
            run_origin_ts_utc=context.run_origin_ts_utc,
            run_origin_kind=context.run_origin_kind,
        )
    if (
        context.workspace_id != workspace_id
        or context.run_id != run_id
        or science.scalar.run_id != run_id
        or science.scalar.implementation_digest != row.implementation_digest
        or science.scalar.method != row.method
        or context.spec.model_dump(mode="json") != row.spec
    ):
        raise ValueError("Retained history correspondence is invalid")
    return context, science
