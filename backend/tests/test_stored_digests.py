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

from app.core.ambr.options import channel_token, manifest_digest
from app.core.source_interpretation import SourceInterpretation
from app.db.corpus.fingerprint import entry_fingerprint
from app.db.corpus.manifest import SyntheticRunManifest
from app.db.corpus.workspace_lock import workspace_lock_key
from app.models.screening import ScreeningImportMode, ScreeningPlateFormat
from app.services.command_receipts import advisory_lock_key, canonical_request_hash
from app.services.experiment_context import encoded_context
from app.services.experiment_responses import canonical_spec_digest
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.response_jobs import job_request_hash
from app.services.retained_storage_operations import document_digest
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
