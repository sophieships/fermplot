"""Integration tests for complete Workspace Bundle v1 exports and post-curation replay."""

from __future__ import annotations

import csv
import io
import json
import math
import zipfile
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    COMPANY_SCIENTIST_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
    WORKSPACE_ADMIN_USER_ID,
)
from app.models.domain import (
    Artifact,
    ArtifactInputManifest,
    ArtifactMaterialization,
    ArtifactVersion,
    Board,
    BoardItem,
    CommandReceipt,
    Experiment,
    ExperimentChange,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    MeasurementType,
    ReportPublication,
    ReportPublicationItem,
)
from app.models.effects_captures import ExperimentConfirmation, ExperimentEffectsCapture
from app.portable.fermplot.cli import main as fp_cli_main
from app.portable.fermplot.workspace_bundle import MANIFEST_MEMBER, verify_workspace_bundle
from app.services.analysis_plans import ensure_analysis_plan
from tests.analysis_plan_fixtures import (
    effects_artifact_spec,
    refresh_effects_values,
)
from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.artifact_fixtures import _created_artifact, _detail, _markdown_spec
from tests.report_publication_fixtures import BOARD, _add_board, _pin, _place, _published
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_experiment_confirmations import _commit, _review

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("enable_effects_artifacts")]


def _seed_foreign_outputs(engine) -> dict[str, str]:
    """Seed foreign-workspace report, artifact, board, capture, and confirmation."""
    now = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    digest = "f" * 64
    foreign_exp_id = uuid4()
    foreign_art_id = uuid4()
    foreign_ver_id = uuid4()
    foreign_mat_id = uuid4()
    foreign_man_id = uuid4()
    foreign_board_id = uuid4()
    foreign_pub_id = uuid4()
    foreign_cap_id = uuid4()
    foreign_unit_id = uuid4()
    foreign_resp_id = uuid4()
    foreign_spec_id = uuid4()
    foreign_change_id = uuid4()
    foreign_receipt_id = uuid4()

    with Session(engine) as db:
        exp = Experiment(
            id=foreign_exp_id,
            workspace_id=COMPANY_HISTORY_ID,
            name="Foreign Secret Effects Study",
            status="active",
            experiment_type="optimization",
        )
        db.add(exp)
        db.flush()
        plan_change = ExperimentChange(
            id=uuid4(),
            workspace_id=COMPANY_HISTORY_ID,
            experiment_id=foreign_exp_id,
            operation="analysis_plan_first_use",
            actor_name="Foreign Scientist",
            after_snapshot={},
            record_revision=1,
            context_revision=1,
            digest=digest,
        )
        db.add(plan_change)
        db.flush()
        plan = ensure_analysis_plan(db, exp, "effects_read", change_id=plan_change.id)
        db.flush()
        resp = ExperimentResponseDefinition(
            id=foreign_resp_id,
            workspace_id=COMPANY_HISTORY_ID,
            experiment_id=foreign_exp_id,
            label="Foreign Peak",
            position=1,
            objective="descriptive",
            is_primary=True,
            analysis_scale="raw",
        )
        db.add(resp)
        db.flush()
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
        assert metric is not None
        spec_ver = ExperimentResponseSpecVersion(
            id=foreign_spec_id,
            workspace_id=COMPANY_HISTORY_ID,
            experiment_id=foreign_exp_id,
            response_id=foreign_resp_id,
            version=1,
            spec={"schema_version": 1},
            choices=[],
            spec_digest=digest,
            method="max:v1",
            metric_id=metric.id,
            output_dimensionless=True,
            change_id=plan_change.id,
        )
        unit = ExperimentDesignUnit(
            id=foreign_unit_id,
            workspace_id=COMPANY_HISTORY_ID,
            experiment_id=foreign_exp_id,
            label="Foreign Validation Unit",
            position=1,
            sample_role="treatment",
            design_role="validation",
            replicate_kind="independent",
        )
        change = ExperimentChange(
            id=foreign_change_id,
            workspace_id=COMPANY_HISTORY_ID,
            experiment_id=foreign_exp_id,
            operation="confirmation_commit",
            actor_name="Foreign Scientist",
            after_snapshot={},
            record_revision=2,
            context_revision=1,
            digest=digest,
        )
        db.add_all([spec_ver, unit, change])
        db.flush()
        cap_payload = json.dumps({"response_id": str(foreign_resp_id), "secret": "foreign-cap"})
        conf_payload = json.dumps({"response_id": str(foreign_resp_id), "secret": "foreign-conf"})
        db.add(
            ExperimentEffectsCapture(
                id=foreign_cap_id,
                workspace_id=COMPANY_HISTORY_ID,
                experiment_id=foreign_exp_id,
                response_id=foreign_resp_id,
                plan_revision_id=plan.id,
                payload=cap_payload,
                payload_digest=sha256_hex(cap_payload.encode()),
                inputs_digest=digest,
                model_version=48,
                cause="artifact",
                created_at=now,
            )
        )
        db.add(
            ExperimentConfirmation(
                unit_id=foreign_unit_id,
                workspace_id=COMPANY_HISTORY_ID,
                experiment_id=foreign_exp_id,
                plan_revision_id=plan.id,
                change_id=foreign_change_id,
                response_id=foreign_resp_id,
                spec_version_id=foreign_spec_id,
                payload=conf_payload,
            )
        )
        manifest = ArtifactInputManifest(
            id=foreign_man_id,
            workspace_id=COMPANY_HISTORY_ID,
            manifest_kind="citations:v1",
            schema_version=1,
            root_sha256=digest,
            selection={},
            edge_count=0,
            created_at=now,
        )
        artifact = Artifact(
            id=foreign_art_id,
            workspace_id=COMPANY_HISTORY_ID,
            kind="markdown:v1",
            title="Foreign Secret Artifact",
            state="active",
            record_revision=1,
            version_count=1,
            head_version_id=foreign_ver_id,
            head_materialization_id=foreign_mat_id,
            principal_id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            actor_name="Foreign Scientist",
            credential_kind="development",
            created_at=now,
        )
        version = ArtifactVersion(
            id=foreign_ver_id,
            artifact_id=foreign_art_id,
            workspace_id=COMPANY_HISTORY_ID,
            kind="markdown:v1",
            version_number=1,
            title="Foreign Secret Artifact",
            spec_schema_version=1,
            spec={"kind": "markdown:v1"},
            definition_hash=digest,
            principal_id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            actor_name="Foreign Scientist",
            credential_kind="development",
            created_at=now,
        )
        materialization = ArtifactMaterialization(
            id=foreign_mat_id,
            artifact_id=foreign_art_id,
            version_id=foreign_ver_id,
            workspace_id=COMPANY_HISTORY_ID,
            input_manifest_id=foreign_man_id,
            payload={"kind": "markdown:v1", "secret": "foreign-artifact-payload"},
            payload_bytes=56,
            payload_hash=digest,
            presentation_hash=digest,
            input_vector_hash=digest,
            dedup_key=digest,
            warnings=[],
            renderer_profile="interactive-v1",
            renderer_build="artifact-payload-1",
            captured_at=now,
            created_at=now,
        )
        board = Board(
            id=foreign_board_id,
            workspace_id=COMPANY_HISTORY_ID,
            title="Foreign Secret Board",
            state="active",
            record_revision=1,
            item_count=1,
            principal_id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            actor_name="Foreign Scientist",
            credential_kind="development",
            created_at=now,
        )
        board_item = BoardItem(
            id=uuid4(),
            board_id=foreign_board_id,
            workspace_id=COMPANY_HISTORY_ID,
            item_key="foreign_note",
            position=1,
            artifact_id=foreign_art_id,
            kind="markdown:v1",
            binding="pinned",
            pinned_version_id=foreign_ver_id,
            pinned_materialization_id=foreign_mat_id,
            layout={},
            origin="manual",
            principal_id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            actor_name="Foreign Scientist",
            credential_kind="development",
            created_at=now,
        )
        receipt = CommandReceipt(
            id=foreign_receipt_id,
            workspace_id=COMPANY_HISTORY_ID,
            principal_id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            operation="report_publish",
            idempotency_key=f"foreign-{uuid4()}",
            request_hash=digest,
            status_code=201,
            result_kind="report_publication",
            result_id=foreign_pub_id,
        )
        pub = ReportPublication(
            id=foreign_pub_id,
            workspace_id=COMPANY_HISTORY_ID,
            board_id=foreign_board_id,
            board_revision=1,
            edition_number=1,
            title="Foreign Secret Report",
            item_count=1,
            chart_panel_count=0,
            retained_point_count=0,
            catalogue_epoch=1,
            manifest={"secret": "foreign-report-manifest"},
            manifest_bytes=36,
            manifest_hash=digest,
            renderer_profile="publication-v1",
            acknowledged_narrative=True,
            acknowledged_sources=True,
            acknowledged_warnings=True,
            acknowledged_pins=True,
            principal_id=COMPANY_SCIENTIST_USER_ID,
            principal_type="user",
            actor_name="Foreign Scientist",
            credential_kind="development",
            receipt_id=foreign_receipt_id,
            published_at=now,
            created_at=now,
        )
        pub_item = ReportPublicationItem(
            publication_id=foreign_pub_id,
            ordinal=0,
            workspace_id=COMPANY_HISTORY_ID,
            item_key="foreign_note",
            artifact_id=foreign_art_id,
            version_id=foreign_ver_id,
            materialization_id=foreign_mat_id,
            input_manifest_id=foreign_man_id,
            kind="markdown:v1",
            definition_hash=digest,
            payload_hash=digest,
            presentation_hash=digest,
            input_vector_hash=digest,
            payload_bytes=56,
            retained_point_count=0,
            layout={},
        )
        db.add_all([manifest, artifact])
        db.flush()
        db.add(version)
        db.flush()
        db.add(materialization)
        db.flush()
        db.add_all([board, receipt])
        db.flush()
        db.add_all([board_item, pub])
        db.flush()
        db.add(pub_item)
        db.commit()

    return {
        "foreign_exp_id": str(foreign_exp_id),
        "foreign_art_id": str(foreign_art_id),
        "foreign_board_id": str(foreign_board_id),
        "foreign_pub_id": str(foreign_pub_id),
        "foreign_cap_id": str(foreign_cap_id),
        "foreign_unit_id": str(foreign_unit_id),
    }


def _export_admin_client(api_client, principal_factory):
    return api_client(
        principal=principal_factory(
            "admin",
            id=WORKSPACE_ADMIN_USER_ID,
            principal_type="user",
            roles=["admin"],
            workspace_id=DEVELOPMENT_SANDBOX_ID,
        )
    )


def test_complete_workspace_export_with_outputs_and_zero_cross_workspace_leakage(
    study, scalar_fixture, api_client, principal_factory, monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("FEATURE_REPORTS_ENABLED", "true")
    monkeypatch.setattr(
        "app.services.run_export_sources.resolve_upload_path",
        lambda rel: (scalar_fixture.root / rel).resolve(),
    )

    refresh_effects_values(study, (2.9, 3.1, 3.1, 2.9))
    effects_art_id = _created_artifact(study, effects_artifact_spec(study))
    effects_detail = _detail(study, effects_art_id)
    effects_head = effects_detail["head_materialization"]
    assert effects_head["payload"]["model_version"] == 48
    assert "level_sensitivity" not in json.dumps(effects_head["payload"])

    narrative_art_id = _created_artifact(study, _markdown_spec(effects_head["id"]))
    narrative_detail = _detail(study, narrative_art_id)
    narrative_head = narrative_detail["head_materialization"]

    _add_board(study.engine)
    items = [
        _pin("effects", effects_detail["artifact"], effects_head, caption="Model 48 fit"),
        _pin(
            "narrative",
            narrative_detail["artifact"],
            narrative_head,
            citations=[{"evidence_item_key": "effects", "materialization_id": effects_head["id"]}],
        ),
    ]
    etag = _place(study, items, title="Effects Study Board")
    pub_resp = _published(study, items, if_match=etag, title="Effects Study Report")
    pub_id = pub_resp.json()["result"]["id"]

    _, conf_body, conf_headers = _review(study, Dose="2")
    confirmation = _commit(study, conf_body, conf_headers)
    foreign = _seed_foreign_outputs(study.engine)

    admin_client = _export_admin_client(api_client, principal_factory)
    ws_headers = {"X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID)}
    first = admin_client.get("/api/workspace-export", headers=ws_headers)
    second = admin_client.get("/api/workspace-export", headers=ws_headers)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text

    archive_path = tmp_path / "complete-workspace.zip"
    archive_path.write_bytes(first.content)
    second_path = tmp_path / "complete-workspace-2.zip"
    second_path.write_bytes(second.content)

    report = verify_workspace_bundle(archive_path)
    assert report.ok is True, report.errors
    assert report.run_bundle_format_version == 4

    monkeypatch.setattr("sys.argv", ["fp", "verify-bundle", str(archive_path), "--json"])
    fp_cli_main()
    cli_report = json.loads(capsys.readouterr().out)
    assert cli_report["ok"] is True

    with zipfile.ZipFile(archive_path, "r") as z1, zipfile.ZipFile(second_path, "r") as z2:
        manifest1 = json.loads(z1.read(MANIFEST_MEMBER))
        manifest2 = json.loads(z2.read(MANIFEST_MEMBER))
        counts = manifest1["counts"]
        assert counts["reports"] == 1
        assert counts["artifacts"] == 2
        assert counts["boards"] == 1
        assert counts["effects_captures"] == 1

        hashes1 = {
            m["path"]: m["sha256"] for m in manifest1["members"] if m["path"] != "audit.jsonl"
        }
        hashes2 = {
            m["path"]: m["sha256"] for m in manifest2["members"] if m["path"] != "audit.jsonl"
        }
        assert hashes1 == hashes2

        pub_doc = json.loads(z1.read(f"reports/{pub_id}/report.json"))
        assert pub_doc["board_id"] == str(BOARD)
        assert pub_doc["edition_number"] == 1
        assert len(pub_doc["items"]) == 2
        assert len(pub_doc["citations"]) == 1

        art_doc = json.loads(z1.read(f"artifacts/{effects_art_id}/artifact.json"))
        assert art_doc["kind"] == "effects:v1"
        assert art_doc["head_materialization_id"] == effects_head["id"]
        mat_doc = art_doc["materializations"][0]
        assert mat_doc["payload"]["model_version"] == 48
        assert mat_doc["payload_hash"] == effects_head["payload_hash"]
        assert mat_doc["input_vector_hash"] == effects_head["input_vector_hash"]
        assert any(
            dep["edge_kind"] == "effects_capture"
            for dep in mat_doc["input_manifest"]["dependencies"]
        )

        board_doc = json.loads(z1.read(f"boards/{BOARD}/board.json"))
        assert board_doc["title"] == "Effects Study Board"
        assert [item["item_key"] for item in board_doc["items"]] == ["effects", "narrative"]
        assert len(board_doc["items"][1]["citations"]) == 1

        eff_doc = json.loads(z1.read(f"experiments/{study.experiment_id}/effects_captures.json"))
        assert len(eff_doc["captures"]) == 1
        assert eff_doc["captures"][0]["model_version"] == 48
        assert eff_doc["captures"][0]["replay_manifest_ids"] == [mat_doc["input_manifest_id"]]
        assert "level_sensitivity" not in json.dumps(eff_doc)
        assert len(eff_doc["confirmations"]) == 1
        assert eff_doc["confirmations"][0]["unit_id"] == confirmation["unit_id"]

        all_bytes = b"".join(z1.read(name) for name in sorted(z1.namelist()))
        for secret in (
            *foreign.values(),
            "Foreign Secret Effects Study",
            "Foreign Secret Artifact",
            "Foreign Secret Board",
            "Foreign Secret Report",
            "foreign-artifact-payload",
            "foreign-report-manifest",
            "foreign-cap",
            "foreign-conf",
        ):
            assert secret.encode() not in all_bytes


def test_historical_post_curation_recomputation_from_workspace_bundle(
    study, scalar_fixture, api_client, principal_factory, monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(
        "app.services.run_export_sources.resolve_upload_path",
        lambda rel: (scalar_fixture.root / rel).resolve(),
    )

    refresh_effects_values(study, (2.9, 3.1, 3.1, 2.9))
    effects_art_id = _created_artifact(study, effects_artifact_spec(study))
    target_run_id = study.run_ids[0]

    # Curate the peak reading (time_hours == 1.0, value == 2.9) AFTER retaining the capture/artifact.
    listing = study.client.get("/api/data/normalized", params={"run_id": str(target_run_id)})
    assert listing.status_code == 200, listing.text
    peak_point = next(
        row
        for row in listing.json()["measurements"]
        if row["quality"] == "good" and row["value_numeric"] == pytest.approx(2.9)
    )
    curated = study.client.post(
        "/api/curation/measurements/mark-suspect",
        json={
            "points": [
                {
                    "data_source_id": peak_point["data_source_id"],
                    "column_name": peak_point["column_name"],
                    "row_index": peak_point["row_index"],
                }
            ],
            "reason": "Late-discovered probe spike",
            "change_reason": "data_curation",
        },
        headers={"Idempotency-Key": f"curate-{uuid4()}"},
    )
    assert curated.status_code == 200, curated.text

    admin_client = _export_admin_client(api_client, principal_factory)
    response = admin_client.get(
        "/api/workspace-export",
        headers={"X-Workspace-ID": str(DEVELOPMENT_SANDBOX_ID)},
    )
    assert response.status_code == 200, response.text

    archive_path = tmp_path / "post-curation-workspace.zip"
    archive_path.write_bytes(response.content)

    # Strictly offline verification and historical vs post-curation recomputation.
    report = verify_workspace_bundle(archive_path)
    assert report.ok is True, report.errors

    monkeypatch.setattr("sys.argv", ["fp", "verify-bundle", str(archive_path), "--json"])
    fp_cli_main()
    assert json.loads(capsys.readouterr().out)["ok"] is True

    with zipfile.ZipFile(archive_path, "r") as archive:
        run_prefix = f"runs/{target_run_id}"
        actions = json.loads(archive.read(f"{run_prefix}/curation_actions.json"))
        assert len(actions) == 1
        assert actions[0]["reason"] == "Late-discovered probe spike"

        with archive.open(f"{run_prefix}/series.csv") as raw_series:
            series_rows = list(
                csv.DictReader(io.TextIOWrapper(raw_series, encoding="utf-8", newline=""))
            )
        glucose_keys = {r["series_key"] for r in series_rows if r["variable_code"] == "glucose"}
        assert glucose_keys

        good_values: list[float] = []
        suspect_values: list[float] = []
        with archive.open(f"{run_prefix}/timeseries.csv") as raw_ts:
            for row in csv.DictReader(io.TextIOWrapper(raw_ts, encoding="utf-8", newline="")):
                if row["series_key"] not in glucose_keys or row["value"] == "":
                    continue
                val = float(row["value"])
                if not math.isfinite(val):
                    continue
                if row["quality"] == "good" and row["ineligibility_reason"] == "":
                    good_values.append(val)
                elif row["quality"] == "suspect":
                    suspect_values.append(val)

        assert suspect_values == [pytest.approx(2.9)]
        assert max(good_values) == pytest.approx(1.0)

        # Retained pre-curation scalar output, capture, and artifact remain intact offline.
        retained = json.loads(archive.read(f"{run_prefix}/retained_results.json"))
        assert retained["analysis_runs"][0]["results"][0]["scalar_outputs"][
            "value"
        ] == pytest.approx(2.9)
        art_doc = json.loads(archive.read(f"artifacts/{effects_art_id}/artifact.json"))
        assert art_doc["materializations"][0]["payload"]["model_version"] == 48
        eff_doc = json.loads(
            archive.read(f"experiments/{study.experiment_id}/effects_captures.json")
        )
        assert len(eff_doc["captures"]) == 1
        captured_units = eff_doc["captures"][0]["payload"]["fit"]["units"]
        target_unit = next(unit for unit in captured_units if str(target_run_id) in unit["run_ids"])
        assert target_unit["response"] == pytest.approx(2.9)
