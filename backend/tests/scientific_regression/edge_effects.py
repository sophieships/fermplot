"""Read the edge case's censored responses in a replicated Effects design."""

from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Run
from tests.response_fixtures import _etag, _recompute
from tests.retained_execution_fixtures import prepare, publish
from tests.scientific_regression.edge_fixtures import (
    create_reporting_limit_assays,
    reporting_limit_input,
)


def _uncensored_runs(fixture):
    reporting = reporting_limit_input()
    with Session(fixture.engine) as db, db.begin():
        anchor = db.get_one(Run, fixture.run_id)
        metric = db.get_one(MeasurementType, fixture.metric_ids["temperature"])
        run_ids = []
        for position, value in enumerate(reporting["other_peaks"], start=2):
            run = Run(
                id=uuid4(),
                name=f"Reporting limit replicate {position}",
                workspace_id=anchor.workspace_id,
                status="completed",
                origin_kind="declared",
                origin_ts_utc=anchor.origin_ts_utc,
            )
            db.add(run)
            db.flush()
            create_reporting_limit_assays(
                db,
                run,
                metric,
                reporting["method"],
                [{"time_hours": 1, "value": value, "censoring": None}],
            )
            run_ids.append(run.id)
        return run_ids


def prepare_effects_replicates(client, fixture, experiment_id, versions, specs):
    run_ids = _uncensored_runs(fixture)
    root = f"/api/experiments/{experiment_id}"

    def write(method, path, body):
        response = client.request(
            method,
            root + path,
            json=body,
            headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)},
        )
        assert response.status_code == 200, response.text

    write(
        "POST",
        "/runs",
        {
            "bindings": [
                {
                    "run_id": str(run_id),
                    "unit": {
                        "position": position,
                        "sample_role": "treatment",
                        "replicate_kind": "independent",
                    },
                }
                for position, run_id in enumerate(run_ids, start=2)
            ]
        },
    )
    write(
        "PUT",
        "/factors",
        {
            "factors": [
                {"name": "Dose", "kind": "numeric", "dimensionless": True, "position": 1},
            ]
        },
    )
    (factor,) = client.get(root + "/factors").json()["factors"]
    write(
        "PUT",
        "/conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": factor["id"],
                    "kind": "planned",
                    "value_numeric": "1" if unit["position"] <= 2 else "2",
                }
                for unit in client.get(root + "/design-units").json()["units"]
            ]
        },
    )
    queued = _recompute(
        client,
        experiment_id,
        {
            "run_ids": list(map(str, run_ids)),
            "spec_version_ids": [version["active_spec"]["id"] for version in versions.values()],
        },
    )
    assert queued.status_code == 202, queued.text

    publications = {}
    for run_id in run_ids:
        publications[run_id] = {}
        for key in versions:
            replicate = SimpleNamespace(**(vars(fixture) | {"run_id": run_id, "spec": specs[key]}))
            prepared, guard = prepare(replicate)
            publications[run_id][key] = publish(replicate, prepared, guard)
    return publications


def read_censoring_effects(client, experiment_id, versions):
    response = client.get(
        f"/api/experiments/{experiment_id}/effects",
        params=[("response_ids", version["id"]) for version in versions.values()],
    )
    assert response.status_code == 200, response.text
    return {
        item["label"]: {
            "outcome": item["outcome"],
            "withheld": item["withheld"],
            "exclusions": item["exclusions"],
            "fitted_values": sorted(unit["response"] for unit in item["fit"]["units"])
            if item["fit"]
            else [],
        }
        for item in response.json()["responses"]
    }
