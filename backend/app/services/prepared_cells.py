"""Check retained result evidence and freshness for prepared response cells."""

import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import JsonValue, ValidationError

from app.models.domain import ExperimentResponseResult
from app.schemas.prepared_study import (
    PreparedCell,
    PreparedEvidence,
    PreparedJob,
    PreparedResponse,
    PreparedSpec,
)
from app.schemas.rate_interval import rate_interval
from app.schemas.retained_inputs import RetainedScalarResult
from app.services.prepared_balance import balance_projection
from app.services.response_dependencies import (
    ConsumedDependencies,
    CurrentCellInputs,
    consumed_dependencies,
    stale_reasons,
)
from app.services.response_input_digests import ResponseInputDigests
from app.services.scientific_methods import REASON_OUTCOME, Outcome


@dataclass(frozen=True)
class RetainedProjection:
    """Selected retained payload and correspondence fields for one current pointer."""

    pointer: ExperimentResponseResult
    scalar: JsonValue
    evidence: JsonValue
    manifest_run_id: str | None
    manifest_revision: str | None
    manifest_epoch: str | None
    manifest_plan: str | None
    manifest_resolver: str | None = None
    input_digests: ResponseInputDigests = ResponseInputDigests(None, None)
    non_default_choices: list[str] = field(default_factory=list)

    @property
    def consumed(self) -> ConsumedDependencies:
        """Return the inputs that produced the projected result."""
        return consumed_dependencies(self.pointer, self.manifest_resolver, self.input_digests)


def prepared_cell(
    response: PreparedResponse,
    active_spec: PreparedSpec,
    consumed_spec: PreparedSpec | None,
    run_revision: int,
    input_digests: ResponseInputDigests | None,
    retained: RetainedProjection | None,
    job: PreparedJob | None,
) -> PreparedCell:
    """Classify stored evidence without conflating scientific outcome and job failure."""
    if retained is None and active_spec.spec.schema_version == 2:
        return PreparedCell(
            response_id=response.id,
            spec_version_id=active_spec.id,
            method=active_spec.spec.calculation.method,
            freshness="unavailable",
            unavailable_reason="method_not_runnable",
            resolver_implementation_digest=None,
            refresh=None,
        )
    if retained is None:
        return PreparedCell(
            response_id=response.id,
            freshness="uncomputed",
            latest_job=job,
            resolver_implementation_digest=None,
            refresh=None,
        )
    assert input_digests is not None
    pointer = retained.pointer
    identities: dict[str, Any] = dict(
        response_id=response.id,
        spec_version_id=pointer.spec_version_id,
        analysis_run_id=pointer.analysis_run_id,
        analysis_result_id=pointer.analysis_result_id,
        input_manifest_id=pointer.input_manifest_id,
        method=pointer.method,
        implementation_digest=pointer.implementation_digest,
        resolver_implementation_digest=retained.manifest_resolver,
        refresh=None,
        run_data_revision=str(pointer.run_data_revision),
        catalogue_epoch=str(pointer.catalogue_epoch),
        plan_registration_id=pointer.plan_registration_id,
        plan_digest=pointer.plan_digest,
        latest_job=job,
    )
    reasons = stale_reasons(
        retained.consumed,
        CurrentCellInputs(
            spec_version_id=active_spec.id,
            spec_version=active_spec.version,
            method=active_spec.spec.calculation.method,
            run_data_revision=run_revision,
            input_digests=input_digests,
        ),
    )
    try:
        if (
            retained.manifest_run_id != str(pointer.run_id)
            or retained.manifest_revision != str(pointer.run_data_revision)
            or retained.manifest_epoch != str(pointer.catalogue_epoch)
            or consumed_spec is None
        ):
            raise ValueError("Retained manifest correspondence is invalid")
        payload = json.dumps(retained.scalar)  # noqa: TID251
        if consumed_spec.spec.schema_version == 2:
            balance = balance_projection(
                payload, retained.evidence, pointer, consumed_spec, response.id
            )
            return PreparedCell(
                **identities,
                freshness="stale" if reasons else "current",
                freshness_reasons=reasons,
                scalar=balance,
                rate_interval=rate_interval(balance),
                non_default_choices=retained.non_default_choices,
            )
        scalar = RetainedScalarResult.model_validate_json(payload)
        evidence = PreparedEvidence.model_validate_json(
            json.dumps(retained.evidence)  # noqa: TID251
        )
        if (
            scalar.run_id != pointer.run_id
            or scalar.method != pointer.method
            or scalar.implementation_digest != pointer.implementation_digest
            or (scalar.outcome == Outcome.VALUE) != (scalar.value is not None)
            or (scalar.outcome == Outcome.VALUE) != (scalar.reason is None)
            or (scalar.reason is not None and REASON_OUTCOME.get(scalar.reason) != scalar.outcome)
            or consumed_spec.response_id != response.id
            or consumed_spec.spec.calculation.method != pointer.method
            or evidence.output != consumed_spec.spec.output
            or evidence.metric_id != consumed_spec.spec.input.metric_id
            or (
                consumed_spec.spec.calculation.method == "rate:v1"
                and (
                    evidence.rate is None
                    or evidence.rate.approval.input_basis
                    != consumed_spec.spec.calculation.parameters.input_basis
                    or evidence.rate.approval.fit != consumed_spec.spec.calculation.parameters.fit
                    or evidence.rate.relation.output_unit_id != evidence.output.unit_id
                )
            )
            or (
                evidence.output_unit is not None
                and evidence.output_unit.id != evidence.output.unit_id
            )
            or (not evidence.output.dimensionless and evidence.output_unit is None)
            or retained.manifest_plan != pointer.plan_digest
            or sum(scalar.accounting.model_dump().values())
            + sum(evidence.resolver_exclusions.values())
            != evidence.selected_count
        ):
            raise ValueError("Retained scalar correspondence is invalid")
        return PreparedCell(
            **identities,
            freshness="stale" if reasons else "current",
            freshness_reasons=reasons,
            scalar=scalar,
            rate_interval=rate_interval(scalar),
            evidence=evidence,
            non_default_choices=retained.non_default_choices,
        )
    except (ValidationError, ValueError, TypeError):
        return PreparedCell(
            **identities,
            freshness="unavailable",
            freshness_reasons=reasons,
            unavailable_reason="retained_payload_unavailable",
        )
