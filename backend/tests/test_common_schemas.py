"""Shared schema policies preserve the distinct public lane contracts."""

import json
from uuid import UUID

import pytest
from pydantic import TypeAdapter, ValidationError

from app.schemas.artifacts import ArtifactReceiptRead
from app.schemas.boards import BoardItemLayout, BoardReceiptRead
from app.schemas.common import Digest, Revision
from app.schemas.experiment_moves import MoveCommandReceiptRead
from app.schemas.experiment_responses import JobCommandReceiptRead
from app.schemas.experiments import CommandReceiptRead
from app.schemas.report_exports import ReportExportReceiptRead
from app.schemas.reports import ReportPublicationReceiptRead
from app.schemas.response_input_discovery import DiscoverySelection
from app.schemas.retained_inputs import RetainedProvenance
from app.schemas.screening_imports import ScreeningRevision

IDENTITY = UUID("00000000-0000-4000-8000-000000000001")


def test_closed_models_keep_coercion_and_strict_input_distinct():
    assert BoardItemLayout(column_span="4").column_span == 4
    with pytest.raises(ValidationError, match="int_type"):
        DiscoverySelection(limit="4")
    for model in (BoardItemLayout(), DiscoverySelection()):
        with pytest.raises(ValidationError, match="extra_forbidden"):
            type(model).model_validate({"unexpected": True})
        field = "column_span" if isinstance(model, BoardItemLayout) else "limit"
        with pytest.raises(ValidationError, match="frozen_instance"):
            setattr(model, field, 2)
    selected = DiscoverySelection.model_validate_json(json.dumps({"ids": [str(IDENTITY)]}))
    assert selected.ids == [IDENTITY]


def test_revision_and_digest_validation_preserve_domain_narrowing():
    revision = TypeAdapter(Revision)
    screening = TypeAdapter(ScreeningRevision)
    for value in ("0", "1", "9" * 19):
        assert revision.validate_python(value) == screening.validate_python(value) == value
    assert revision.validate_python("9" * 20) == "9" * 20
    for value in ("9" * 20, "01", "-1", "1.0", 1):
        with pytest.raises(ValidationError):
            screening.validate_python(value)
    for value in ("01", "-1", "1.0", 1):
        with pytest.raises(ValidationError):
            revision.validate_python(value)
    digest = TypeAdapter(Digest)
    assert digest.validate_python("abcdef0123456789" * 4) == "abcdef0123456789" * 4
    for value in ("A" * 64, "0" * 63, "0" * 65, "g" * 64):
        with pytest.raises(ValidationError):
            digest.validate_python(value)


def test_retained_schema_version_still_rejects_boolean_and_float_versions():
    payload = {"category": "source", "identity": str(IDENTITY), "facts": {}}
    assert RetainedProvenance.model_validate_json(json.dumps(payload)).schema_version == 1
    for version in (True, 1.0, "1"):
        with pytest.raises(ValidationError, match="schema_version must be an integer"):
            RetainedProvenance.model_validate_json(json.dumps({**payload, "schema_version": version}))


@pytest.mark.parametrize(
    "model,kind,result_fields,closed",
    [
        (CommandReceiptRead, "experiment", {"record_revision": "0", "context_revision": "1"}, False),
        (MoveCommandReceiptRead, "experiment_move", {"experiments": []}, False),
        (JobCommandReceiptRead, "response_job", {}, False),
        (ArtifactReceiptRead, "artifact", {"record_revision": "0"}, True),
        (BoardReceiptRead, "board", {"record_revision": "0"}, True),
        (ReportPublicationReceiptRead, "report_publication", {"record_revision": "0"}, True),
        (ReportExportReceiptRead, "report_export", {"record_revision": "0"}, True),
    ],
)
def test_named_receipts_keep_result_types_and_lane_configuration(model, kind, result_fields, closed):
    payload = {
        "receipt_id": str(IDENTITY), "operation": "create", "idempotency_key": "key",
        "status_code": 201, "committed_at": "2026-09-09T00:00:00Z",
        "result": {"kind": kind, "id": str(IDENTITY), **result_fields},
    }
    receipt = model.model_validate_json(json.dumps(payload))
    assert model.model_validate_json(receipt.model_dump_json()) == receipt
    schema = model.model_json_schema()
    assert schema["title"] == model.__name__
    assert schema["properties"]["result"] == {"$ref": f"#/$defs/{type(receipt.result).__name__}"}
    with pytest.raises(ValidationError):
        model.model_validate_json(json.dumps({**payload, "result": {"kind": kind}}))
    if closed:
        with pytest.raises(ValidationError, match="extra_forbidden"):
            model.model_validate_json(json.dumps({**payload, "unexpected": True}))
        with pytest.raises(ValidationError, match="frozen_instance"):
            receipt.status_code = 200
    else:
        assert model.model_validate_json(json.dumps({**payload, "unexpected": True})) == receipt
        receipt.status_code = 200
        assert receipt.status_code == 200
    if model is JobCommandReceiptRead:
        assert receipt.result.record_revision is None
        assert receipt.result.context_revision is None
        assert receipt.result.control_revision is None
