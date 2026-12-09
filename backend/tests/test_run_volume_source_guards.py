"""Database constraints on run volume sources."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


_RUN = (
    "INSERT INTO runs (id, workspace_id, name, status) "
    "SELECT :run, id, 'volume', 'completed' FROM workspaces ORDER BY slug LIMIT 1"
)
_METRIC = (
    "INSERT INTO measurement_types (id, code, name, quantity_kind) "
    "VALUES (:metric, 'volume_guard_mass', 'Broth mass', 'vessel_mass')"
)
_EVAPORATION_METRIC = (
    "INSERT INTO measurement_types (id, code, name, quantity_kind, species) "
    "VALUES (:metric, 'volume_guard_evaporation', 'Evaporated water', "
    "'cumulative_amount_removed', 'water')"
)
_DECLARE = (
    "INSERT INTO run_volume_sources (workspace_id, run_id, source, reading, metric_id, "
    "broth_mass_tared, density_form, density_g_per_l, density_start_hours, "
    "density_end_hours, density_source, gas_and_evaporation, evaporation_metric_id, "
    "evaporation_g_per_h, evaporation_source, principal_id, actor_name, declared_at) "
    "SELECT workspace_id, id, CAST(:source AS text), :reading, "
    "(SELECT id FROM measurement_types WHERE code = CASE WHEN :source = 'weight_over_density' "
    "THEN 'volume_guard_mass' ELSE 'vessel_volume' END), :tared, :form, :g_per_l, "
    ":start, :end, :density_source, :gas_and_evaporation, "
    ":evaporation_metric, :evaporation_rate, :evaporation_source, "
    ":principal, 'tester', now() FROM runs WHERE id = :run RETURNING run_id"
)
_NONE = {
    "reading": None,
    "tared": None,
    "form": None,
    "g_per_l": None,
    "start": None,
    "end": None,
    "density_source": None,
    "gas_and_evaporation": None,
    "evaporation_metric": None,
    "evaporation_rate": None,
    "evaporation_source": None,
}
_CONSTANT = {
    **_NONE,
    "source": "weight_over_density",
    "tared": True,
    "form": "constant",
    "g_per_l": 1070.0,
    "density_source": "Supplier sheet",
}
_MEASURED = {**_CONSTANT, "source": "measured", "reading": "ungassed_volume", "tared": None}
_RATE = {"evaporation_rate": 1.5, "evaporation_source": "Condensate trap"}


_REFUSED = (
    ({**_NONE, "source": "measured"}, "chk_run_volume_sources_reading"),
    ({**_CONSTANT, "tared": False}, "chk_run_volume_sources_tared"),
    (
        {**_NONE, "source": "weight_over_density", "tared": True},
        "chk_run_volume_sources_density_form",
    ),
    ({**_CONSTANT, "density_source": " "}, "chk_run_volume_sources_density_source"),
    ({**_CONSTANT, "start": 0.0}, "chk_run_volume_sources_density_fields"),
    (
        {**_CONSTANT, "form": "value", "density_source": None, "start": 5.0, "end": 4.0},
        "chk_run_volume_sources_density_range",
    ),
    (
        {**_CONSTANT, "source": "controller", "tared": None},
        "chk_run_volume_sources_density_form",
    ),
    ({**_NONE, **_RATE, "source": "controller"}, "chk_run_volume_sources_evaporation"),
)


def test_the_table_refuses_an_incomplete_declaration_and_keeps_one_per_run(migrated_engine):
    engine = migrated_engine
    run = uuid4()
    with engine.begin() as connection:
        connection.execute(text(_METRIC), {"metric": uuid4()})
        connection.execute(text(_RUN), {"run": run})
        connection.execute(text(_DECLARE), {**_CONSTANT, "run": run, "principal": uuid4()})

    refused = [
        _refused(engine, _DECLARE, {**declaration, "run": run, "principal": uuid4()})
        for declaration, _ in _REFUSED
    ]
    second = _refused(engine, _DECLARE, {**_CONSTANT, "run": run, "principal": uuid4()})

    assert refused == [("23514", constraint) for _, constraint in _REFUSED]
    assert second == ("23505", "uq_run_volume_sources_run")


@pytest.mark.parametrize(
    "declaration",
    [
        {**_MEASURED, "g_per_l": 0},
        {
            **_NONE,
            "source": "reconstructed",
            "form": "value",
            "g_per_l": -1,
            "start": 0,
            "end": 5,
            "gas_and_evaporation": "not_counted",
        },
    ],
    ids=["measured-zero-density", "reconstructed-negative-density"],
)
def test_the_table_refuses_non_positive_density(migrated_engine, declaration):
    run = uuid4()
    with migrated_engine.begin() as connection:
        connection.execute(text(_RUN), {"run": run})

    assert _refused(
        migrated_engine, _DECLARE, {**declaration, "run": run, "principal": uuid4()}
    ) == (
        "23514",
        "chk_run_volume_sources_density_positive",
    )


@pytest.mark.parametrize(
    "declaration", [_MEASURED, _CONSTANT], ids=["measured", "weight_over_density"]
)
def test_the_table_accepts_density_with_either_evaporation_form(migrated_engine, declaration):
    evaporation_metric = uuid4()
    with migrated_engine.begin() as connection:
        connection.execute(text(_METRIC), {"metric": uuid4()})
        connection.execute(text(_EVAPORATION_METRIC), {"metric": evaporation_metric})
        for evaporation in ({"evaporation_metric": evaporation_metric}, _RATE):
            run = uuid4()
            connection.execute(text(_RUN), {"run": run})
            inserted = connection.execute(
                text(_DECLARE), {**declaration, **evaporation, "run": run, "principal": uuid4()}
            )
            assert inserted.scalar_one() == run
