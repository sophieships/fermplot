"""Legacy frozen matrices retain their canonical identity across condition schema changes."""

from uuid import uuid4

from app.core.digests import ARTIFACT_V1, canonical_bytes, canonical_digest
from app.schemas.prepared_study import PreparedStudy
from tests.prepared_study_fixtures import prepared_studies as prepared_studies


def test_frozen_matrix_keeps_its_digest_without_binding_identity(prepared_studies):
    legacy = prepared_studies.study([], [prepared_studies.run({})]).model_dump(mode="json")
    legacy["rows"][0]["unit"]["conditions"] = [
        {
            "id": str(uuid4()),
            "factor_id": str(uuid4()),
            "factor_version_id": str(uuid4()),
            "factor_name": "Dose",
            "kind": "recorded",
            "value_numeric": "7.10",
            "value_categorical": None,
            "unit_id": None,
            "dimensionless": True,
            "provenance": "Frozen run log",
            "reason": None,
        }
    ]
    parsed = PreparedStudy.model_validate_json(canonical_bytes(legacy, ARTIFACT_V1))
    assert canonical_digest(parsed.model_dump(mode="json"), ARTIFACT_V1) == canonical_digest(
        legacy, ARTIFACT_V1
    )
