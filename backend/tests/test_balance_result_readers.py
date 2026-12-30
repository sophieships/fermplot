"""Read stored balance outcomes through the study and artifact entry points."""

import csv
import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.database import scientific_read_session
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    ExperimentResponseResult,
    ExperimentResponseSpecVersion,
    Job,
    PilotCatalogueRegistration,
    ResponseJob,
    ResponseJobBatch,
    ScientificInputManifest,
)
from app.schemas.artifacts import KpiSpec, ResponseTableSpec
from app.services.artifact_kinds import prepare_artifact
from app.services.balance.evaluator import (
    BalanceInputAccounting,
    BalanceOutcome,
    BalanceResult,
    CensoredAssay,
    CensoredBounds,
    method_implementation_digest,
    refused,
    retain_balance_result,
)
from app.services.balance.kernel import MassClosure, Refusal, VolumeSource, WithdrawalSource
from app.services.initiating_authority import initiating_authority_fields
from app.services.scientific_outcomes import Outcome, ReasonCode
from tests.balance_response_fixtures import _prepare_version, balance_spec
from tests.response_fixtures import _etag, _put_responses, _versions
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_closure_fixtures import ANAEROBIC, TOTALS, close
from tests.test_retained_balance import _activate, _yield_spec
from tests.test_retained_balance import lab as lab


def test_retained_partial_closure_preserves_terms_and_totals():
    stored = retain_balance_result(close("carbon", ANAEROBIC)).model_dump(mode="json")["closure"]
    assert stored["element"] == "carbon"
    assert stored["terms"]["glucose"]["delivered_mol"] == pytest.approx(6)
    assert stored["totals"]["in_mol"] == pytest.approx(6)
    assert stored["totals"]["accumulated_mol"] == pytest.approx(4.1)
    assert stored["totals"]["unaccounted_mol"] == pytest.approx(1.9)


def test_retained_closure_preserves_gas_series():
    result = close("carbon", ANAEROBIC, gas=TOTALS)
    gas = retain_balance_result(result).model_dump(mode="json")["gas"]

    assert gas["net_oxygen_uptake_g"] == {"times_hours": [0, 5, 10], "values": [0, 0, 0]}
    assert gas["net_carbon_dioxide_release_g"]["values"][-1] == pytest.approx(79.2162)


def test_retained_balance_preserves_a_run_solution_refusal():
    result = refused(
        BalanceResult(uuid4(), "yield:v1", Outcome.MISSING, {}),
        Refusal("solution_density_missing", solution="solutions.feed"),
        None,
    )
    stored = retain_balance_result(result)
    assert (stored.reason, stored.role, stored.solution) == (
        "solution_density_missing",
        "solutions.feed",
        "solutions.feed",
    )


def _seed(lab, outcome, *, included=0):
    url = f"/api/experiments/{lab.experiment}"
    bound = lab.client.post(
        f"{url}/runs",
        json={"bindings": [{"run_id": str(lab.run), "unit": {"sample_role": "treatment"}}]},
        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(lab.client, lab.experiment)},
    )
    assert bound.status_code == 200, bound.text
    plan_id = _activate(lab)
    closure = None
    bounds = None
    reason = None
    if outcome == Outcome.MISSING:
        spec = balance_spec("mass_closure:v1")
        closure = MassClosure(
            start_hours=0,
            end_hours=10,
            start_mass_g=100,
            delivered_g={"feed": 15},
            net_oxygen_uptake_g=0,
            net_carbon_dioxide_release_g=0,
            sampled_g=2,
            removed_g=0,
            measured_end_mass_g=108,
            withdrawal_source=WithdrawalSource.SAMPLES,
            volume_source=VolumeSource.WEIGHT_OVER_DENSITY,
            missing_outflow_terms=("liquid_outflow",),
        )
        reason = ReasonCode.PARTIAL_COVERAGE
    else:
        spec = _yield_spec(lab)
        if outcome == BalanceOutcome.BOUNDED:
            bounds = CensoredBounds(0.5, 0.5051, (CensoredAssay("closing", 10, 0.1),))
            reason = ReasonCode.RESIDUAL_BELOW_QUANTIFICATION_LIMIT
    authored = _put_responses(
        lab.client,
        lab.experiment,
        {"responses": [{"label": "Balance", "position": 1, "is_primary": True, "spec": spec}]},
    )
    assert authored.status_code == 200, authored.text
    version_id = UUID(_versions(lab.client, lab.experiment)["Balance"]["active_spec"]["id"])
    prepared = _prepare_version(lab, version_id, plan_id)
    context = prepared.context
    stored = retain_balance_result(
        BalanceResult(
            run_id=lab.run,
            method=context.spec.calculation.method,
            outcome=outcome,
            implementation_digest=method_implementation_digest(context.spec.calculation.method),
            accounting={key: BalanceInputAccounting(included=included) for key in context.inputs},
            value=0.5 if outcome == Outcome.VALUE else None,
            reason=reason,
            bounds=bounds,
            mass_closure=closure,
            volume_source=VolumeSource.MEASURED,
            withdrawal_source=WithdrawalSource.SAMPLES,
            interval_withheld="not_propagated_through_balance",
        )
    )
    receipt = authored.json()["result"]
    with Session(lab.fixture.engine) as db:
        version = db.get_one(ExperimentResponseSpecVersion, version_id)
        plan = db.get_one(PilotCatalogueRegistration, plan_id)
        db.add(
            ScientificInputManifest(
                id=prepared.manifest_id,
                workspace_id=context.workspace_id,
                run_id=lab.run,
                schema_version=2,
                root_sha256=prepared.root_sha256,
                context=context.model_dump(mode="json"),
                observed_count=0,
                chunk_count=0,
                chunk_bytes=0,
                source_count=0,
            )
        )
        db.flush()
        execution = AnalysisRun(
            id=uuid4(),
            workspace_id=context.workspace_id,
            run_id=lab.run,
            input_manifest_id=prepared.manifest_id,
            analysis_type="scientific_scalar",
            method_version=stored.method,
            parameters=version.spec,
        )
        result = AnalysisResult(
            id=uuid4(),
            analysis_run=execution,
            result_type="scientific_scalar",
            scalar_outputs=stored.model_dump(mode="json"),
            catalogue_digest=prepared.input_digests.catalogue,
            plan_approval_digest=prepared.input_digests.approval,
        )
        batch = ResponseJobBatch(
            id=uuid4(),
            workspace_id=context.workspace_id,
            experiment_id=lab.experiment,
            receipt_id=UUID(authored.headers["Command-Receipt-ID"]),
            run_ids=[lab.run],
            spec_version_ids=[version_id],
            job_count=1,
            expected_record_revision=int(receipt["record_revision"]),
            expected_context_revision=int(receipt["context_revision"]),
            principal_id=lab.fixture.actor.id,
            actor_name=lab.fixture.actor.display_name,
        )
        job = Job(
            id=uuid4(),
            workspace_id=context.workspace_id,
            kind="response",
            state="succeeded",
            max_attempts=1,
            attempt_count=1,
            finished_at=datetime.now(UTC),
            **initiating_authority_fields(lab.fixture.actor),
        )
        db.add_all((result, batch, job))
        db.flush()
        pins = dict(
            workspace_id=context.workspace_id,
            experiment_id=lab.experiment,
            run_id=lab.run,
            response_id=version.response_id,
            spec_version_id=version_id,
            method=stored.method,
            implementation_digest=stored.implementation_digest,
            plan_registration_id=plan_id,
            plan_digest=plan.plan_digest,
            analysis_run_id=execution.id,
            analysis_result_id=result.id,
            run_data_revision=int(context.run_revision),
            catalogue_epoch=context.catalogue_epoch,
        )
        db.add(
            ResponseJob(
                id=job.id,
                batch_id=batch.id,
                request_hash="a" * 64,
                dependency_digest="b" * 64,
                resolver_implementation_digest=context.resolver_implementation_digest,
                **pins,
            )
        )
        db.flush()
        db.add(
            ExperimentResponseResult(
                **pins,
                input_manifest_id=prepared.manifest_id,
                job_id=job.id,
                spec_version=version.version,
            )
        )
        db.commit()
        return version.response_id


@pytest.mark.integration
@pytest.mark.parametrize("outcome", [BalanceOutcome.BOUNDED, Outcome.MISSING])
def test_matrix_reads_balance_ranges_and_partial_closure(lab, outcome):
    _seed(lab, outcome)
    url = f"/api/experiments/{lab.experiment}"
    matrix = lab.client.get(f"{url}/matrix")
    assert matrix.status_code == 200, matrix.text
    cell = matrix.json()["rows"][0]["cells"][0]
    assert cell["freshness"] == "current"
    result = cell["scalar"]
    assert result["basis"] == "g/g"
    summary = lab.client.get(f"{url}/summary")
    assert summary.status_code == 200, summary.text
    response = summary.json()["responses"][0]
    if outcome == BalanceOutcome.BOUNDED:
        assert result["value"] is None
        assert (result["bounds"]["lower"], result["bounds"]["upper"]) == (0.5, 0.5051)
        assert response["exclusions"] == {"bounded": 1}
    else:
        assert result["missing_terms"] == ["liquid_outflow"]
        assert result["mass_closure"]["delivered_g"] == {"feed": 15}
        assert result["mass_closure"]["calculated_end_mass_g"] == 113
        assert response["exclusions"] == {"missing": 1}


@pytest.mark.integration
def test_matrix_refuses_balance_buckets_that_exceed_the_manifest_count(lab):
    _seed(lab, Outcome.VALUE, included=1)
    matrix = lab.client.get(f"/api/experiments/{lab.experiment}/matrix")
    assert matrix.status_code == 200, matrix.text
    cell = matrix.json()["rows"][0]["cells"][0]
    assert cell["freshness"] == "unavailable"
    assert cell["unavailable_reason"] == "retained_payload_unavailable"


@pytest.mark.integration
def test_balance_result_is_read_in_the_summary_exports_saved_artifacts_and_history(lab):
    response_id = _seed(lab, Outcome.VALUE)
    url = f"/api/experiments/{lab.experiment}"
    summary = lab.client.get(f"{url}/summary")
    assert summary.status_code == 200, summary.text
    [response] = summary.json()["responses"]
    assert response["overall"]["statistics"]["mean"] == 0.5
    assert response["balance_unit"] == "g/g"
    export = lab.client.get(f"{url}/export", params={"representation": "matrix"})
    assert export.status_code == 200, export.text
    assert export.json()["matrix"]["rows"][0]["cells"][0]["scalar"]["value"] == 0.5
    exported_csv = lab.client.get(
        f"{url}/export", params={"representation": "matrix", "format": "csv"}
    )
    assert exported_csv.status_code == 200, exported_csv.text
    row = next(
        row for row in csv.DictReader(exported_csv.text.splitlines()) if row["row_kind"] == "cell"
    )
    assert row["value"] == "0.5"
    assert json.loads(row["output_unit"])["symbol"] == "1"
    assert json.loads(row["output"]) == {"basis": "g/g", "dimensionless": True}
    assert json.loads(row["balance_result"])["basis"] == "g/g"
    history = lab.client.get(
        f"{url}/responses/{response_id}/history", params={"run_id": str(lab.run)}
    )
    assert history.status_code == 200, history.text
    entry = history.json()["entries"][0]
    assert entry["publication"]["freshness_reasons"] == []
    assert entry["science"]["scalar"]["basis"] == "g/g"
    assert entry["science"]["scalar"]["value"] == 0.5
    choices = {choice["key"]: choice for choice in entry["science"]["choices"]}
    method = choices["response_method"]
    assert (method["value"], method["origin"]["kind"]) == ("yield:v1", "person")
    query = {"kind": "table", "experiment_id": str(lab.experiment), "run_ids": [str(lab.run)]}
    with scientific_read_session(lab.fixture.engine) as db:
        table = prepare_artifact(
            db,
            lab.fixture.actor,
            ResponseTableSpec.model_validate(
                {"kind": "response_table:v1", "title": "Balance table", "query": query}
            ),
        )
        kpi = prepare_artifact(
            db,
            lab.fixture.actor,
            KpiSpec.model_validate(
                {
                    "kind": "kpi:v1",
                    "title": "Mean yield",
                    "query": query,
                    "response_id": str(response_id),
                    "statistic": "mean",
                }
            ),
        )
    assert table.payload["matrix"]["rows"][0]["cells"][0]["scalar"]["basis"] == "g/g"
    assert kpi.payload["value"] == 0.5
    assert kpi.payload["unit_symbol"] == "g/g"
