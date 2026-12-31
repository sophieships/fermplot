"""The rate activation script adds the 1/h unit, rate pins and plan rate approvals."""

import json
import sys
from datetime import datetime, timezone
from uuid import UUID

import pytest
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.orm import Session

from app.db import rate_activation
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    ActivePilotCataloguePlan,
    AuditLog,
    MeasurementType,
    PilotCatalogueRegistration,
    ScientificRateUnit,
    Species,
    Unit,
)
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.pilot_catalogue_plans import PlanRegistrationError, register_pilot_plan

pytestmark = pytest.mark.integration

GRAMS_PER_LITRE = "54205f96-bdcb-4cf4-87b7-405f5e89d5f3"
GRAMS_PER_LITRE_HOUR = "b87ff740-6aa4-4d28-ae08-962403e211a0"
CELSIUS = "8250c22f-b83e-4604-a56c-0e7de76a4aa4"
REVIEWED_AT = datetime(2026, 10, 14, 9, 0, tzinfo=timezone.utc)


@pytest.fixture
def engine(guarded_database, request):
    engine = create_engine(guarded_database.migration_database_url)
    with Session(engine) as db:
        # Exercise activation on a legacy catalogue that lacks the controller unit.
        db.execute(delete(Unit).where(Unit.symbol == "1/h"))
        seed_metrics(db)
        absorbance = str(db.scalars(select(Unit.id).where(Unit.symbol == "AU")).one())
        targets = getattr(request, "param", None) or {
            "glucose": GRAMS_PER_LITRE,
            "od_600": absorbance,
            "temperature": CELSIUS,
        }
        metrics = db.scalars(select(MeasurementType).where(MeasurementType.code.in_(targets))).all()
        for metric in metrics:
            metric.is_reviewed = True
            metric.default_unit_id = UUID(targets[metric.code])
        db.flush()
        plan = PilotCataloguePlan.model_validate_json(
            json.dumps(
                {
                    "schema_version": 2,
                    "expected_catalogue_digest": catalogue_snapshot(*load_bounded_catalogue(db))[
                        "catalogue_digest"
                    ],
                    "reviewer": "Synthetic rate activation fixture",
                    "reviewed_at": "2026-10-01T00:00:00+00:00",
                    "metrics": [
                        {
                            "metric_id": str(metric.id),
                            "canonical_unit_id": targets[metric.code],
                            "absent_unit": "withhold",
                            "source_unit_ids": [targets[metric.code]],
                            "rationale": f"Synthetic approval of {metric.code}",
                        }
                        for metric in metrics
                    ],
                }
            )
        )
        register_pilot_plan(db, plan=plan, operator="fixture", activate=True)
        db.commit()
    yield engine
    engine.dispose()


def _state(engine):
    with Session(engine) as db:
        registration = db.get_one(
            PilotCatalogueRegistration, db.get_one(ActivePilotCataloguePlan, 1).registration_id
        )
        return {
            "units": db.scalar(select(func.count()).select_from(Unit)),
            "inverse_hour": db.scalar(select(Unit).where(Unit.symbol == "1/h")),
            "absorbance": str(db.scalar(select(Unit.id).where(Unit.symbol == "AU"))),
            "pins": {
                str(row.output_unit_id): row.numerator_unit_id and str(row.numerator_unit_id)
                for row in db.scalars(select(ScientificRateUnit))
            },
            "registrations": db.scalar(
                select(func.count()).select_from(PilotCatalogueRegistration)
            ),
            "active_plan": registration.plan,
            "codes": {
                str(metric.id): metric.code for metric in db.scalars(select(MeasurementType))
            },
            "audit_targets": sorted(
                db.scalars(select(AuditLog.target_type).where(AuditLog.actor == "Operator"))
            ),
        }


def _apply(engine):
    with Session(engine) as db:
        report = rate_activation.activate_rates(
            db, actor="Operator", reviewer="Reviewer", reviewed_at=REVIEWED_AT
        )
        db.commit()
    return report


def test_a_plan_cannot_be_registered_after_a_species_formula_edit(engine):
    plan = PilotCataloguePlan.model_validate_json(json.dumps(_state(engine)["active_plan"]))
    with Session(engine) as db:
        acetate = db.get_one(Species, "acetate")
        acetate.formula, acetate.charge = "C2H4O2", 0
        db.commit()

    with Session(engine) as db, pytest.raises(PlanRegistrationError) as refused:
        register_pilot_plan(db, plan=plan, operator="fixture", activate=True)

    assert [issue["code"] for issue in refused.value.report["issues"]] == ["catalogue_changed"]


def test_activation_pins_rates_and_extends_the_active_plan(engine):
    before = _state(engine)

    report = _apply(engine)

    after = _state(engine)
    inverse_hour = after["inverse_hour"]
    assert inverse_hour.base_unit_id is None
    assert after["units"] == before["units"] + 1
    assert after["pins"] == {GRAMS_PER_LITRE_HOUR: GRAMS_PER_LITRE, str(inverse_hour.id): None}
    assert after["registrations"] == before["registrations"] + 1
    assert after["audit_targets"] == [
        "pilot_catalogue_plan",
        "pilot_catalogue_plan",
        "scientific_rate_unit",
        "scientific_rate_unit",
        "unit",
    ]
    plan = after["active_plan"]
    assert plan["reviewer"] == "Reviewer"
    assert plan["rate_units"] == [
        {"output_unit_id": GRAMS_PER_LITRE_HOUR, "numerator_unit_id": GRAMS_PER_LITRE},
        {"output_unit_id": str(inverse_hour.id), "numerator_unit_id": None},
    ]
    rates = {
        after["codes"][metric["metric_id"]]: metric.get("rate_approvals")
        for metric in plan["metrics"]
    }
    assert rates["temperature"] is None
    [linear] = rates["glucose"]
    assert (linear["fit"], linear["input_basis"], linear["output_unit_id"]) == (
        "linear",
        {"unit_id": GRAMS_PER_LITRE, "dimensionless": False},
        GRAMS_PER_LITRE_HOUR,
    )
    assert "apparent rate" in linear["rationale"]
    [growth] = rates["od_600"]
    assert (growth["fit"], growth["input_basis"], growth["output_unit_id"]) == (
        "log_linear",
        {"unit_id": after["absorbance"], "dimensionless": False},
        str(inverse_hour.id),
    )
    assert "exponential window with positive values" in growth["rationale"]
    assert report["rate_approvals"] == {"glucose": "linear", "od_600": "log_linear"}
    assert report["not_in_active_plan"] == [
        "dry_cell_weight",
        "glycerol_conc",
        "lactose_conc",
        "methanol_conc",
        "penicillin_conc",
        "product_concentration",
        "viable_cell_density",
    ]
    assert (report["stale_observations_before"], report["stale_observations_after"]) == (0, 0)


def test_a_second_activation_refuses_and_changes_nothing(engine):
    _apply(engine)
    before = _state(engine)

    with pytest.raises(rate_activation.RateActivationError, match="already carries"):
        _apply(engine)

    after = _state(engine)
    assert (after["units"], after["pins"], after["registrations"]) == (
        before["units"],
        before["pins"],
        before["registrations"],
    )


def test_the_cli_without_apply_previews_and_rolls_back(
    engine, guarded_database, monkeypatch, capsys
):
    before = _state(engine)
    monkeypatch.setenv("MIGRATION_DATABASE_URL", guarded_database.migration_database_url)
    monkeypatch.setattr(
        sys, "argv", ["rate_activation", "--actor", "Operator", "--reviewer", "Reviewer"]
    )

    assert rate_activation.main() == 0

    preview = json.loads(capsys.readouterr().out)
    assert (preview["applied"], preview["inverse_hour_created"]) == (False, True)
    assert preview["pins_written"] == ["g/L/h", "1/h"]
    after = _state(engine)
    assert after["inverse_hour"] is None
    assert (after["units"], after["pins"], after["registrations"], after["active_plan"]) == (
        before["units"],
        {},
        before["registrations"],
        before["active_plan"],
    )


@pytest.mark.parametrize(
    "engine", [{"glucose": GRAMS_PER_LITRE, "temperature": CELSIUS}], indirect=True
)
def test_a_plan_without_biomass_metrics_pins_only_the_volumetric_rate(engine):
    report = _apply(engine)

    after = _state(engine)
    assert report["rate_approvals"] == {"glucose": "linear"}
    assert after["active_plan"]["rate_units"] == [
        {"output_unit_id": GRAMS_PER_LITRE_HOUR, "numerator_unit_id": GRAMS_PER_LITRE}
    ]
    assert after["pins"] == {
        GRAMS_PER_LITRE_HOUR: GRAMS_PER_LITRE,
        str(after["inverse_hour"].id): None,
    }


def test_a_unit_whose_symbol_normalizes_to_1_per_hour_blocks_creation(engine):
    with Session(engine) as db:
        db.add(Unit(symbol=" 1/h ", name="padded per hour", unit_type="inverse_time"))
        db.commit()
    before = _state(engine)

    with pytest.raises(rate_activation.RateActivationError, match="already claims"):
        _apply(engine)

    after = _state(engine)
    assert (after["units"], after["pins"], after["registrations"]) == (
        before["units"],
        {},
        before["registrations"],
    )


def test_an_active_plan_of_an_earlier_schema_counts_as_no_active_plan(engine):
    with Session(engine) as db:
        control = db.get_one(ActivePilotCataloguePlan, 1)
        current = db.get_one(PilotCatalogueRegistration, control.registration_id)
        earlier = PilotCatalogueRegistration(
            plan={**current.plan, "schema_version": 1},
            plan_digest="0" * 64,
            catalogue_digest=current.catalogue_digest,
            catalogue_epoch=current.catalogue_epoch,
            approved_catalogue=current.approved_catalogue,
            reviewer=current.reviewer,
            reviewed_at=current.reviewed_at,
            operator_actor=current.operator_actor,
            audit_log_id=current.audit_log_id,
        )
        db.add(earlier)
        db.flush()
        control.registration_id = earlier.id
        control.control_revision += 1
        db.commit()
    before = _state(engine)

    with pytest.raises(rate_activation.RateActivationError, match="No pilot plan is active"):
        _apply(engine)

    after = _state(engine)
    assert (after["units"], after["pins"], after["registrations"]) == (
        before["units"],
        {},
        before["registrations"],
    )
