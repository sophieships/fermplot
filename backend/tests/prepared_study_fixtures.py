"""Complete in-memory prepared studies, built from runs given by their design and values."""

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_choice_records import PersonOrigin
from app.schemas.analysis_conventions import AnalysisConventionsV1
from app.schemas.prepared_study import (
    PreparedCell,
    PreparedCondition,
    PreparedResponse,
    PreparedRun,
    PreparedSelection,
    PreparedStudy,
    PreparedTotals,
    PreparedUnit,
)
from app.schemas.retained_inputs import RetainedAccounting, RetainedScalarResult
from app.services.effects.fit.result import Scale
from app.services.effects.retained.provenance import EffectsPlan, EffectsScale
from app.services.scientific_methods import IMPLEMENTATION_DIGEST, Outcome, ReasonCode

EFFECTS_PLAN = EffectsPlan(
    1, 1, AnalysisConventionsV1(schema_version=1, confidence_level=0.95, power=0.80)
)


def _response(label="Titer"):
    return PreparedResponse(
        id=uuid4(),
        label=label,
        position=1,
        objective=ResponseObjective.MAXIMIZE,
        target_value=None,
        range_low=None,
        range_high=None,
        is_primary=True,
        spec_version_id=uuid4(),
    )


def _cell(response_id, run_id, value, freshness):
    if freshness == "uncomputed":
        return PreparedCell(response_id=response_id, freshness=freshness)
    scalar = RetainedScalarResult(
        run_id=run_id,
        method="last:v1",
        outcome=Outcome.MISSING if value is None else Outcome.VALUE,
        accounting=RetainedAccounting(
            quality_excluded=0,
            missing_value=0,
            untimed=0,
            outside_window=0,
            non_finite=0,
            included=int(value is not None),
        ),
        value=value,
        reason=ReasonCode.ACQUISITION_NONE_ELIGIBLE if value is None else None,
        origin_ids=(),
        evaluator_version=1,
        implementation_digest=IMPLEMENTATION_DIGEST,
    )
    return PreparedCell(
        response_id=response_id,
        analysis_result_id=uuid4(),
        freshness=freshness,
        scalar=scalar,
    )


def _condition(factor_id, value, kind):
    try:
        numeric = Decimal(value).is_finite()
    except InvalidOperation:
        numeric = False
    return PreparedCondition(
        id=uuid4(),
        factor_id=factor_id,
        factor_version_id=uuid4(),
        factor_name="authored",
        kind=kind,
        value_numeric=value if numeric else None,
        value_categorical=None if numeric else value,
        unit_id=None,
        dimensionless=True,
        provenance=None,
        reason=None,
    )


def _run(
    values,
    levels=None,
    *,
    freshness="current",
    recorded=None,
    membership="home",
    archived=False,
    planned=True,
    **declarations,
):
    run_id = uuid4()
    unit = None
    if planned:
        conditions = [
            _condition(factor, value, "planned") for factor, value in (levels or {}).items()
        ]
        conditions += [
            _condition(factor, value, "recorded") for factor, value in (recorded or {}).items()
        ]
        unit = PreparedUnit.model_validate(
            {
                "id": uuid4(),
                "label": None,
                "position": 1,
                "placement": None,
                "sample_role": "treatment",
                "design_role": "factorial",
                "block_label": "1",
                "replicate_group": None,
                "replicate_kind": "independent",
                "conditions": conditions,
                **declarations,
            }
        )
    return PreparedRun(
        id=run_id,
        name="Run",
        data_revision="1",
        archived=archived,
        membership=membership,
        reference_label=None,
        reference_removed_at=None,
        unit=unit,
        cells=[
            _cell(response_id, run_id, value, freshness) for response_id, value in values.items()
        ],
    )


def _study(responses, runs, **changes):
    references = sum(row.membership == "reference" for row in runs)
    return PreparedStudy(
        experiment_id=uuid4(),
        experiment_name="Study",
        record_revision="3",
        context_revision="2",
        catalogue_epoch="1",
        active_plan_id=None,
        active_plan_digest=None,
        selection=PreparedSelection(),
        resolved_run_ids=[row.id for row in runs],
        cohort_complete=True,
        over_capacity=False,
        totals=PreparedTotals(
            home_runs=len(runs) - references,
            references=references,
            runs=len(runs),
            active_responses=len(responses),
            unexecuted_units=0,
            groups=[],
        ),
        responses=responses,
        specs=[],
        rows=runs,
    ).model_copy(update=changes)


def _raw(study):
    return {response.id: EffectsScale(Scale.RAW) for response in study.responses}


def _scale(scale):
    origin = (
        PersonOrigin(
            kind="person",
            principal_id=uuid4(),
            actor="Author",
            time=datetime(2026, 1, 1, tzinfo=UTC),
            level="response",
        )
        if scale is Scale.LOG
        else None
    )
    return EffectsScale(scale, origin)


@pytest.fixture
def prepared_studies():
    """Build a response, a run of a design unit, a complete study and its responses' raw scales."""
    return SimpleNamespace(response=_response, run=_run, study=_study, raw=_raw, scale=_scale)
