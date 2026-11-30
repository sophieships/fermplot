"""A populated upgrade preserves retained values and only records provable channels."""

import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import prepared_target

pytestmark = pytest.mark.integration
BACKEND_ROOT = Path(__file__).resolve().parents[1]
OBSERVATIONS = ("measurements_raw", "measurements_normalized", "measurements", "assay_results")
RETAINED = (
    *OBSERVATIONS,
    "samples",
    "sample_imports",
    "curation_actions",
    "data_sources",
    "metric_mappings",
)


def _alembic(target, *arguments):
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=target.child_environment(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _snapshot(connection, table):
    return {
        (row["id"] if "id" in row else (row["sample_id"], row["ingestion_job_id"])): dict(row)
        for row in connection.execute(text(f"SELECT * FROM {table}")).mappings()
    }


def test_populated_upgrade_preserves_values_and_unresolved_origins(guarded_database):
    target = prepared_target(guarded_database, "acquisition", "study_planning_20260905_01")
    engine = create_engine(target.migration_database_url)
    ids = {
        name: uuid4()
        for name in (
            "workspace",
            "run",
            "metric",
            "sample",
            "source",
            "assay_a",
            "assay_b",
            "unknown",
            "job",
            "unknown_job",
            "synthetic_sample",
            "manual",
            "projected",
            "synthetic",
            "unresolved",
            "action",
        )
    }
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO workspaces (id,slug,name) VALUES (:workspace,'acquisition','Upgrade')"
                ),
                ids,
            )
            connection.execute(
                text("INSERT INTO runs (id,workspace_id,name) VALUES (:run,:workspace,'Run')"), ids
            )
            connection.execute(
                text(
                    "INSERT INTO measurement_types (id,code,name) VALUES (:metric,'probe','Probe')"
                ),
                ids,
            )
            for source, kind in (
                ("source", "timeseries"),
                ("unknown", "timeseries"),
                ("assay_a", "assay"),
                ("assay_b", "assay"),
            ):
                connection.execute(
                    text("""
                    INSERT INTO data_sources (id,workspace_id,run_id,source_type,source_kind)
                    VALUES (:id,:workspace,:run,'csv_upload',:kind)
                """),
                    {**ids, "id": ids[source], "kind": kind},
                )
            connection.execute(
                text("""
                UPDATE data_sources SET origin_provenance = 'relative_frame' WHERE id = :source
            """),
                ids,
            )
            connection.execute(
                text(
                    "INSERT INTO ingestion_jobs (id,data_source_id,status,completed_at) VALUES (:job,:source,'completed',CURRENT_TIMESTAMP)"
                ),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO ingestion_jobs (id,data_source_id,status,completed_at)
                VALUES (:unknown_job,:unknown,'completed',CURRENT_TIMESTAMP)
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO measurements_raw (job_id,data_source_id,row_index,column_name,value_numeric)
                VALUES (:unknown_job,:unknown,0,'Unknown coordinates',99)
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO metric_mappings (data_source_id,column_name,measurement_type_id,resolution_method,is_confirmed)
                VALUES (:source,'Probe A',:metric,'manual',true)
            """),
                ids,
            )
            curated_ids = []
            for row_index, channel, time_hours, value in (
                (0, "Probe A", 0, 1),
                (1, "Probe A", 2, 3),
                (0, "Probe B", 1, 100),
                (1, "Probe B", 3, 200),
            ):
                row = {
                    **ids,
                    "raw": uuid4(),
                    "norm": uuid4(),
                    "curated": uuid4(),
                    "index": row_index,
                    "channel": channel,
                    "time": time_hours,
                    "value": value,
                }
                curated_ids.append(row["curated"])
                connection.execute(
                    text("""
                    INSERT INTO measurements_raw (id,job_id,data_source_id,row_index,column_name,time_hours,ts_utc,value_numeric)
                    VALUES (:raw,:job,:source,:index,:channel,:time,
                            TIMESTAMPTZ '2025-01-01 00:00:00+00' + :time * interval '1 hour',:value)
                """),
                    row,
                )
                connection.execute(
                    text("""
                    INSERT INTO measurements_normalized (id,raw_measurement_id,job_id,data_source_id,measurement_type_id,time_hours,value_numeric)
                    VALUES (:norm,:raw,:job,:source,:metric,:time,:value)
                """),
                    row,
                )
                connection.execute(
                    text("""
                    INSERT INTO measurements (id,workspace_id,run_id,measurement_type_id,normalized_measurement_id,ingestion_job_id,time_hours,value_numeric)
                    VALUES (:curated,:workspace,:run,:metric,:norm,:job,:time,:value)
                """),
                    row,
                )
            connection.execute(
                text(
                    "INSERT INTO samples (id,run_id,sample_code,sample_time_hours) VALUES (:sample,:run,'S1',0)"
                ),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO samples (id,run_id,sample_code,sample_time_hours)
                VALUES (:synthetic_sample,:run,'S2',0)
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO sample_imports (sample_id,ingestion_job_id,data_source_id)
                VALUES (:sample,:job,:source)
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO assay_results (id,sample_id,run_id,data_source_id,measurement_type_id,value_numeric,method,metadata)
                VALUES (:synthetic,:synthetic_sample,:run,:source,:metric,1,'synthetic_csv',
                        '{"synthetic": true, "column_name": "Probe A"}')
            """),
                ids,
            )
            for source in ("assay_a", "assay_b"):
                connection.execute(
                    text("""
                    INSERT INTO assay_results (sample_id,run_id,data_source_id,measurement_type_id,value_numeric)
                    VALUES (:sample,:run,:id,:metric,5)
                """),
                    {**ids, "id": ids[source]},
                )
            connection.execute(
                text("""
                INSERT INTO assay_results (id,sample_id,run_id,data_source_id,measurement_type_id,measurement_id,value_numeric)
                VALUES (:projected,:sample,:run,:source,:metric,:curated,1)
            """),
                {**ids, "curated": curated_ids[0]},
            )
            connection.execute(
                text("""
                INSERT INTO assay_results (id,sample_id,run_id,measurement_type_id,value_numeric)
                VALUES (:manual,:sample,:run,:metric,6)
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO measurements (id,workspace_id,measurement_type_id,time_hours,value_numeric,metadata)
                VALUES (:unresolved,:workspace,:metric,7,42,'{"retained": true}')
            """),
                ids,
            )
            connection.execute(
                text("""
                INSERT INTO curation_actions (id,workspace_id,action_type,actor,affected_measurement_ids,before_state,after_state)
                VALUES (:action,:workspace,'edit_value','Original actor',CAST(:targets AS jsonb),'{"value": 1}','{"value": 2}')
            """),
                {**ids, "targets": json.dumps([str(curated_ids[0])])},
            )
            before = {table: _snapshot(connection, table) for table in RETAINED}
        _alembic(target, "upgrade", "acquisition_identity_20260905_01")
        with engine.connect() as connection:
            for table in RETAINED:
                after = _snapshot(connection, table)
                assert after.keys() == before[table].keys()
                for row_id, row in before[table].items():
                    assert {key: after[row_id][key] for key in row} == row
            acquisitions = _snapshot(connection, "acquisitions")
            assert len(acquisitions) == 4
            assert all(row["identity_status"] == "legacy_proven" for row in acquisitions.values())
            assert all(
                row["instrument_label"]
                is row["channel_label"]
                is row["technical_replicate_label"]
                is None
                for row in acquisitions.values()
            )
            segments = _snapshot(connection, "acquisition_source_segments")
            assert len(segments) == 4
            assert all(
                "column_position" not in row["segment_metadata"] for row in segments.values()
            )
            curated = _snapshot(connection, "measurements")
            first = curated[curated_ids[0]]
            assert first["acquisition_id"] == curated[curated_ids[1]]["acquisition_id"]
            assert first["acquisition_id"] != curated[curated_ids[2]]["acquisition_id"]
            assert (
                curated[curated_ids[2]]["acquisition_id"]
                == curated[curated_ids[3]]["acquisition_id"]
            )
            assert curated[ids["unresolved"]]["acquisition_id"] is None
            assert first["observation_origin"] == {
                "kind": "source_cell",
                "data_source_id": str(ids["source"]),
                "row_index": 0,
                "column_name": "Probe A",
            }
            origin = acquisitions[first["acquisition_id"]]["native_origin"]
            assert origin == {
                "schema_version": 1,
                "kind": "source_relative",
                "data_source_id": str(ids["source"]),
            }
            assays = _snapshot(connection, "assay_results")
            assert assays[ids["manual"]]["acquisition_id"] is None
            synthetic = assays[ids["synthetic"]]
            assert synthetic["acquisition_id"] == first["acquisition_id"]
            assert synthetic["observation_origin"] == {
                "kind": "assay_result",
                "data_source_id": str(ids["source"]),
                "sample_id": str(ids["synthetic_sample"]),
                "measurement_type_id": str(ids["metric"]),
            }
            unknown_raw = [
                row
                for row in _snapshot(connection, "measurements_raw").values()
                if row["data_source_id"] == ids["unknown"]
            ]
            assert len(unknown_raw) == 1 and unknown_raw[0]["acquisition_id"] is None
            assert assays[ids["projected"]]["acquisition_id"] == first["acquisition_id"]
            assert assays[ids["projected"]]["observation_origin"] == first["observation_origin"]
            imported = [
                row
                for row in assays.values()
                if row["data_source_id"] in (ids["assay_a"], ids["assay_b"])
            ]
            assert len({row["acquisition_id"] for row in imported}) == 2
            assert all(
                acquisitions[row["acquisition_id"]]["native_origin"]
                == {"schema_version": 1, "kind": "sample_collection"}
                for row in imported
            )
        _alembic(target, "upgrade", "head")
        _alembic(target, "check")
    finally:
        engine.dispose()
