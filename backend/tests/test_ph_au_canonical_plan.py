"""The 2026-10-27 bootstrap plan gives a catalogue the pH and AU units a pilot plan adopts."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.adopt_canonical_units import CanonicalUnitPlan, adopt_canonical_units, main
from app.db.database import SessionLocal
from app.db.seeds.runner import seed_metrics
from app.models.domain import MeasurementType, Unit, UnitAlias
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.pilot_catalogue_plans import active_plan, register_pilot_plan
from app.services.scientific_catalog import unit_evidence_fingerprints
from tests.factories.catalogue_metrics import catalog_state

PLAN = Path(__file__).resolve().parents[2] / "docs/ops/canonical-unit-plan-20261027.json"
PREVIOUS_PLAN = PLAN.with_name("canonical-unit-plan-20260905.json")
QUANTITY_PLAN = PLAN.with_name("canonical-unit-plan-20261127.json")


def _adopt(plan: CanonicalUnitPlan) -> dict:
    with SessionLocal() as db:
        report = adopt_canonical_units(db, plan, actor="bootstrap plan test", apply=True)
        db.commit()
    return report


def _file(path: Path) -> CanonicalUnitPlan:
    return CanonicalUnitPlan.model_validate_json(path.read_text())


def _defaults(*codes: str) -> dict[str, str]:
    with SessionLocal() as db:
        return dict(
            db.query(MeasurementType.code, Unit.symbol)
            .join(Unit, Unit.id == MeasurementType.default_unit_id)
            .filter(MeasurementType.code.in_(codes))
        )


def _bootstrap() -> None:
    with SessionLocal() as db:
        seed_metrics(db)
    _adopt(_file(PREVIOUS_PLAN))


@pytest.mark.integration
def test_the_plans_apply_in_bootstrap_order_and_the_second_repeats_as_a_no_op(requires_postgres):
    _bootstrap()

    report = _adopt(_file(PLAN))

    assert report["catalog_changes"] == [
        {"code": "amino_acids", "unit": "g/L"},
        {"code": "amino_acids_delivered", "unit": "kg"},
        {"code": "od_600", "unit": "AU"},
        {"code": "ph", "unit": "pH"},
        {"code": "sampled_volume", "unit": "L"},
    ]
    assert _defaults("ph", "od_600") == {"od_600": "AU", "ph": "pH"}
    assert _adopt(_file(PLAN))["catalog_changes"] == []


def _catalogue() -> dict[str, tuple[UUID | None, int]]:
    with SessionLocal() as db:
        return {
            metric.code: (metric.default_unit_id, metric.current_version)
            for metric in db.scalars(select(MeasurementType))
        }


def _start(monkeypatch, *plans: Path, apply: bool = True) -> None:
    for plan in plans:
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "adopt_canonical_units",
                "--plan",
                str(plan),
                "--actor",
                "Dev",
                *(["--apply"] if apply else []),
                "--fill",
            ],
        )
        main()


@pytest.mark.integration
def test_filling_the_plans_on_every_start_changes_the_catalogue_once(
    requires_postgres, monkeypatch
):
    with SessionLocal() as db:
        seed_metrics(db)
    starts = []
    for _ in range(2):
        _start(monkeypatch, PREVIOUS_PLAN, PLAN, QUANTITY_PLAN)
        starts.append(_catalogue())

    assert starts[0] == starts[1]
    assert [code for code, (unit, _) in starts[0].items() if unit is None] == ["foam_proxy"]
    with pytest.raises(ValueError, match="airflow_lpm already has another canonical unit"):
        _adopt(_file(PREVIOUS_PLAN))


@pytest.mark.integration
def test_bootstrap_applies_quantity_and_gas_defaults(requires_postgres, monkeypatch):
    with SessionLocal() as db:
        seed_metrics(db)

    _start(monkeypatch, PREVIOUS_PLAN, PLAN, QUANTITY_PLAN)

    assert _defaults(
        "airflow_lpm",
        "inlet_ar_percent",
        "ar_percent",
        "broth_density",
        "o2_uptake_total",
        "co2_release_total",
        "acid_bottle_mass",
        "base_bottle_mass",
        "feed_bottle_mass",
        "vessel_our",
        "vessel_cer",
    ) == {
        "airflow_lpm": "mol/h",
        "inlet_ar_percent": "%",
        "ar_percent": "%",
        "broth_density": "g/L",
        "o2_uptake_total": "kg",
        "co2_release_total": "kg",
        "acid_bottle_mass": "kg",
        "base_bottle_mass": "kg",
        "feed_bottle_mass": "kg",
        "vessel_our": "mol/h",
        "vessel_cer": "mol/h",
    }


@pytest.mark.integration
def test_filling_keeps_a_unit_set_before_the_plans_and_makes_the_replacements_they_name(
    requires_postgres, monkeypatch
):
    with SessionLocal() as db:
        seed_metrics(db)
    _adopt(
        CanonicalUnitPlan(
            workspace_scope="all",
            units={"glucose": "mg/L", "od_600": "1", "ph": "1"},
        )
    )

    _start(monkeypatch, PREVIOUS_PLAN, PLAN, QUANTITY_PLAN)

    assert _defaults("airflow_lpm", "glucose", "od_600", "ph") == {
        "airflow_lpm": "mol/h",
        "glucose": "mg/L",
        "od_600": "AU",
        "ph": "pH",
    }


@pytest.fixture
def legacy_airflow_default(requires_postgres):
    with SessionLocal() as db:
        airflow = db.scalars(select(MeasurementType).filter_by(code="airflow_lpm")).one()
        airflow.default_unit_id = db.scalar(select(Unit.id).filter_by(symbol="SL/min 20°C 1 atm"))
        db.commit()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("target", "replaces", "refusal"),
    [
        ("%", {}, "airflow_lpm requires mol/h"),
        ("mol/h", {}, "airflow_lpm already has another canonical unit"),
        (
            "mol/h",
            {"airflow_lpm": "NL/min 0°C 1 atm"},
            "airflow_lpm already has another canonical unit",
        ),
    ],
    ids=["non-molar-target", "missing-replacement", "wrong-replacement"],
)
def test_filling_refuses_an_unreviewed_gas_default_before_other_assignments(
    legacy_airflow_default, monkeypatch, tmp_path, target, replaces, refusal
):
    plan = CanonicalUnitPlan(
        workspace_scope="all", units={"airflow_lpm": target, "glucose": "g/L"}, replaces=replaces
    )
    path = tmp_path / "plan.json"
    path.write_text(plan.model_dump_json())
    before = catalog_state()

    with pytest.raises(ValueError, match=refusal):
        _start(monkeypatch, path)

    assert _defaults("airflow_lpm", "glucose") == {"airflow_lpm": "SL/min 20°C 1 atm"}
    assert catalog_state() == before


@pytest.mark.integration
def test_filling_defers_airflow_until_a_plan_names_its_legacy_unit(
    legacy_airflow_default, monkeypatch, tmp_path, capsys
):
    _start(monkeypatch, PREVIOUS_PLAN)
    assert _defaults("airflow_lpm") == {"airflow_lpm": "SL/min 20°C 1 atm"}
    capsys.readouterr()

    plan = CanonicalUnitPlan(
        workspace_scope="all",
        units={"airflow_lpm": "mol/h"},
        replaces={"airflow_lpm": "SL/min 20°C 1 atm"},
    )
    path = tmp_path / "plan.json"
    path.write_text(plan.model_dump_json())

    _start(monkeypatch, path, apply=False)
    preview = json.loads(capsys.readouterr().out)
    assert preview["catalog_changes"] == [
        {"code": "airflow_lpm", "unit": "mol/h", "replaced": "SL/min 20°C 1 atm"}
    ]
    assert _defaults("airflow_lpm") == {"airflow_lpm": "SL/min 20°C 1 atm"}

    _start(monkeypatch, path)
    assert _defaults("airflow_lpm") == {"airflow_lpm": "mol/h"}


@pytest.mark.integration
def test_adoption_refuses_a_non_molar_default_for_gas_flow(requires_postgres):
    before = catalog_state()
    plan = CanonicalUnitPlan(workspace_scope="all", units={"airflow_lpm": "%"})

    with pytest.raises(ValueError, match="airflow_lpm.*mol/h"):
        _adopt(plan)

    assert _defaults("airflow_lpm") == {}
    assert catalog_state() == before


@pytest.mark.integration
@pytest.mark.parametrize(
    ("units", "replaces", "refusal"),
    [
        ({"not_a_metric": "g/L"}, {}, "Unknown metric codes: not_a_metric"),
        ({"glucose": "g/L"}, {"glocuse": "1"}, "Replacements need a target unit: glocuse"),
    ],
    ids=["unknown-metric", "replacement-without-target"],
)
def test_filling_still_refuses_a_plan_the_adoption_refuses(
    requires_postgres, monkeypatch, tmp_path, units, replaces, refusal
):
    with SessionLocal() as db:
        seed_metrics(db)
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"workspace_scope": "all", "units": units, "replaces": replaces}))

    with pytest.raises(ValueError, match=refusal):
        _start(monkeypatch, plan)
    assert _defaults("glucose") == {}


@pytest.mark.integration
def test_the_plan_replaces_a_unit_1_it_names_and_refuses_any_other_unit(requires_postgres):
    _bootstrap()
    _adopt(CanonicalUnitPlan(workspace_scope="all", units={"od_600": "%", "ph": "1"}))

    with pytest.raises(ValueError, match="od_600 already has another canonical unit"):
        _adopt(_file(PLAN))
    assert _defaults("ph", "od_600") == {"od_600": "%", "ph": "1"}

    _adopt(
        CanonicalUnitPlan(workspace_scope="all", units={"od_600": "1"}, replaces={"od_600": "%"})
    )
    report = _adopt(_file(PLAN))

    changes = {change["code"]: change for change in report["catalog_changes"]}
    assert (changes["ph"], changes["od_600"]) == (
        {"code": "ph", "unit": "pH", "replaced": "1"},
        {"code": "od_600", "unit": "AU", "replaced": "1"},
    )
    assert _defaults("ph", "od_600") == {"od_600": "AU", "ph": "pH"}


@pytest.mark.integration
def test_a_pilot_plan_adopting_ph_and_au_registers_and_activates_on_the_bootstrapped_catalogue(
    requires_postgres,
):
    _bootstrap()
    _adopt(_file(PLAN))
    rules = {"ph": "adopt_canonical", "od_600": "adopt_canonical", "glucose": "withhold"}
    with SessionLocal() as db:
        metrics = db.scalars(select(MeasurementType)).all()
        approved = [metric for metric in metrics if metric.code in rules]
        for metric in approved:
            metric.is_reviewed = True
        db.flush()
        plan = PilotCataloguePlan(
            schema_version=2,
            expected_catalogue_digest=catalogue_snapshot(
                metrics, db.scalars(select(Unit)).all(), db.scalars(select(UnitAlias)).all()
            )["catalogue_digest"],
            reviewer="Bootstrap plan fixture",
            reviewed_at=datetime.now(timezone.utc),
            metrics=[
                {
                    "metric_id": metric.id,
                    "canonical_unit_id": metric.default_unit_id,
                    "absent_unit": rules[metric.code],
                    "source_unit_ids": [metric.default_unit_id],
                    "rationale": f"{metric.code}: synthetic bootstrap approval",
                }
                for metric in approved
            ],
        )
        registration, report = register_pilot_plan(
            db, plan=plan, operator="bootstrap plan test", activate=True
        )
        db.commit()
        assert report["ready"], report["issues"]
        assert active_plan(db).registration.id == registration.id
        adopted = unit_evidence_fingerprints(db).adopt_canonical
        symbols = {
            metric.code: db.get(Unit, metric.default_unit_id).symbol
            for metric in approved
            if str(metric.id) in adopted
        }
    assert symbols == {"od_600": "AU", "ph": "pH"}
