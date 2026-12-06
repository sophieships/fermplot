"""Check migrated readings against fresh ingestion and verify catalog history."""

from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import create_engine, select, text

from app.db.database import SessionLocal
from app.models.domain import (
    AssayResult,
    Measurement,
    MeasurementChannel,
    MeasurementType,
    Role,
    User,
    WorkspaceMembership,
)
from app.schemas.auth import Principal
from app.services import ingestion_pipeline
from app.services.quality_rules import RuleEngine
from app.services.unit_conversion import NonFiniteValueError
from tests.migration_fixtures import _alembic, prepared_target
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    adopt_default_units,
    create_run,
    ingest,
    keyed,
    normalized_rows,
    prepare_ingest_env,
)
from tests.upload_fixtures import channel_parity

pytestmark = pytest.mark.integration

PREVIOUS = "analysis_conventions_20261205_01"


@pytest.fixture
def historical_catalog(requires_postgres, monkeypatch, tmp_path):
    key = prepare_ingest_env(monkeypatch, tmp_path)
    with SessionLocal() as db:
        for code, lo, hi in (("do", 0, 200), ("ph", 0, 14), ("temperature", 10, 40)):
            metric = db.scalars(select(MeasurementType).where(MeasurementType.code == code)).one()
            metric.valid_range_min, metric.valid_range_max = Decimal(lo), Decimal(hi)
            metric.quality_rules = [
                rule for rule in metric.quality_rules if rule["rule"] != "threshold"
            ]
        db.commit()
    return key


@pytest.fixture
def client(historical_catalog, monkeypatch, api_client):
    """Use a workspace member to stage ingestion and curation at head."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    with SessionLocal() as db:
        user = User(email="quality-migration@example.test", display_name="Quality scientist")
        db.add(user)
        db.flush()
        db.add(
            WorkspaceMembership(
                workspace_id=INGEST_WORKSPACE_ID,
                user_id=user.id,
                role_id=db.scalar(select(Role.id).where(Role.name == "scientist")),
            )
        )
        actor = Principal.from_user(user, [])
        db.commit()
    return api_client(principal=actor, lifespan=False)


def _upgrade(target):
    result = _alembic(target, "upgrade", "head")
    assert result.returncode == 0, result.stderr


def _replay_backfill(target):
    result = _alembic(target, "downgrade", PREVIOUS)
    assert result.returncode == 0, result.stderr
    _upgrade(target)


def _ingest_timeseries(client, key, content):
    run = create_run("Quality migration input")
    detail = ingest(client, key, "quality-migration.csv", content, run)
    assert detail["status"] == "completed", detail
    return run, UUID(detail["id"])


def _legacy_rule_removal(original):
    def evaluate(self, points, metric, configs):
        flags = original(self, points, metric, configs)
        for entry in flags:
            entry["removes_reading"] = entry["flag"]["severity"] in {"warn", "error"}
        return flags

    return evaluate


def _stored_points(job_id):
    with SessionLocal() as db:
        channels, curated = channel_parity(db, job_id)
        assert channels == curated
        chunks = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.ingestion_job_id == job_id)
        ).all()
        return {
            (chunk.column_name, point[0]): (point[4], point[5])
            for chunk in chunks
            for point in channels[(chunk.acquisition_source_segment_id, chunk.chunk_no)]["points"]
        }


def _normalized_quality(run, column):
    return [(row.quality, row.validation_flags) for row in normalized_rows(run, column)]


def test_advisory_and_obsolete_range_flags_match_fresh_ingestion(
    client, historical_catalog, guarded_database, monkeypatch
):
    key = historical_catalog
    content = "Time (h),pH,DO (%),Temperature (C),Glucose (g/L)\n"
    content += "".join(f"{i},7,250,50,{-0.2 if i == 0 else 2}\n" for i in range(50))
    content += (
        "50,15,1100,160,2\n51,7,250,50,2\n51,7,250,50,2\n"
        "52,-1,250,-10,2\n53,7,250,-300,2\n54,7,-5,50,2\n"
    )
    with monkeypatch.context() as patch:
        patch.setattr(RuleEngine, "evaluate", _legacy_rule_removal(RuleEngine.evaluate))
        old_run, old_job = _ingest_timeseries(client, key, content)
    old_points = _stored_points(old_job)
    assert old_points[("DO (%)", 0)][0] == "suspect"
    assert old_points[("DO (%)", 0)][1][0]["params"] == {"value": 250, "max": 200}
    assert old_points[("DO (%)", 55)][0] == "suspect"
    assert [flag["rule"] for flag in old_points[("DO (%)", 55)][1]] == ["below_range"]
    assert old_points[("pH", 0)][0] == "suspect"
    assert old_points[("pH", 50)][0] == old_points[("pH", 53)][0] == "suspect"
    assert all(old_points[("Temperature (C)", row)][0] == "suspect" for row in (50, 53, 54))

    _replay_backfill(guarded_database)
    fresh_run, fresh_job = _ingest_timeseries(client, key, content)
    points = _stored_points(old_job)
    assert points == _stored_points(fresh_job)
    for column in ("pH", "DO (%)", "Temperature (C)", "Glucose (g/L)"):
        assert _normalized_quality(old_run, column) == _normalized_quality(fresh_run, column)
    assert points[("DO (%)", 0)] == ("good", None)
    quality, flags = points[("DO (%)", 50)]
    assert quality == "good"
    assert [flag["rule"] for flag in flags] == ["spike", "above_threshold"]
    assert flags[-1] == {
        "rule": "above_threshold",
        "severity": "warn",
        "message": "Above pure oxygen at the calibration pressure",
        "params": {"value": 1100, "max": 477},
    }
    assert points[("Temperature (C)", 0)] == ("good", None)
    assert points[("pH", 0)][0] == "good"
    assert points[("pH", 0)][1][0]["rule"] == "flatline"
    for column, row, rule, params, message in (
        ("DO (%)", 55, "below_threshold", {"value": -5, "min": 0}, "Below the calibrated zero"),
        ("pH", 50, "above_threshold", {"value": 15, "max": 14}, "Outside the supported pH range"),
        ("pH", 53, "below_threshold", {"value": -1, "min": 0}, "Outside the supported pH range"),
        (
            "Temperature (C)",
            50,
            "above_threshold",
            {"value": 160, "max": 150},
            "Outside the supported process temperature range",
        ),
        (
            "Temperature (C)",
            53,
            "below_threshold",
            {"value": -10, "min": -5},
            "Outside the supported process temperature range",
        ),
    ):
        assert points[(column, row)] == (
            "good",
            [{"rule": rule, "severity": "warn", "message": message, "params": params}],
        )
    quality, flags = points[("Temperature (C)", 54)]
    assert quality == "suspect"
    assert [(flag["rule"], flag["params"]) for flag in flags] == [
        ("below_range", {"value": -300, "min": -273.15}),
        ("below_threshold", {"value": -300, "min": -5}),
    ]
    assert points[("Glucose (g/L)", 0)][0] == "suspect"
    assert points[("DO (%)", 51)][0] == "suspect"
    assert [flag["rule"] for flag in points[("DO (%)", 51)][1]] == ["duplicate_timestamp"]


@pytest.mark.parametrize(
    ("code", "column", "at_bound", "outside", "flag_rule"),
    (
        ("do", "DO (%)", 477, 1100, "above_threshold"),
        ("do", "DO (%)", 0, -5, "below_threshold"),
        ("ph", "pH", 0, -1, "below_threshold"),
    ),
)
def test_threshold_backfill_adds_flags_to_previously_flagless_readings(
    client, historical_catalog, guarded_database, code, column, at_bound, outside, flag_rule
):
    with SessionLocal() as db:
        metric = db.scalars(select(MeasurementType).where(MeasurementType.code == code)).one()
        metric.quality_rules = [{"rule": "spike", "params": {"window": 5}, "severity": "warn"}]
        db.commit()
    content = f"Time (h),{column}\n0,{at_bound}\n2,{outside}\n"
    old_run, old_job = _ingest_timeseries(client, historical_catalog, content)
    assert _normalized_quality(old_run, column) == [("good", None), ("good", None)]
    assert _stored_points(old_job) == {(column, i): ("good", None) for i in range(2)}

    _replay_backfill(guarded_database)
    fresh_run, fresh_job = _ingest_timeseries(client, historical_catalog, content)
    points = _stored_points(old_job)
    assert points == _stored_points(fresh_job)
    assert _normalized_quality(old_run, column) == _normalized_quality(fresh_run, column)
    assert points[(column, 0)] == ("good", None)
    quality, flags = points[(column, 1)]
    assert quality == "good"
    assert [(flag["rule"], flag["severity"]) for flag in flags] == [(flag_rule, "warn")]


@pytest.mark.parametrize(
    ("column", "value", "curated"),
    (
        ("Glucose (furlongs)", 2, False),
        ("Glucose (°C)", 2, False),
        ("Glucose (mg/L)", 2000, True),
        ("pH", 7, True),
    ),
)
def test_unit_faults_match_fresh_ingestion(
    client, historical_catalog, guarded_database, monkeypatch, column, value, curated
):
    key = historical_catalog
    adopt_default_units({"glucose": "g/L"})
    content = f"Time (h),{column}\n" + "".join(f"{index},{value}\n" for index in range(50))
    if column == "Glucose (mg/L)":

        def fail_conversion(*args, **kwargs):
            raise NonFiniteValueError("Synthetic non-finite conversion")

        monkeypatch.setattr(ingestion_pipeline, "normalize_value", fail_conversion)
    if column == "pH":
        monkeypatch.setattr(
            ingestion_pipeline.IngestionPipeline,
            "_resolve_target_unit",
            lambda self, metric, source, resolver: (
                source,
                {"unit_normalized": False, "unit_normalization_error": "Unavailable unit"},
            ),
        )

    old_run, old_job = _ingest_timeseries(client, key, content)
    assert all(
        row.norm_metadata is not None and row.norm_metadata["unit_normalized"] is False
        for row in normalized_rows(old_run, column)
    )
    _replay_backfill(guarded_database)
    fresh_run, fresh_job = _ingest_timeseries(client, key, content)
    normalized = _normalized_quality(old_run, column)
    assert normalized == _normalized_quality(fresh_run, column)
    assert [quality for quality, _ in normalized] == ["suspect"] * 50
    points = _stored_points(old_job)
    assert points == _stored_points(fresh_job)
    assert len(points) == (50 if curated else 0)
    assert all(quality == "suspect" for quality, _ in points.values())
    if column == "pH":
        assert all(flags[0]["rule"] == "flatline" for _, flags in normalized)


def test_suspect_assay_quality_matches_fresh_ingestion(
    client, historical_catalog, guarded_database
):
    key = historical_catalog
    content = (
        "sample_code,sample_time_hours,analyte,value,unit,quality\n"
        "S-1,0,glucose,4.2,g/L,suspect\n"
        "S-2,1,glucose,3.1,g/L,bad\n"
    )

    def load_assays():
        run = create_run("Assay migration")
        result = ingest(client, key, "assays.csv", content, run, file_kind="assay")
        assert result["status"] == "completed", result
        return UUID(run)

    historical = load_assays()
    _replay_backfill(guarded_database)
    fresh = load_assays()
    with SessionLocal() as db:
        for run in (historical, fresh):
            assert db.execute(
                select(AssayResult.quality, AssayResult.validation_flags)
                .where(AssayResult.run_id == run)
                .order_by(AssayResult.value_numeric.desc())
            ).all() == [("suspect", None), ("bad", None)]


def test_quality_overrides_match_fresh_ingestion_after_migration(
    client, historical_catalog, guarded_database, monkeypatch
):
    key = historical_catalog
    content = "Time (h),pH\n" + "".join(f"{index},7\n" for index in range(50))

    def mark_and_read(run):
        headers = {"X-Api-Key": key}

        def listing():
            result = client.get("/api/data/normalized", params={"run_id": run}, headers=headers)
            assert result.status_code == 200, result.text
            return {row["row_index"]: row for row in result.json()["measurements"]}

        readings = listing()
        for index, action in enumerate(("mark-suspect", "mark-invalid")):
            point = {
                key: readings[index][key] for key in ("data_source_id", "column_name", "row_index")
            }
            result = client.post(
                f"/api/curation/measurements/{action}",
                json={"points": [point], "reason": "Probe review"},
                headers=keyed(headers),
            )
            assert result.status_code == 200, result.text

        def read_quality():
            rows = listing()
            return [
                (rows[i]["quality"], rows[i]["curated_quality"], rows[i]["validation_flags"])
                for i in range(3)
            ]

        return read_quality

    with monkeypatch.context() as patch:
        patch.setattr(RuleEngine, "evaluate", _legacy_rule_removal(RuleEngine.evaluate))
        historical, _ = _ingest_timeseries(client, key, content)
    before = mark_and_read(historical)
    assert [quality for quality, _, _ in before()] == ["suspect"] * 3
    _replay_backfill(guarded_database)
    fresh, _ = _ingest_timeseries(client, key, content)
    migrated = before()
    assert migrated == mark_and_read(fresh)()
    assert [(quality, curated) for quality, curated, _ in migrated] == [
        ("good", "suspect"),
        ("good", "bad"),
        ("good", "good"),
    ]


def test_upgrade_versions_changed_bounds_and_keeps_unlinked_quality(guarded_database):
    target = prepared_target(guarded_database, "physical_ranges", PREVIOUS)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO measurement_types (code, name, valid_range_min, valid_range_max)
                VALUES ('do', 'Dissolved oxygen', 0, 200), ('ph', 'Acidity', 0, 14),
                       ('temperature', 'Temperature', 10, 40), ('vessel_our', 'Vessel OUR', 0, NULL),
                       ('vessel_cer', 'Vessel CER', 0, NULL), ('yield', 'Yield', 0, NULL),
                       ('productivity', 'Productivity', 0, NULL)
            """)
            )
            legacy = connection.execute(
                text("""
                WITH run AS (
                    INSERT INTO runs (workspace_id, name)
                    SELECT id, 'Unlinked measurement' FROM workspaces ORDER BY slug LIMIT 1
                    RETURNING id, workspace_id
                )
                INSERT INTO measurements
                    (run_id, workspace_id, measurement_type_id, time_hours, value_numeric, quality)
                SELECT run.id, run.workspace_id, m.id, 0, 250, 'suspect'
                FROM run CROSS JOIN measurement_types m WHERE m.code = 'do'
                RETURNING id
            """)
            ).scalar_one()
        upgraded = _alembic(target, "upgrade", "quality_rules_20261205_01")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            history = connection.execute(
                text("""
                SELECT m.code, m.current_version, m.valid_range_min, m.valid_range_max,
                       v.version, v.snapshot -> 'valid_range_min', v.snapshot -> 'valid_range_max',
                       a.after_json -> 'valid_range_min', a.after_json -> 'valid_range_max'
                FROM measurement_types m
                LEFT JOIN metric_revisions v ON v.measurement_type_id = m.id
                LEFT JOIN audit_logs a ON a.target_type = 'metric' AND a.target_id = m.id::text
                ORDER BY m.code
            """)
            ).all()
            assert (
                connection.scalar(select(Measurement.quality).where(Measurement.id == legacy))
                == "suspect"
            )
            old_rules, new_rules, stored_rules = connection.execute(
                text("""
                SELECT v.snapshot -> 'quality_rules', a.after_json -> 'quality_rules', m.quality_rules
                FROM measurement_types m
                JOIN metric_revisions v ON v.measurement_type_id = m.id
                JOIN audit_logs a ON a.target_type = 'metric' AND a.target_id = m.id::text
                WHERE m.code = 'do'
            """)
            ).one()
            assert old_rules == []
            assert (
                new_rules
                == stored_rules
                == [
                    {"rule": "range", "params": {}, "severity": "warn"},
                    {
                        "rule": "threshold",
                        "params": {"min": 0, "message": "Below the calibrated zero"},
                        "severity": "warn",
                    },
                    {
                        "rule": "threshold",
                        "params": {
                            "max": 477,
                            "message": "Above pure oxygen at the calibration pressure",
                        },
                        "severity": "warn",
                    },
                ]
            )
        assert history == [
            ("do", 2, None, None, 1, 0, 200, None, None),
            ("ph", 2, None, None, 1, 0, 14, None, None),
            ("productivity", 2, None, None, 1, 0, None, None, None),
            ("temperature", 2, Decimal("-273.15"), None, 1, 10, 40, -273.15, None),
            ("vessel_cer", 2, None, None, 1, 0, None, None, None),
            ("vessel_our", 2, None, None, 1, 0, None, None, None),
            ("yield", 2, None, None, 1, 0, None, None, None),
        ]
    finally:
        engine.dispose()
