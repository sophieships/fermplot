"""Revision organisms_20261127_01 moves a run's organism string onto the catalogue columns."""

import json

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text

from app.db.corpus.organisms import CORPUS_ORGANISMS
from tests.migration_fixtures import _alembic, alembic_config, prepared_target

pytestmark = pytest.mark.integration

_OTHER_KEYS = {"program": "Upstream", "scale_l": 2.0, "tags": ["probe"]}


def _revisions(target) -> tuple[str, str]:
    scripts = ScriptDirectory.from_config(alembic_config(target.migration_database_url))
    (script,) = [
        script for script in scripts.walk_revisions() if script.path.endswith("_organisms.py")
    ]
    return script.revision, script.down_revision


def _insert_run(connection, workspace_id, name: str, metadata: dict | list | str) -> str:
    return str(
        connection.execute(
            text(
                "INSERT INTO runs (workspace_id, name, metadata) "
                "VALUES (:workspace_id, :name, CAST(:metadata AS jsonb)) RETURNING id"
            ),
            {"workspace_id": workspace_id, "name": name, "metadata": json.dumps(metadata)},
        ).scalar_one()
    )


def _runs(engine, *columns: str) -> dict[str, tuple]:
    selected = ", ".join(("metadata", "data_revision", "updated_at", *columns))
    with engine.connect() as connection:
        return {
            str(row[0]): tuple(row[1:])
            for row in connection.execute(text(f"SELECT id, {selected} FROM runs"))
        }


def test_upgrade_moves_each_corpus_string_and_downgrade_writes_it_back(guarded_database):
    revision, previous = _revisions(guarded_database)
    target = prepared_target(guarded_database, "organisms", previous)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            workspace_id = connection.execute(
                text("SELECT id FROM workspaces ORDER BY id LIMIT 1")
            ).scalar_one()
            corpus = {
                _insert_run(
                    connection, workspace_id, organism, {**_OTHER_KEYS, "organism": organism}
                ): organism
                for organism in CORPUS_ORGANISMS
            }
            unknown = _insert_run(
                connection, workspace_id, "Unknown", {**_OTHER_KEYS, "organism": "E. coli"}
            )
            keyless = _insert_run(connection, workspace_id, "Keyless", _OTHER_KEYS)
            not_objects = [
                _insert_run(connection, workspace_id, "Scalar", "organism"),
                _insert_run(connection, workspace_id, "Array", ["organism", 1]),
            ]
        before = _runs(engine)

        upgrade = _alembic(target, "upgrade", revision)
        assert upgrade.returncode == 0, upgrade.stderr

        after = _runs(engine, "organism_code", "strain")
        for run_id, organism in corpus.items():
            assert after[run_id] == (
                _OTHER_KEYS,
                *before[run_id][1:],
                *CORPUS_ORGANISMS[organism],
            ), organism
        assert after[unknown] == (_OTHER_KEYS, *before[unknown][1:], None, None)
        for run_id in (keyless, *not_objects):
            assert after[run_id] == (*before[run_id], None, None)
        with engine.begin() as connection:
            assert connection.execute(text("SELECT count(*) FROM organisms")).scalar_one() == 21
            other_pairs = {
                _insert_run(connection, workspace_id, "Yarrowia", _OTHER_KEYS): (
                    "yarrowia_lipolytica",
                    "W29",
                    "Yarrowia lipolytica W29",
                ),
                _insert_run(connection, workspace_id, "Bare coli", _OTHER_KEYS): (
                    "escherichia_coli",
                    None,
                    "Escherichia coli",
                ),
            }
            for run_id, (code, strain, _string) in other_pairs.items():
                connection.execute(
                    text("UPDATE runs SET organism_code = :code, strain = :strain WHERE id = :id"),
                    {"code": code, "strain": strain, "id": run_id},
                )
            connection.execute(
                text(
                    "INSERT INTO audit_logs (actor, action, target_type, target_id) "
                    "VALUES ('probe', 'update', 'organism', 'escherichia_coli')"
                )
            )

        downgrade = _alembic(target, "downgrade", previous)
        assert downgrade.returncode == 0, downgrade.stderr

        restored = _runs(engine)
        for run_id in (*corpus, keyless, *not_objects):
            assert restored[run_id] == before[run_id]
        assert restored[unknown][0] == _OTHER_KEYS
        for run_id, (_code, _strain, string) in other_pairs.items():
            assert restored[run_id][0] == {**_OTHER_KEYS, "organism": string}
    finally:
        engine.dispose()
