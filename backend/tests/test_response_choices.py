"""Read authored and retained choices through the response API."""

from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Job
from app.services import retained_execution
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.workers import response_control
from tests.response_fixtures import _put_responses, _versions, publish_next_response
from tests.response_fixtures import responses as responses
from tests.response_fixtures import retained_study as retained_study
from tests.test_response_history import _admit, _execute, _history
from tests.test_response_history import history_fixture as history_fixture
from tests.test_response_history import scalar_fixture as scalar_fixture
from tests.test_system_recompute import _cell, _check


@pytest.mark.integration
@pytest.mark.core
def test_rate_definition_and_published_result_retain_choice_origins(
    history_fixture, scalar_fixture
):
    from app.models.domain import ScientificInputManifest, Unit
    from app.schemas.catalogue_readiness import RateApproval, RateUnitPin
    from app.schemas.scientific_specs import SpecOutput
    from app.services.scientific_rate_units import set_rate_unit

    fixture = history_fixture
    definition = _versions(fixture.client, fixture.experiment_id)["Peak"]["active_spec"]
    initial = {item["key"]: item for item in definition["choices"]}
    assert initial["response_window"]["origin"] == {
        "kind": "default",
        "rule_id": "response_whole_run",
        "rule_version": 1,
        "facts": [],
    }
    basis = scalar_fixture.spec.output.unit_id
    with Session(fixture.engine) as db, db.begin():
        output = db.scalars(select(Unit.id).where(Unit.symbol == "g/L/h")).one()
        relation = RateUnitPin(output_unit_id=output, numerator_unit_id=basis)
        set_rate_unit(db, relation, operator="Test reviewer", rationale="Retained slope")
        rate = RateApproval(
            fit="linear",
            input_basis=SpecOutput(unit_id=basis),
            output_unit_id=output,
            rationale="Retained slope",
        )
        approval = scalar_fixture.plan.metrics[0].model_copy(update={"rate_approvals": [rate]})
        plan = scalar_fixture.plan.model_copy(
            update={"metrics": [approval], "rate_units": [relation]}
        )
        register_pilot_plan(db, plan=plan, operator="Test reviewer", activate=True)
    spec = definition["spec"]
    window = {"kind": "interval", "start_hours": 0, "end_hours": 2}
    spec["selection"]["window"] = window
    spec["calculation"] = {
        "method": "rate:v1",
        "parameters": {"input_basis": {"unit_id": str(basis)}},
    }
    spec["output"]["unit_id"] = str(output)
    edited = _put_responses(
        fixture.client,
        fixture.experiment_id,
        {"responses": [{"id": fixture.response_id, "spec": spec}]},
    )
    assert edited.status_code == 200, edited.text
    changed = _versions(fixture.client, fixture.experiment_id)["Peak"]["active_spec"]
    fixture.version_id = changed["id"]
    stamps = {item["key"]: item for item in changed["choices"]}
    assert stamps["response_input"] == initial["response_input"]
    assert stamps["response_window"]["value"] == window
    assert stamps["response_window"]["origin"] == {
        "kind": "person",
        "actor": fixture.actor.display_name,
        "principal_id": str(fixture.actor.id),
        "level": "response",
        "time": stamps["response_method"]["origin"]["time"],
    }
    assert (
        stamps["response_window"]["origin"]["time"] > initial["response_method"]["origin"]["time"]
    )
    assert stamps["response_window"]["non_default"]

    _admit(fixture, manual=True)
    assert _execute(fixture)[0] is None
    response = _history(fixture)
    assert response.status_code == 200, response.text
    [entry] = response.json()["entries"]
    choices = {item["key"]: item for item in entry["science"]["choices"]}
    assert choices["response_window"] == stamps["response_window"]
    assert choices["one_definition_per_response"]["origin"] == {"kind": "guarantee"}
    assert choices["rate_fit"] == stamps["rate_fit"]
    assert choices["response_acquisition"]["origin"] == {
        "kind": "default",
        "rule_id": "response_single_eligible_acquisition",
        "rule_version": 1,
        "facts": [
            {
                "name": "acquisition_eligibility",
                "value": {
                    "eligible_count": 1,
                    "selected_id": entry["science"]["acquisition"]["id"],
                },
            }
        ],
    }
    assert choices["effects_test_level_and_power"]["origin"] == {"kind": "convention", "version": 1}
    assert choices["effects_test_level_and_power"]["value"] == {"test_level": 0.05, "power": 0.80}
    with Session(fixture.engine) as db:
        manifest = db.get_one(ScientificInputManifest, UUID(entry["input_manifest_id"]))
        assert manifest.context["choices"] == entry["science"]["choices"]
    matrix = fixture.client.get(f"/api/experiments/{fixture.experiment_id}/matrix")
    assert matrix.status_code == 200, matrix.text
    [row] = matrix.json()["rows"]
    [cell] = row["cells"]
    assert cell["non_default_choices"] == ["response_window"]
    assert "choices" not in cell and "choices" not in cell["scalar"]


@pytest.fixture
def resolver_without_choices(monkeypatch):
    from app.services.scientific_methods import version_digest

    with monkeypatch.context() as previous_release:
        previous_release.setattr(retained_execution, "RESOLVER_VERSION", 10)
        for module in (retained_execution, response_control):
            previous_release.setattr(
                module, "RESOLVER_IMPLEMENTATION_DIGEST", version_digest("resolver", 10)
            )
        previous_release.setattr(retained_execution, "result_choices", lambda *_: None)
        yield previous_release


@pytest.mark.integration
def test_system_recompute_republishes_legacy_result_with_choices(
    resolver_without_choices, retained_study
):
    study = retained_study
    publish_next_response(study)
    _check(study)
    path = f"/api/experiments/{study.experiment_id}/responses/{study.response_id}/history"

    def history():
        read = study.client.get(path, params={"run_id": str(study.run_id)})
        assert read.status_code == 200, read.text
        return read.json()["entries"]

    [previous] = history()
    assert previous["publication"]["freshness_reasons"] == []
    assert "choices" not in previous["science"]
    resolver_without_choices.undo()

    assert _cell(study)["freshness_reasons"] == ["resolver_changed"]
    _check(study)
    claim = publish_next_response(study)
    with Session(study.engine) as db:
        assert db.get_one(Job, claim.job_id).credential_kind == "system"
    current = _cell(study)
    assert current["freshness"] == "current"
    newest, older = history()
    assert newest["analysis_result_id"] == current["analysis_result_id"]
    assert newest["science"]["scalar"]["value"] == older["science"]["scalar"]["value"]
    assert newest["science"]["choices"]
    assert older == {**previous, "publication": None}
