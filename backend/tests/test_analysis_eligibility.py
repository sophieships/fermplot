"""Analysis reads eligible observations and exactly one series per role (#1125)."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import Measurement, MeasurementNormalized, MeasurementType, Run
from app.services.analysis_results import AnalysisService
from app.services.audit_context import AuditContext
from tests.scientific_read_fixtures import establish_scientific_read_fixture

EXPONENTIAL_BIOMASS = [(0.0, 1.0), (1.0, 2.0), (2.0, 4.0), (3.0, 8.0)]


@pytest.fixture
def db(guarded_database, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as session:
            seed_development(session)
            yield session
            session.rollback()
    finally:
        engine.dispose()


def _run(db: Session) -> Run:
    run = Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, name="Analysis eligibility")
    db.add(run)
    db.flush()
    return run


def _metric(db: Session, role: str) -> MeasurementType:
    """Add an analysis metric; create every metric before any acquisition.

    A new metric changes the catalogue fingerprint, which turns earlier fixture evidence stale.
    """
    metric = MeasurementType(
        id=uuid4(),
        code=f"eligibility_{role}_{uuid4().hex[:8]}",
        name=f"Eligibility {role}",
        current_version=1,
        analysis_role=role,
    )
    db.add(metric)
    db.flush()
    return metric


def _acquisition(db: Session, run: Run, metric: MeasurementType, points) -> None:
    db.add_all(
        Measurement(
            id=uuid4(),
            workspace_id=run.workspace_id,
            run_id=run.id,
            measurement_type_id=metric.id,
            measurement_type_version=1,
            time_hours=time_hours,
            value_numeric=value,
            quality="good",
        )
        for time_hours, value in points
    )
    db.flush()
    establish_scientific_read_fixture(db, run_ids=[run.id], new_acquisition=True)


def _analyse(db: Session, run: Run):
    return (
        AnalysisService()
        .run_run_analysis(
            db,
            run_record=run,
            quality_filter=None,
            parameters=None,
            ctx=AuditContext(actor_name="tester", source="test"),
            commit=False,
        )
        .analysis_run
    )


def _scalars(analysis_run) -> dict[str, dict]:
    return {result.result_type: result.scalar_outputs for result in analysis_run.results}


@pytest.mark.integration
def test_one_eligible_series_per_role_produces_the_hand_computed_values(db):
    run = _run(db)
    biomass, product = _metric(db, "biomass"), _metric(db, "product")
    _acquisition(db, run, biomass, EXPONENTIAL_BIOMASS)
    _acquisition(db, run, product, [(0.0, 0.0), (3.0, 6.0)])

    scalars = _scalars(_analyse(db, run))

    assert scalars["growth_rate"]["growth_rate"] == pytest.approx(0.693147, abs=1e-6)
    assert scalars["productivity"]["productivity"] == pytest.approx(2.0)


@pytest.mark.integration
def test_two_acquisitions_of_the_biomass_metric_withhold_the_growth_rate(db):
    run = _run(db)
    biomass = _metric(db, "biomass")
    _acquisition(db, run, biomass, EXPONENTIAL_BIOMASS)
    _acquisition(db, run, biomass, [(0.5, 1.5), (1.5, 1.6), (2.5, 1.7)])

    analysis_run = _analyse(db, run)

    assert "growth_rate" not in _scalars(analysis_run)
    assert {
        "code": "multiple_series",
        "message": "Biomass analysis was withheld: Eligibility biomass has 2 eligible series.",
        "detail": {"role": "biomass", "variable_code": biomass.code, "series_count": 2},
    } in analysis_run.warnings


@pytest.mark.integration
def test_a_product_with_an_assumed_default_unit_yields_no_productivity_or_yield(db):
    run = _run(db)
    product, substrate = _metric(db, "product"), _metric(db, "substrate")
    _acquisition(db, run, product, [(0.0, 0.0), (3.0, 6.0)])
    _acquisition(db, run, substrate, [(0.0, 10.0), (3.0, 4.0)])
    db.execute(
        update(MeasurementNormalized)
        .where(
            MeasurementNormalized.id.in_(
                select(Measurement.normalized_measurement_id).where(
                    Measurement.measurement_type_id == product.id
                )
            )
        )
        .values(
            original_unit_id=None,
            unit_resolution="absent_default",
            norm_metadata={"unit_assumption": "metric_default"},
        )
    )

    analysis_run = _analyse(db, run)

    assert {"productivity", "yield"}.isdisjoint(_scalars(analysis_run))
    assert {
        "code": "ineligible_observations",
        "message": "2 Eligibility product measurements excluded from analysis: "
        "reported unit missing.",
        "detail": {"variable_code": product.code, "reason": "reported_unit_missing", "count": 2},
    } in analysis_run.warnings
    assert {
        "code": "no_eligible_series",
        "message": "Product analysis was withheld: no eligible series.",
        "detail": {"role": "product", "variable_codes": [product.code], "series_count": 0},
    } in analysis_run.warnings
