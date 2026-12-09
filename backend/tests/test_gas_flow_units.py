"""A gas flow is stored in mol/h only through a unit that names its reference state (#2510)."""

from collections import Counter
from fractions import Fraction

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import MeasurementChannel, MeasurementType, Unit, UnitAlias
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.services.channel_fetch import fetch_stored_channels
from app.services.retained_unit_proof import reported_values_explain_channel
from app.services.unit_resolution import load_unit_resolver
from tests.channel_rules_fixtures import IGNORE, source_state, uploaded
from tests.layout_profile_fixtures import HOURS, document, value
from tests.unit_resolution_support import (
    GAS_UNITS,
    INGEST_WORKSPACE_ID,
    adopt_default_units,
    choose_mapping_and_reprocess,
    create_run,
    curated_codes,
    ingest,
    keyed,
    mapping_for,
    run_data_admission,
    stored_unit_values,
)
from tests.unit_resolution_support import gas_flow_ingest_env as gas_flow_ingest_env
from tests.upload_fixtures import (
    _approved_revision,
    _ingest,
    _staged,
    metric_rule,
)
from tests.upload_fixtures import (
    previewing as previewing,
)
from tests.upload_fixtures import (
    profiling as profiling,
)

pytestmark = pytest.mark.integration

NORMAL = "NL/min 0°C 1 atm"
STANDARD = "SL/min 20°C 1 atm"
STANDARD_100_KPA = "SL/min 20°C 100 kPa"
REFERENCES = {
    "mol/h",
    *(f"NL/{per} 0°C 1 atm" for per in ("min", "h")),
    *(
        f"SL/{per} {state}"
        for per in ("min", "h")
        for state in ("20°C 1 atm", "21.1°C 1 atm", "25°C 1 atm", "20°C 100 kPa")
    ),
}


def _choices(client, auth: str, code: str) -> set[str]:
    headers = {"Authorization": auth}
    canonical = client.get(f"/api/metrics/{code}", headers=headers).json()["default_unit_id"]
    units = {unit["id"]: unit for unit in client.get("/api/units", headers=headers).json()}

    def root(unit_id: str) -> str:
        while units[unit_id]["base_unit_id"] is not None:
            unit_id = units[unit_id]["base_unit_id"]
        return unit_id

    return {unit["symbol"] for unit in units.values() if root(unit["id"]) == root(canonical)}


@pytest.mark.parametrize(
    ("header", "stated"),
    [("Air Flow (L/min)", "L/min"), ("Airflow [Nl/min]", "Nl/min")],
    ids=["no-reference", "infors-normal-litres"],
)
def test_a_flow_header_without_a_reference_stops_at_unit_review_until_a_reference_is_chosen(
    gas_flow_ingest_env, client, header, stated
):
    run_id = create_run(f"flow-{stated}")
    detail = ingest(
        client,
        gas_flow_ingest_env,
        "flow.csv",
        f"Time (h),{header},pH\n0,1.0,7.0\n1,1.0,7.0\n",
        run_id,
    )

    mapping = mapping_for(run_id, header)
    assert (mapping.unit_resolution, mapping.unit_id, mapping.unit_symbol_raw) == (
        "explicit_unresolved",
        None,
        stated,
    )
    assert curated_codes(run_id) == {"ph"}
    assert detail["step_details"]["normalize"]["unresolved_units"]["columns"] == [
        {"column_name": header, "unit_symbol": stated, "row_count": 2, "reason": "unresolved"}
    ]
    assert _choices(client, gas_flow_ingest_env, "airflow_lpm") == REFERENCES

    choose_mapping_and_reprocess(
        client,
        gas_flow_ingest_env,
        run_id,
        header,
        detail["data_source_id"],
        {"unit_symbol": NORMAL},
    )

    units, flows = stored_unit_values(run_id, "airflow_lpm")
    assert units == {"mol/h"}
    assert flows == pytest.approx([2.67690] * 2, abs=5e-6)
    assert mapping_for(run_id, header).unit_resolution == "resolved"


@pytest.mark.parametrize(
    ("factor", "accepted"),
    [
        (Fraction(144_750_000_000, 3_481_978_166_381), True),
        (0.04157119693, True),
        (0.041571197, False),
    ],
    ids=["exact", "within-tolerance", "display-rounded"],
)
def test_pilot_proof_checks_the_operator_reference_at_one_part_per_billion(
    gas_flow_ingest_env, client, factor, accepted
):
    run_id = create_run("pilot flow proof")
    header = "Air Flow [sL/h]"
    detail = ingest(
        client,
        gas_flow_ingest_env,
        "flow.csv",
        f"Time (h),{header},pH\n0,1.0,7.0\n1,3.0,7.0\n",
        run_id,
    )
    choose_mapping_and_reprocess(
        client,
        gas_flow_ingest_env,
        run_id,
        header,
        detail["data_source_id"],
        {"unit_symbol": "SL/h 20°C 1 atm"},
    )
    mapping = mapping_for(run_id, header)
    assert (mapping.unit_symbol_raw, mapping.unit_origin) == ("sL/h", "mapping")

    with SessionLocal() as db:
        units = {unit.id: unit for unit in db.scalars(select(Unit))}
        metric = db.get_one(MeasurementType, mapping.measurement_type_id)
        canonical_unit_id, source_unit_id = metric.default_unit_id, mapping.unit_id
        assert canonical_unit_id is not None and source_unit_id is not None
        approval = PilotMetricApproval(
            metric_id=metric.id,
            canonical_unit_id=canonical_unit_id,
            absent_unit="withhold",
            source_unit_ids=[source_unit_id],
            rationale="Synthetic hourly flow proof",
        )
        resolver = load_unit_resolver(db)
        channel = db.scalars(
            select(MeasurementChannel).where(
                MeasurementChannel.metric_mapping_id == mapping.id,
            )
        ).one()

        channel.value = [float(value * factor) for value in (1, 3)]
        db.flush()
        chunks = fetch_stored_channels(
            db, INGEST_WORKSPACE_ID, run_ids=[run_id], metric_codes=["airflow_lpm"]
        )
        assert len(chunks) == 1
        assert (
            reported_values_explain_channel(
                chunks,
                mapping,
                approval,
                units=units,
                resolver=resolver,
                metric=metric,
            )
            is accepted
        )


@pytest.mark.parametrize("alias", ["sL/hr", "SL/h 20°C"])
def test_an_unqualified_hourly_flow_alias_still_requires_unit_review(
    gas_flow_ingest_env, client, alias
):
    with SessionLocal() as db:
        unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "SL/h 20°C 1 atm"))
        db.add(UnitAlias(alias=alias, unit_id=unit_id))
        db.commit()
    run_id = create_run("hourly alias")
    header = f"Air Flow [{alias}]"
    ingest(client, gas_flow_ingest_env, "flow.csv", f"Time (h),{header},pH\n0,1.0,7.0\n", run_id)

    mapping = mapping_for(run_id, header)
    assert (mapping.unit_resolution, mapping.unit_id, mapping.unit_symbol_raw) == (
        "explicit_unresolved",
        None,
        alias,
    )
    assert curated_codes(run_id) == {"ph"}


def test_a_flow_header_with_no_unit_waits_for_a_reference_while_another_metric_adopts_its_default(
    gas_flow_ingest_env, client
):
    run_id = create_run("flow-no-unit")
    detail = ingest(
        client,
        gas_flow_ingest_env,
        "bare.csv",
        "Time (h),Airflow,pH\n0,1.0,7.0\n1,1.0,7.0\n",
        run_id,
    )

    mapping = mapping_for(run_id, "Airflow")
    assert (mapping.unit_resolution, mapping.unit_id, mapping.unit_symbol_raw) == (
        "explicit_unresolved",
        None,
        None,
    )
    assert curated_codes(run_id) == {"ph"}
    assert detail["step_details"]["normalize"]["unresolved_units"]["columns"] == [
        {"column_name": "Airflow", "unit_symbol": None, "row_count": 2, "reason": "unresolved"}
    ]
    assert mapping_for(run_id, "pH").unit_resolution == "absent_default"
    assert stored_unit_values(run_id, "ph") == ({"pH"}, [7.0, 7.0])
    assert _choices(client, gas_flow_ingest_env, "airflow_lpm") == REFERENCES

    choose_mapping_and_reprocess(
        client,
        gas_flow_ingest_env,
        run_id,
        "Airflow",
        detail["data_source_id"],
        {"unit_symbol": NORMAL},
    )

    units, flows = stored_unit_values(run_id, "airflow_lpm")
    assert units == {"mol/h"}
    assert flows == pytest.approx([101325 * 60 / (8.314462618 * 273.15 * 1000)] * 2, rel=1e-12)


def test_one_litre_per_minute_is_the_molar_flow_of_its_reference_state(gas_flow_ingest_env, client):
    flows = {}
    for symbol in (NORMAL, STANDARD, STANDARD_100_KPA):
        run_id = create_run(f"reference-{symbol}")
        header = f"Air Flow ({symbol})"
        ingest(
            client,
            gas_flow_ingest_env,
            "reference.csv",
            f"Time (h),{header}\n0,1.0\n1,1.0\n",
            run_id,
        )
        assert mapping_for(run_id, header).unit_origin == "header"
        units, (flow, again) = stored_unit_values(run_id, "airflow_lpm")
        assert (units, flow) == ({"mol/h"}, again)
        flows[symbol] = flow

    assert flows == pytest.approx(
        {NORMAL: 2.67690, STANDARD: 2.49427, STANDARD_100_KPA: 2.46165}, abs=5e-6
    )
    assert flows[NORMAL] / flows[STANDARD] == pytest.approx(24.055 / 22.414, rel=1e-5)


def test_a_bare_flow_resolves_to_no_metric_and_a_sampler_flow_is_stored_as_one(
    gas_flow_ingest_env, client
):
    run_id = create_run("sampler-flow")
    header = f"({STANDARD})"
    detail = ingest(
        client,
        gas_flow_ingest_env,
        "sampler.csv",
        f"Time (h),Flow {header},Sampler Flow {header},pH\n0,1.0,0.1,7.0\n1,1.0,0.1,7.0\n",
        run_id,
    )
    assert mapping_for(run_id, f"Flow {header}").measurement_type_id is None
    assert mapping_for(run_id, f"Sampler Flow {header}").measurement_type_id is None

    choose_mapping_and_reprocess(
        client,
        gas_flow_ingest_env,
        run_id,
        f"Sampler Flow {header}",
        detail["data_source_id"],
        {"measurement_type_code": "analyser_sample_flow"},
    )

    assert mapping_for(run_id, f"Flow {header}").measurement_type_id is None
    assert curated_codes(run_id) == {"analyser_sample_flow", "ph"}
    units, flows = stored_unit_values(run_id, "analyser_sample_flow")
    assert (units, flows) == ({"mol/h"}, pytest.approx([0.249427] * 2, abs=5e-6))
    metric = client.get(
        "/api/metrics/analyser_sample_flow", headers={"Authorization": gas_flow_ingest_env}
    )
    assert (
        metric.json()["display_name"],
        metric.json()["quantity_kind"],
        metric.json()["species"],
    ) == ("Analyzer sample flow", "analyser_sample_flow", None)


@pytest.mark.parametrize("header", ["Air Flow (setpoint)", "Air Flow (LPM) SP"])
def test_a_setpoint_header_cannot_enter_measured_airflow_through_unit_review(
    gas_flow_ingest_env, client, header
):
    run_id = create_run("setpoint review")
    measured_header = "Air Flow [NL/min 0°C 1 atm]"
    ingest(
        client,
        gas_flow_ingest_env,
        "flow.csv",
        f"Time (h),{header},{measured_header},pH\n0,1.0,2.0,7.0\n",
        run_id,
    )
    measured = mapping_for(run_id, measured_header)
    with SessionLocal() as db:
        assert db.get_one(MeasurementType, measured.measurement_type_id).code == "airflow_lpm"
    assert mapping_for(run_id, header).measurement_type_id is None

    response = client.patch(
        f"/api/metric-mappings/{mapping_for(run_id, header).id}",
        json={"unit_symbol": "NL/min 0°C 1 atm", "confirm": True},
        headers=keyed({"Authorization": gas_flow_ingest_env}),
    )
    assert response.status_code == 422, response.text
    assert stored_unit_values(run_id, "airflow_lpm") == (
        {"mol/h"},
        pytest.approx([5.353804], abs=1e-6),
    )
    admitted, _ = run_data_admission(client, gas_flow_ingest_env, run_id)
    assert admitted["airflow_lpm"] == pytest.approx([5.353804], abs=1e-6)


FLOW, SETPOINT = f"Air Flow ({STANDARD})", f"Air Flow SP ({STANDARD})"
SETPOINT_CSV = f"Time (h),{FLOW},{SETPOINT}\n0,1.0,1.2\n1,1.0,1.2\n".encode()
SETPOINT_LAYOUT = document(["Time (h)", FLOW, SETPOINT], [HOURS, value(), value()])


def _under_rules(client, headers, name: str, setpoint_rule: dict) -> dict:
    adopt_default_units(GAS_UNITS)
    staged_id = _staged(client, headers, "gas.csv", SETPOINT_CSV)
    rules = {FLOW: metric_rule("airflow_lpm", STANDARD), SETPOINT: setpoint_rule}
    _, revision_id = _approved_revision(
        client, headers, staged_id, SETPOINT_LAYOUT, name=name, channels=rules
    )
    job_id = uploaded(client, headers, revision_id, SETPOINT_CSV)
    _ingest()
    return source_state(job_id)


def test_a_setpoint_is_stored_under_the_setpoint_metric_or_not_at_all(profiling, client):
    headers = profiling.session()

    setpoint = metric_rule("airflow_setpoint", STANDARD)
    bound = _under_rules(client, headers, "Setpoint bound", setpoint)
    ignored = _under_rules(client, headers, "Setpoint ignored", IGNORE)

    assert bound["mappings"][SETPOINT] == ("profile", "airflow_setpoint", STANDARD, False, None)
    assert bound["rows"]["curated"] == Counter({FLOW: 2, SETPOINT: 2})
    assert stored_unit_values(bound["run_id"], "airflow_setpoint")[1] == pytest.approx(
        [1.2 * 2.49427] * 2, abs=1e-5
    )
    assert stored_unit_values(bound["run_id"], "airflow_lpm")[1] == pytest.approx(
        [2.49427] * 2, abs=5e-6
    )
    assert ignored["mappings"][SETPOINT] == ("profile", None, None, False, "setpoint")
    assert ignored["rows"]["curated"] == Counter({FLOW: 2})
    assert curated_codes(ignored["run_id"]) == {"airflow_lpm"}
