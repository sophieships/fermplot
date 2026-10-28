"""Stored digests keep their exact value whichever encoder computes them."""

import json
import math
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from pydantic import BaseModel

from app.api.endpoints import curation
from app.core.ambr.options import channel_token, manifest_digest
from app.core.source_interpretation import SourceInterpretation
from app.db.adapt_demo_studies import Journal
from app.db.corpus.fingerprint import entry_fingerprint
from app.db.corpus.loader import _source_identity, _validate_manifest_identity
from app.db.corpus.manifest import SyntheticRunManifest
from app.db.corpus.workspace_lock import workspace_lock_key
from app.mcp.journal import command_identity
from app.models.domain import MeasurementType, Unit
from app.models.screening import ScreeningImportMode, ScreeningPlateFormat
from app.schemas.curation import MetricRemapRequest
from app.schemas.retained_inputs import (
    RetainedChunkReference,
    RetainedNumber,
    RetainedObservation,
    RetainedProvenance,
    RetainedSourceReference,
)
from app.schemas.series import AcquisitionRead, SeriesDescriptor, SeriesView
from app.services import experiments
from app.services.artifact_templates import StarterTemplate, TemplateItem, TemplateSlot
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.command_receipts import advisory_lock_key, canonical_request_hash
from app.services.curation_errors import CurationConflictError, SynchronousRemapError
from app.services.derived_metrics import _advisory_lock_key as derived_metric_lock_key
from app.services.experiment_context import encoded_context
from app.services.experiment_responses import canonical_spec_digest
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.prepared_study import _treatment_id
from app.services.response_jobs import job_request_hash
from app.services.retained_backup import CopiedFile, file_sha256, write_file_inventory
from app.services.retained_execution import _ChunkWriter, _root_digest
from app.services.retained_storage_operations import document_digest
from app.services.scientific_catalog import scientific_catalog_fingerprint, unit_evidence_fingerprints
from app.services.scientific_methods import version_digest
from app.services.scientific_readiness import readiness_digest
from app.services.screening_csv import ScreeningColumnMapping, ScreeningMapping
from app.workers.export_runtime import renderer_build

pytestmark = pytest.mark.core

IDENTITY = UUID("3b1f6c1e-2d8e-4a6f-9c3a-0f5d8e7b6a51")
WHEN = datetime(2026, 10, 22, 9, 30, tzinfo=UTC)
PREVIEW_MANIFEST = (
    Path(__file__).resolve().parents[1]
    / "sample-data" / "v3" / "company_history_preview" / "manifest.jsonl"
)


class _Document(BaseModel):
    name: str
    value: float
    nested: dict


def test_a_command_receipt_request_hash_is_unchanged():
    body = {"µ": Decimal("1.20"), "when": WHEN, "values": [1, -0.0, 1e20]}
    assert canonical_request_hash(path={"id": IDENTITY}, body=body, precondition=None) == (
        "5dc5181677c34d85326eef6f12b1c0a0c395e9128b73c44eb81986672423eaa5"
    )


def test_a_response_spec_digest_is_unchanged():
    assert canonical_spec_digest({"b": [1, 2.5], "a": "µ", "z": -0.0}) == (
        "abc185e7678bc33aa762f649146933237e10a9ea1233309d211f6872b1c7c0d3"
    )


def test_a_response_job_request_hash_is_unchanged():
    digest = job_request_hash(
        run_id=IDENTITY, spec_version_id=IDENTITY, spec_digest="spec", method="method",
        implementation_digest="implementation", plan_digest="plan",
    )
    assert digest == (
        "43bd772647ea1d8395f733ff7da28d34af2e01ff31d5d3dff7888746e5290d64"
    )


def test_a_readiness_digest_is_unchanged():
    evidence = {"nan": math.nan, "bytes": b"abc", "id": IDENTITY, "when": WHEN, "µ": [1, (2, 3)]}
    assert readiness_digest(evidence) == (
        "20b0ec0dec942d274a417bd3b6be0efc9e82073bcc325f229849ed3cde55a84c"
    )


def test_a_retained_storage_document_digest_is_unchanged():
    document = _Document(name="µ", value=1e20, nested={"b": -0.0, "a": None})
    assert document_digest(document) == (
        "2d735e4f72087531b20be03db672f40f54e57250f9be35f3518d3f30a8ffc74a"
    )


def test_an_encoded_study_context_is_unchanged():
    context = {"b": Decimal("1.20"), "a": [IDENTITY, WHEN, (1, 2)], "µ": -0.0, "n": math.nan}
    assert encoded_context(context) == (
        b'{"a": ["3b1f6c1e-2d8e-4a6f-9c3a-0f5d8e7b6a51", "2026-10-22T09:30:00+00:00", [1, 2]], '
        b'"b": "1.20", "n": NaN, "\\u00b5": -0.0}'
    )


def test_a_screening_mapping_digest_is_unchanged():
    mapping = ScreeningMapping(
        mode=ScreeningImportMode.SAMPLE_ASSAY,
        plate_format=ScreeningPlateFormat.PLATE_96,
        columns=(ScreeningColumnMapping("OD µ", IDENTITY, None),),
        timezone="UTC",
    )
    assert mapping.digest == (
        "31734834733d7a516d124b71e7d47b362ebe39cb6eb072c9e7b2598d652f1d55"
    )


def test_a_long_worker_event_key_is_unchanged():
    job = SimpleNamespace(id=IDENTITY, job_attempt=2)
    assert IngestionPipeline._worker_event_key(job, "x" * 200) == (
        "3b1f6c1e-2d8e-4a6f-9c3a-0f5d8e7b6a51:2:"
        "aa20c23e3201834050679e1d88941b9a6fed0557c9a705cb2c315e2e63fd486d"
    )


def test_advisory_lock_keys_are_unchanged():
    assert advisory_lock_key("a", IDENTITY, 3) == 6713075831657921110
    assert workspace_lock_key(IDENTITY) == 4438839921840982338


def test_version_and_build_identities_are_unchanged():
    assert version_digest("resolver", 2) == (
        "24c1c7f7d554dabd851c5e5533bc9ea7cc411febc4c83f6fa622cb4a697342c6"
    )
    assert renderer_build(b"manifest") == (
        "05b3abf2579a5eb66403cd78be557fd860633a1fe2103c7642030defe32c657f"
    )


def test_ambr_channel_and_member_digests_are_unchanged():
    assert channel_token("a/b.csv", "S1", "pH") == (
        "ambr1:2bcd36f1846b74d943a84be21200fc867a2c859f79bcc520c3be64d063cfe76b"
    )
    assert manifest_digest([("b", "2"), ("a", "1")]) == (
        "63662dceceaac3caee9e43ac15aa0c4c567225916cd9af28900e1dd71438b73e"
    )


def test_a_source_interpretation_fingerprint_is_unchanged():
    interpretation = SourceInterpretation(kind="timeseries", timezone="UTC", options='{"µ":1}')
    assert interpretation.fingerprint == (
        "ba67937dbfe8f860589c457516a2f431990d6f8c2d5c4b9d7534db6220afc5d5"
    )


def test_a_corpus_entry_fingerprint_is_unchanged():
    entry = json.loads(PREVIEW_MANIFEST.read_text().splitlines()[0])
    assert entry_fingerprint(SyntheticRunManifest.model_validate(entry)) == (
        "b89dc048d008cac96b1d2426c36d4246efee49d9f4ad36c300d33a8bd9ca89a0"
    )


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class _Snapshot:
    """Answers each catalogue read in order with fixed rows."""

    def __init__(self, *results):
        self._results = list(results)

    def execute(self, statement):
        return _Rows(self._results.pop(0))


def _observation():
    return RetainedObservation(
        observation_id=IDENTITY, acquisition_id=None, origin=None,
        reported_value=RetainedNumber.encode(-0.0), normalized_value=RetainedNumber.encode(1e20),
        canonical_value=RetainedNumber.encode(math.nan), output_value=RetainedNumber.encode(None),
        native_time_hours=RetainedNumber.encode(0.1), evaluation_time_hours=RetainedNumber.encode(2.5),
        timestamp_utc=WHEN, quality="good", nonnumeric_kind=None, value_text="µ", exclusion=None,
        normalized_id=IDENTITY, raw_measurement_id=None, metric_mapping_id=None, sample_id=None,
        assay_method=None, ingestion_job_id=None, data_source_id=None, metric_version=2,
        source_unit_id=None, canonical_unit_id=None, unit_resolution="direct",
        unit_evidence={"µ": [1, 2.5, None]}, unit_review=None,
    )


def _written_line(record) -> bytes:
    writer = _ChunkWriter(None, None, None, None, lambda: None)
    writer.append(record)
    return bytes(writer.buffer)


def test_a_stored_retained_observation_line_is_unchanged():
    assert _written_line(_observation()) == (
        b'{"acquisition_id":null,"assay_method":null,"canonical_unit_id":null,'
        b'"canonical_value":{"hexadecimal":null,"kind":"nan"},"data_source_id":null,'
        b'"evaluation_time_hours":{"hexadecimal":"0x1.4000000000000p+1","kind":"finite"},'
        b'"exclusion":null,"ingestion_job_id":null,"kind":"observation","metric_mapping_id":null,'
        b'"metric_version":2,'
        b'"native_time_hours":{"hexadecimal":"0x1.999999999999ap-4","kind":"finite"},'
        b'"nonnumeric_kind":null,"normalized_id":"3b1f6c1e-2d8e-4a6f-9c3a-0f5d8e7b6a51",'
        b'"normalized_value":{"hexadecimal":"0x1.5af1d78b58c40p+66","kind":"finite"},'
        b'"observation_id":"3b1f6c1e-2d8e-4a6f-9c3a-0f5d8e7b6a51","origin":null,'
        b'"output_value":{"hexadecimal":null,"kind":"null"},"quality":"good",'
        b'"raw_measurement_id":null,"reported_value":{"hexadecimal":"-0x0.0p+0","kind":"finite"},'
        b'"sample_id":null,"schema_version":1,"source_unit_id":null,'
        b'"timestamp_utc":"2026-10-22T09:30:00Z","unit_evidence":{"\\u00b5":[1,2.5,null]},'
        b'"unit_resolution":"direct","unit_review":null,"value_text":"\\u00b5"}\n'
    )


def test_a_stored_retained_provenance_line_is_unchanged():
    record = RetainedProvenance(category="source", identity=IDENTITY, facts={"µ": [-0.0, 1e20]})
    assert _written_line(record) == (
        b'{"category":"source","facts":{"\\u00b5":[-0.0,1e+20]},'
        b'"identity":"3b1f6c1e-2d8e-4a6f-9c3a-0f5d8e7b6a51","kind":"provenance","schema_version":1}\n'
    )


def test_a_retained_root_digest_is_unchanged():
    chunk = RetainedChunkReference(
        ordinal=0, blob_id=IDENTITY, storage_key="chunks/µ", sha256="a" * 64,
        byte_length=10, record_count=1, kind="observations",
    )
    source = RetainedSourceReference(
        data_source_id=IDENTITY, uploaded_file_id=IDENTITY, role="original_upload",
        original_storage_key="uploads/µ.csv", storage_key="sources/µ.csv", sha256="b" * 64,
        byte_length=0, provenance_chunk_ordinal=0,
    )
    context = _Document(name="µ", value=1e20, nested={"b": -0.0, "a": None})
    assert _root_digest(context, [chunk], [source]) == (
        "1f8558106d8af3160e852c8bc5bcd0478adf2b1c9f3f9e5da5af72aa251d02c9"
    )


def test_an_experiment_change_digest_is_unchanged(monkeypatch):
    staged = {}

    class _Staged(Exception):
        pass

    def capture(db, **event):
        staged.update(event["after"])
        raise _Staged

    monkeypatch.setattr(experiments, "log_event", capture)
    context = SimpleNamespace(request=SimpleNamespace(operation="update"), audit=None, workspace_id=IDENTITY)
    experiment = SimpleNamespace(id=IDENTITY, record_revision=3, context_revision=2)
    with pytest.raises(_Staged):
        experiments.record_experiment_change(
            None, context, experiment, {"µ": Decimal("1.20")}, {"when": WHEN, "v": [-0.0, 1e20]},
            reason="µ",
        )
    assert staged["digest"] == (
        "3b414b92dd30e66fb6e2bfa7f240cb92f4378cdbbe489bfec7c2091bf632104b"
    )


def test_the_scientific_catalogue_fingerprint_is_unchanged():
    snapshot = _Snapshot(
        [{"id": 1, "code": "µ", "molar_mass": Decimal("1.20"), "created_at": WHEN}],
        [{"id": IDENTITY, "symbol": "°C", "factor": -0.0}],
    )
    assert scientific_catalog_fingerprint(snapshot) == (
        "4d871b4a2cad5a9d2b9d2f0956ed5a0da7829fb1de511967067b842efcc3d2d8"
    )


def test_unit_evidence_fingerprints_are_unchanged():
    root = UUID("00000000-0000-4000-8000-000000000001")
    derived = UUID("00000000-0000-4000-8000-000000000002")
    snapshot = _Snapshot(
        [{"id": 7, "code": "glucose", "default_unit_id": derived, "data_type": "numeric",
          "molar_mass": Decimal("180.16"), "method": None, "basis": "µ", "wavelength": None,
          "assay_type": None}],
        [{"id": root, "symbol": "g/L", "unit_type": "concentration",
          "conversion_factor_numerator": 1, "conversion_factor_denominator": 1,
          "conversion_offset_numerator": 0, "conversion_offset_denominator": 1, "base_unit_id": None},
         {"id": derived, "symbol": "mg/L", "unit_type": "concentration",
          "conversion_factor_numerator": 1, "conversion_factor_denominator": 1000,
          "conversion_offset_numerator": 0, "conversion_offset_denominator": 1, "base_unit_id": root}],
        [],
    )
    assert unit_evidence_fingerprints(snapshot) == {"7": "5c0f5f21276908204d4140f20be49cf6233922c989f7f81f3518f000eb7894a0"}


def test_a_series_id_is_unchanged():
    descriptor = SeriesDescriptor(
        acquisition=AcquisitionRead(
            id=IDENTITY, run_id=IDENTITY, source_kind="timeseries", identity_status="recorded",
            native_origin={"schema_version": 1, "kind": "absolute_utc"}, instrument_label="µ",
        ),
        metric_id=IDENTITY, metric_version=2, unit_id=None, unit_symbol="µg/L", method=None,
        basis=None, catalog_fingerprint="c" * 64,
        view=SeriesView(frame="run_relative", run_origin_ts_utc=WHEN, run_origin_kind="declared"),
    )
    assert descriptor.series_id() == (
        "acquisition-v1:7b38f69d98675515edded7e2a6d6c8d52149815dd50bb6059bce0f12ba173dfc"
    )


class _RemapReplay:
    """Holds a failed keyed remap stored under one fingerprint and records the lock taken."""

    def __init__(self, fingerprint):
        self.fingerprint = fingerprint
        self.lock_key = None

    def execute(self, statement, params):
        self.lock_key = params["key"]

    def query(self, model):
        return self

    def filter(self, *conditions):
        self.idempotency_key = conditions[0].right.value
        return self

    def first(self):
        return SimpleNamespace(
            after_json={"fingerprint": self.fingerprint, "status": "job_failed"},
            target_id=str(IDENTITY),
        )


def _replay_remap(monkeypatch, db):
    monkeypatch.setattr(curation, "active_workspace", lambda actor: SimpleNamespace(id=IDENTITY))
    curation._execute_remap_request(
        db, actor=SimpleNamespace(principal_type="user", id=IDENTITY), ctx=None,
        idempotency_key=IDENTITY, operation="remap",
        payload=MetricRemapRequest(measurement_type_code="glucose", reason="µ", clear_unit=True),
        perform=None,
    )


def test_a_keyed_curation_remap_keeps_its_fingerprint_and_lock(monkeypatch):
    replay = _RemapReplay("b181323524e09a02e387972ad67c705490cb0b5ffe669d9738962b7020808efa")
    with pytest.raises(SynchronousRemapError):
        _replay_remap(monkeypatch, replay)
    assert replay.lock_key == 699936068921477663
    assert replay.idempotency_key == (
        "curation-request:09b6ac25718c4a1fdd8acf63874c34f03149eb2aba3a22c145421e6891b82418"
    )
    with pytest.raises(CurationConflictError):
        _replay_remap(monkeypatch, _RemapReplay("0" * 64))


def test_the_derived_metric_lock_key_is_unchanged():
    assert derived_metric_lock_key("derived", IDENTITY, "µ") == 5914915766044742921


def test_an_mcp_draft_command_identity_is_unchanged():
    assert command_identity("µ.create", {"b": [-0.0, 1e20], "a": None}) == (
        '{"bindings": {"a": null, "b": [-0.0, 1e+20]}, "template_key": "\\u00b5.create"}'
    )


def test_a_corpus_source_identity_marker_is_unchanged():
    assert _source_identity(IDENTITY, UUID("00000000-0000-4000-8000-000000000001")) == (
        b'{"data_source_id": "3b1f6c1e-2d8e-4a6f-9c3a-0f5d8e7b6a51", '
        b'"workspace_id": "00000000-0000-4000-8000-000000000001"}\n'
    )


def test_retained_backup_inventory_framing_is_unchanged(tmp_path):
    copied = [
        CopiedFile(key="uploads/µ.csv", role="original_upload", sha256="a" * 64, bytes=12,
                   expected_sha256=None),
        CopiedFile(key="chunks/0", role="chunk", sha256="b" * 64, bytes=3,
                   expected_sha256="b" * 64),
    ]
    inventory = tmp_path / "inventory.jsonl"
    assert write_file_inventory(copied, inventory, checkpoint=lambda: None) == (
        "53b5faaa1cc3ab101f108fe05adf931d4f33f49dec55bc627cfcccb705d01964", 2, 15
    )
    assert inventory.read_bytes() == (
        b'{"bytes":12,"expected_sha256":null,"key":"uploads/\\u00b5.csv",'
        b'"role":"original_upload","sha256":"' + b"a" * 64 + b'"}\n'
        b'{"bytes":3,"expected_sha256":"' + b"b" * 64 + b'","key":"chunks/0","role":"chunk",'
        b'"sha256":"' + b"b" * 64 + b'"}\n'
    )
    assert file_sha256(inventory) == (
        "53b5faaa1cc3ab101f108fe05adf931d4f33f49dec55bc627cfcccb705d01964", 369
    )


def test_a_treatment_identity_is_unchanged():
    assignment = SimpleNamespace(
        kind="factor", factor_id=IDENTITY, factor_version_id=IDENTITY, value_numeric="1.20",
        value_categorical="µ", unit_id=None, dimensionless=True,
    )
    unit = SimpleNamespace(
        conditions=[assignment], sample_role="test", design_role="treatment", block_label="B1",
        replicate_group="R1",
    )
    row = SimpleNamespace(id=IDENTITY, unit=unit, membership="member")
    assert _treatment_id(row, "factor", {IDENTITY}) == (
        "db0c7b6ac9e9762848859413ee02bafff234529f1ab72081a9ec44c39123ed75"
    )
    assert _treatment_id(row, "factor", set()) == (
        "6f97c2bf53db74c8da559d61f93d7385fb85186a451d70ada8af5f3eab169e1b"
    )


def test_a_starter_template_hash_is_unchanged():
    template = StarterTemplate(
        key="µ-template", version=2, title="µ", description="ignored", mode="study",
        slots=(TemplateSlot(name="runs", slot_type="run_ids", minimum=1, maximum=4),),
        items=(TemplateItem(item_key="a", kind="kpi", title="µ", spec={"z": -0.0, "a": 1e20},
                            cites=("b",)),),
    )
    assert template.hash == (
        "c87ae6300a35d5476ca03e82caf2751f37ee0275976d7cbcf96c1c4117e15d6b"
    )


def test_a_catalogue_snapshot_digest_is_unchanged():
    metric = MeasurementType(id=IDENTITY, code="µ", name="Glucose", molar_mass=Decimal("180.16"),
                             created_at=WHEN)
    unit = Unit(id=UUID("00000000-0000-4000-8000-000000000001"), symbol="°C", name="Celsius",
                conversion_factor_numerator=1, conversion_factor_denominator=1)
    assert catalogue_snapshot([metric], [unit], [])["catalogue_digest"] == (
        "d76bf70f3ae5d0f352b30782dfb822e1a9a899c931c29c01ea2063483457ef86"
    )


def test_an_alpha_study_journal_keeps_its_idempotency_keys(tmp_path):
    sent = []
    api = SimpleNamespace(request=lambda method, path, body, headers: sent.append(headers) or {})
    journal = Journal(tmp_path / "journal.json", {"workspace_id": str(IDENTITY), "µ": [1e20]})
    journal.command(api, "µ:create", "POST", "/api/experiments", {"name": "µ"})
    assert sent == [{
        "Idempotency-Key":
            "alpha-study-de02ea88641fdff500209e62d1ff403be02f14401336959c8286de16e563cc6a"
    }]


def test_the_checked_in_corpus_manifest_verifies_its_corpus_fingerprint():
    entries = [json.loads(line) for line in PREVIEW_MANIFEST.read_text().splitlines()]
    _validate_manifest_identity(entries)
    for entry in entries:
        entry["corpus_fingerprint"] = entry["corpus_fingerprint"][:-1] + "0"
    with pytest.raises(ValueError, match="corpus fingerprint mismatch"):
        _validate_manifest_identity(entries)
