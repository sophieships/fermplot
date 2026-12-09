"""Treatment order and statistics captured from designed studies."""

from decimal import Decimal

import pytest

from tests.artifact_fixtures import (
    _created_artifact,
    _detail,
    _kpi_spec,
    _put,
    _table_query,
    author_response,
    prepare_artifact_study,
)
from tests.artifact_fixtures import series_study as series_study

pytestmark = pytest.mark.integration


def _design(study, names, treatments, blocks):
    client, experiment_id = study.client, study.experiment_id
    root = f"/api/experiments/{experiment_id}"
    factors = _put(
        client,
        experiment_id,
        "factors",
        {
            "factors": [
                {"name": name, "kind": "numeric", "dimensionless": True, "position": position}
                for position, name in enumerate(names, start=1)
            ]
        },
    )
    assert factors.status_code == 200, factors.text
    factors_by_name = {
        item["name"]: item["id"] for item in client.get(root + "/factors").json()["factors"]
    }
    units = client.get(root + "/design-units").json()["units"]
    blocked = _put(
        client,
        experiment_id,
        "design-units",
        {
            "units": [
                {"id": unit["id"], "block_label": block}
                for unit, block in zip(units, blocks, strict=True)
            ]
        },
    )
    assert blocked.status_code == 200, blocked.text
    conditions = _put(
        client,
        experiment_id,
        "conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": factors_by_name[name],
                    "kind": "planned",
                    "value_numeric": level,
                }
                for unit, treatment in zip(units, treatments, strict=True)
                for name, level in zip(names, treatment, strict=True)
            ]
        },
    )
    assert conditions.status_code == 200, conditions.text


@pytest.mark.parametrize("series_study", [((1, 2, 3),) * 7], indirect=True)
def test_response_capture_orders_all_rows_by_factors_block_and_run_before_paging(
    series_study, tmp_path
):
    study = series_study
    _design(
        study,
        ("Temperature", "IPTG"),
        (("10", "2"), ("2", "10"), ("2", "2"), ("2", "2"), ("2", "2"), ("10", "1"), ("2", "2")),
        ("A", "A", "B", "A", "A", "B", "B"),
    )
    author_response(study, tmp_path)
    spec = {"kind": "response_table:v1", "title": "Designed response table"}
    ordered = [str(study.run_ids[index]) for index in (3, 4, 2, 6, 1, 5, 0)]

    for pagination, expected in (({}, ordered), ({"offset": 1, "limit": 3}, ordered[1:4])):
        artifact = _created_artifact(study, {**spec, "query": _table_query(study, **pagination)})
        matrix = _detail(study, artifact)["head_materialization"]["payload"]["matrix"]
        assert [column["factor_name"] for column in matrix["factor_columns"]] == [
            "Temperature",
            "IPTG",
        ]
        assert [row["id"] for row in matrix["rows"]] == expected


@pytest.mark.parametrize(
    "series_study", [tuple((i, i + 2, i + 4) for i in range(12))], indirect=True
)
def test_treatment_kpi_matches_the_results_summary_for_each_setpoint(series_study, tmp_path):
    study = series_study
    setpoints = ("3", "0.5", "5", "1.5") * 3
    _design(
        study,
        ("Methanol setpoint",),
        [(level,) for level in setpoints],
        ("1",) * 4 + ("2",) * 4 + ("3",) * 4,
    )
    prepare_artifact_study(study, tmp_path)
    artifact = _created_artifact(
        study, _kpi_spec(study, query=_table_query(study, limit=2), by_treatment=True)
    )
    payload = _detail(study, artifact)["head_materialization"]["payload"]
    treatments = payload["treatments"]

    assert [Decimal(group["levels"][0]["level"]) for group in treatments] == sorted(
        set(map(Decimal, setpoints))
    )
    for group in treatments:
        [level] = group["levels"]
        assert level["factor_name"] == "Methanol setpoint"
        runs = [
            str(run_id)
            for run_id, setpoint in zip(study.run_ids, setpoints, strict=True)
            if Decimal(setpoint) == Decimal(level["level"])
        ]
        summary = study.client.get(
            f"/api/experiments/{study.experiment_id}/summary", params={"run_ids": runs}
        )
        assert summary.status_code == 200, summary.text
        [response] = summary.json()["responses"]
        overall = response["overall"]
        assert set(group["run_ids"]) == set(runs)
        assert (group["value"], group["eligible_count"]) == (
            overall["statistics"]["mean"],
            response["eligible_count"],
        )
