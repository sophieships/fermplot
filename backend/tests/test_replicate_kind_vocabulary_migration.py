"""Revision replicate_vocab_20261123_01 renames the stored replicate kinds of design units."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "species_revisions_20261127_01"

_EXPERIMENT = (
    "INSERT INTO experiments (id, workspace_id, name) "
    "SELECT :experiment, id, 'Replicated' FROM workspaces ORDER BY slug LIMIT 1"
)
_UNIT = (
    "INSERT INTO experiment_design_units "
    "(id, workspace_id, experiment_id, position, replicate_kind, replicate_group) "
    "SELECT :unit, workspace_id, id, :position, :kind, :group "
    "FROM experiments WHERE id = :experiment"
)
_REFUSED = ("23514", "chk_experiment_design_units_replicate_kind")


def _kinds(engine) -> dict:
    with engine.connect() as connection:
        return dict(
            connection.execute(text("SELECT id, replicate_kind FROM experiment_design_units")).all()
        )


def test_stored_replicate_kinds_are_renamed_in_place_and_back(guarded_database):
    target = prepared_target(guarded_database, "replicate_vocab", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        experiment = uuid4()
        independent, grouped, unspecified = uuid4(), uuid4(), uuid4()
        with engine.begin() as connection:
            connection.execute(text(_EXPERIMENT), {"experiment": experiment})
            for position, (unit, kind, group) in enumerate(
                [
                    (independent, "biological", None),
                    (grouped, "technical", "G1"),
                    (unspecified, "unspecified", None),
                ],
                start=1,
            ):
                connection.execute(
                    text(_UNIT),
                    {
                        "unit": unit,
                        "position": position,
                        "kind": kind,
                        "group": group,
                        "experiment": experiment,
                    },
                )

        upgrade = _alembic(target, "upgrade", "head")
        assert upgrade.returncode == 0, upgrade.stderr
        assert _kinds(engine) == {
            independent: "independent",
            grouped: "grouped",
            unspecified: "unspecified",
        }
        refused = {
            "unit": uuid4(),
            "position": 4,
            "kind": "technical",
            "group": None,
            "experiment": experiment,
        }
        assert _refused(engine, _UNIT, refused) == _REFUSED

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        assert _kinds(engine) == {
            independent: "biological",
            grouped: "technical",
            unspecified: "unspecified",
        }
        again = _alembic(target, "upgrade", "head")
        assert again.returncode == 0, again.stderr
        assert _kinds(engine) == {
            independent: "independent",
            grouped: "grouped",
            unspecified: "unspecified",
        }
    finally:
        engine.dispose()
