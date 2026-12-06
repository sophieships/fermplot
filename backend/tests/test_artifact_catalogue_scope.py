"""Catalogue freshness and coherence of saved evidence."""

from uuid import uuid4

import pytest
from alembic.script import ScriptDirectory
from psycopg.errors import CheckViolation
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import (
    ArtifactDependency,
    MeasurementChannel,
    MeasurementType,
    Unit,
    UnitAlias,
)
from app.services import artifact_timeseries
from tests.artifact_fixtures import (
    _created_artifact,
    _detail,
    _kpi_spec,
    _table_spec,
    _timeseries_spec,
)
from tests.artifact_fixtures import artifact_study as artifact_study
from tests.artifact_fixtures import series_study as series_study
from tests.artifact_graph_fixtures import _INSERT_MANIFEST, _seed_domain
from tests.migration_fixtures import DIGEST, _alembic, alembic_config
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.migration_fixtures import migration_database as migration_database
from tests.report_publication_fixtures import _artifact, _pin, _place, _publish, _published
from tests.report_publication_fixtures import study as study

pytestmark = pytest.mark.integration


def _edit_other_metric(study, spelling="Unrelated metric spelling"):
    with Session(study.engine) as db, db.begin():
        other = db.scalars(
            select(MeasurementType)
            .where(MeasurementType.id != study.catalogue["metric_id"])
            .order_by(MeasurementType.code)
            .limit(1)
        ).one()
        other.alternative_names = [spelling]


def _add_titer_alias(study):
    with Session(study.engine) as db, db.begin():
        db.add(UnitAlias(unit_id=study.catalogue["unit_id"], alias="titer concentration"))


def _assert_freshness(study, artifact_id, reasons):
    freshness = _detail(study, artifact_id)["artifact"]["freshness"]
    assert freshness["data_state"] == ("stale" if reasons else "fresh")
    assert freshness["reasons"] == reasons


@pytest.mark.core
def test_timeseries_and_published_report_follow_the_consumed_catalogue(study):
    chart, head = _artifact(study, _timeseries_spec(study))
    items = [_pin("chart", chart, head)]
    _place(study, items)
    publication_id = _published(study, items).json()["result"]["id"]

    def source_status():
        read = study.client.get(f"/api/report-publications/{publication_id}")
        assert read.status_code == 200, read.text
        return read.json()["publication"]["source_status"]

    _edit_other_metric(study)
    _assert_freshness(study, chart["id"], [])
    assert source_status()["source_state"] == "current"

    _add_titer_alias(study)
    _assert_freshness(study, chart["id"], ["catalogue_changed"])
    assert source_status() == {
        "source_state": "newer",
        "definition_state": "current",
        "evidence_state": "current",
        "reasons": ["catalogue_changed"],
    }


def test_timeseries_pins_the_source_unit_tree_when_it_differs_from_the_default(series_study):
    study = series_study
    source_unit_id = uuid4()
    with Session(study.engine) as db, db.begin():
        db.add(
            Unit(
                id=source_unit_id,
                symbol="mmol/L-test",
                name="Molar source concentration",
                unit_type="amount_concentration",
            )
        )
        db.flush()
        channels = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id.in_(study.run_ids))
        )
        for channel in channels:
            channel.source_unit_id = source_unit_id
            channel.source_value = list(channel.value)

    chart, head = _artifact(study, _timeseries_spec(study))
    assert head["payload"]["series"]
    _assert_freshness(study, chart["id"], [])
    with Session(study.engine) as db, db.begin():
        db.add(UnitAlias(unit_id=source_unit_id, alias="molar source spelling"))
    _assert_freshness(study, chart["id"], ["catalogue_changed"])


@pytest.mark.parametrize("change_shared_scope", [False, True])
def test_publication_compares_shared_metric_scopes_across_epochs(study, change_shared_scope):
    first, first_head = _artifact(study, _timeseries_spec(study))
    if change_shared_scope:
        _add_titer_alias(study)
    else:
        _edit_other_metric(study)
    second, second_head = _artifact(study, {**_timeseries_spec(study), "title": "Later chart"})
    assert first_head["payload"]["catalogue_epoch"] != second_head["payload"]["catalogue_epoch"]

    items = [_pin("first", first, first_head), _pin("second", second, second_head)]
    _place(study, items)
    response = _publish(study, items)
    if change_shared_scope:
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == {
            "code": "publication_items_incoherent",
            "identities": ["catalogue"],
        }
    else:
        assert response.status_code == 201, response.text
        publication_id = response.json()["result"]["id"]
        read = study.client.get(f"/api/report-publications/{publication_id}")
        assert read.status_code == 200, read.text
        edition = read.json()["manifest"]
        assert [item["payload"]["catalogue_epoch"] for item in edition["items"]] == [
            first_head["payload"]["catalogue_epoch"],
            second_head["payload"]["catalogue_epoch"],
        ]
        assert (
            edition["evidence"]["catalog_fingerprint"]
            == second_head["payload"]["catalog_fingerprint"]
        )


def test_publication_compares_scopes_only_over_the_same_unit_trees(study):
    first, first_head = _artifact(study, _timeseries_spec(study))
    source_unit_id = uuid4()
    with Session(study.engine) as db, db.begin():
        db.add(
            Unit(
                id=source_unit_id,
                symbol="mmol/L-report",
                name="Molar report concentration",
                unit_type="amount_concentration",
            )
        )
        db.flush()
        channels = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.run_id.in_(study.run_ids))
        )
        for channel in channels:
            channel.source_unit_id = source_unit_id
            channel.source_value = list(channel.value)
    second, second_head = _artifact(study, {**_timeseries_spec(study), "title": "Source chart"})
    _assert_freshness(study, first["id"], [])
    _assert_freshness(study, second["id"], [])

    items = [_pin("first", first, first_head), _pin("second", second, second_head)]
    _place(study, items)
    response = _publish(study, items)
    assert response.status_code == 201, response.text


@pytest.mark.core
def test_prepared_evidence_gets_catalogue_freshness_from_its_cells(artifact_study):
    study = artifact_study
    table = _created_artifact(study, _table_spec(study))
    kpi = _created_artifact(study, _kpi_spec(study))

    _edit_other_metric(study)
    for artifact_id in (table, kpi):
        _assert_freshness(study, artifact_id, [])

    _add_titer_alias(study)
    matrix = study.client.get(f"/api/experiments/{study.experiment_id}/matrix")
    assert matrix.status_code == 200, matrix.text
    cells = [cell for row in matrix.json()["rows"] for cell in row["cells"]]
    assert cells and all(cell["freshness_reasons"] == ["catalogue_changed"] for cell in cells)
    for artifact_id in (table, kpi):
        _assert_freshness(study, artifact_id, ["catalogue_changed"])


def test_epoch_only_run_edges_keep_epoch_freshness_until_recapture(series_study, monkeypatch):
    study = series_study
    series_edges = artifact_timeseries._series_edges

    def legacy_edges(db, workspace_id, prepared):
        edges, sources, _ = series_edges(db, workspace_id, prepared)
        for edge in edges:
            if edge["edge_kind"] == "run":
                del edge["catalogue_scopes"]
                edge["catalogue_epoch"] = prepared.catalogue_epoch
        return edges, sources, {}

    with monkeypatch.context() as legacy:
        legacy.setattr(artifact_timeseries, "_series_edges", legacy_edges)
        artifact_id = _created_artifact(study, _timeseries_spec(study))
    _assert_freshness(study, artifact_id, [])
    _edit_other_metric(study)
    _assert_freshness(study, artifact_id, ["catalogue_changed"])

    refreshed = study.client.post(
        f"/api/artifacts/{artifact_id}/refresh",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": study.etag(artifact_id)},
        json={"preparation": "inline"},
    )
    assert refreshed.status_code == 200, refreshed.text
    _edit_other_metric(study, "A later spelling for the unrelated metric")
    _assert_freshness(study, artifact_id, [])


def _add_manifest(connection, graph):
    connection.execute(
        _INSERT_MANIFEST,
        {
            "id": graph.manifest_id,
            "workspace_id": graph.workspace_id,
            "manifest_kind": "series_selection:v1",
            "root_sha256": DIGEST,
            "selection": '{"schema_version": 1}',
            "edge_count": 1,
        },
    )


def test_database_refuses_catalogue_scopes_on_an_acquisition_edge(migrated_engine):
    with migrated_engine.begin() as connection:
        graph = _seed_domain(connection)
        _add_manifest(connection, graph)
        edge = ArtifactDependency.__table__.insert().values(
            manifest_id=graph.manifest_id,
            ordinal=0,
            workspace_id=graph.workspace_id,
            edge_kind="acquisition",
            run_id=graph.run_id,
            acquisition_id=graph.acquisition_id,
        )
        with pytest.raises(IntegrityError) as refused, connection.begin_nested():
            connection.execute(edge.values(catalogue_scopes={str(uuid4()): DIGEST}))
        assert isinstance(refused.value.orig, CheckViolation)
        connection.execute(edge)


def test_migration_preserves_epoch_only_edges_through_a_round_trip(migration_database):
    target, engine = migration_database
    script = ScriptDirectory.from_config(alembic_config(target.migration_database_url))
    previous = script.get_revision("head").down_revision
    assert isinstance(previous, str)
    installed = _alembic(target, "upgrade", previous)
    assert installed.returncode == 0, installed.stderr

    with engine.begin() as connection:
        graph = _seed_domain(connection)
        _add_manifest(connection, graph)
        epoch = connection.scalar(text("SELECT revision FROM scientific_catalog_epoch"))
        connection.execute(
            text(
                "INSERT INTO artifact_dependencies"
                " (manifest_id, ordinal, workspace_id, edge_kind, run_id, data_revision, catalogue_epoch)"
                " VALUES (:manifest_id, 0, :workspace_id, 'run', :run_id, 0, :epoch)"
            ),
            {
                "manifest_id": graph.manifest_id,
                "workspace_id": graph.workspace_id,
                "run_id": graph.run_id,
                "epoch": epoch,
            },
        )

    for operation, revision in (("upgrade", "head"), ("downgrade", previous), ("upgrade", "head")):
        result = _alembic(target, operation, revision)
        assert result.returncode == 0, result.stderr
        with engine.connect() as connection:
            edge = (
                connection.execute(
                    text("SELECT * FROM artifact_dependencies WHERE manifest_id = :id"),
                    {"id": graph.manifest_id},
                )
                .mappings()
                .one()
            )
            assert edge["catalogue_epoch"] == epoch
            if operation == "upgrade":
                assert edge["catalogue_scopes"] is None
