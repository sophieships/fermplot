"""Read and validate immutable analysis convention versions."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from sqlalchemy import delete, insert, update
from sqlalchemy.exc import IntegrityError

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.db.database import SessionLocal
from app.models.analysis_conventions import AnalysisConventionVersion
from app.schemas.analysis_conventions import AnalysisConventionsV1

_URL = "/api/analysis-conventions"
_DOCUMENT = {"schema_version": 1, "confidence_level": 0.95, "power": 0.80}


@pytest.fixture
def signed_in(requires_postgres, api_client, principal_factory):
    return api_client(principal=principal_factory(principal_type="user", roles=[]))


@pytest.mark.integration
def test_current_conventions_return_seeded_values(signed_in):
    response = signed_in.get(_URL)
    assert response.status_code == 200, response.text
    body = response.json()
    created_at = datetime.fromisoformat(body.pop("created_at"))
    assert created_at.utcoffset() == UTC.utcoffset(None)
    assert body == {
        "version": 2,
        "document": {
            "schema_version": 1,
            "confidence_level": 0.95,
            "power": 0.80,
            "repeat_relative_difference": 0.10,
        },
        "reason": "Add a relative spread advisory for balance assay repeats.",
    }


@pytest.mark.integration
def test_higher_version_becomes_current_and_preserves_the_previous_version(signed_in):
    original = signed_in.get(_URL).json()
    with SessionLocal.begin() as db:
        db.execute(
            insert(AnalysisConventionVersion).values(
                version=3,
                document=_DOCUMENT,
                document_digest=canonical_digest(_DOCUMENT, ARTIFACT_V1),
                reason="Record the same values for a new approval.",
                actor_name="Test reviewer",
            )
        )

    current = signed_in.get(_URL)
    assert current.status_code == 200, current.text
    assert current.json()["version"] == 3
    assert current.json()["reason"] == "Record the same values for a new approval."
    previous = signed_in.get(f"{_URL}/2")
    assert previous.status_code == 200, previous.text
    assert previous.json() == original


@pytest.mark.integration
@pytest.mark.parametrize(
    "statement",
    [
        pytest.param(update(AnalysisConventionVersion).values(reason="Edited"), id="update"),
        pytest.param(delete(AnalysisConventionVersion), id="delete"),
    ],
)
def test_database_refuses_changes_to_version_rows(requires_postgres, statement):
    with pytest.raises(IntegrityError, match="rows are immutable"), SessionLocal.begin() as db:
        db.execute(statement.where(AnalysisConventionVersion.version == 1))


@pytest.mark.parametrize(
    "field, value",
    [
        ("confidence_level", 0.90),
        ("power", 0.90),
        ("confidence_level", "0.95"),
        ("schema_version", 2),
        ("schema_version", True),
        ("unknown", True),
    ],
)
def test_document_refuses_unaccepted_values_and_fields(field, value):
    with pytest.raises(ValidationError) as refused:
        AnalysisConventionsV1.model_validate({**_DOCUMENT, field: value})
    assert [error["loc"] for error in refused.value.errors()] == [(field,)]


@pytest.mark.integration
def test_unknown_convention_version_is_not_found(signed_in):
    response = signed_in.get(f"{_URL}/999")
    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "not_found"}}


@pytest.mark.integration
@pytest.mark.parametrize("path", [_URL, f"{_URL}/1"])
def test_conventions_require_sign_in(requires_postgres, api_client, jwt_session_mode, path):
    response = api_client().get(path)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json() == {"detail": "Missing session token"}
