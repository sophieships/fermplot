"""Strict metadata input and scoped request identity contracts."""

from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.core.commands import require_idempotency_key
from app.schemas.experiments import ExperimentCreate, ExperimentPatch
from app.services.command_receipts import canonical_request_hash


@pytest.mark.parametrize(
    "body",
    [
        {"name": "  ", "experiment_type": "other"},
        {"name": "Study", "experiment_type": "unknown"},
        {"name": "Study", "experiment_type": "other", "workspace_id": str(uuid4())},
        {"name": "Study", "experiment_type": "other", "objective": "a" * 10001},
    ],
)
def test_create_rejects_invalid_or_server_owned_fields(body):
    with pytest.raises(ValidationError):
        ExperimentCreate.model_validate(body)


@pytest.mark.parametrize(
    "body", [{}, {"name": None}, {"experiment_type": None}, {"status": "active"}]
)
def test_patch_requires_explicit_valid_metadata(body):
    with pytest.raises(ValidationError):
        ExperimentPatch.model_validate(body)


def test_optional_blanks_clear_and_omitted_patch_fields_stay_omitted():
    assert ExperimentPatch(program="  ").model_dump(exclude_unset=True) == {"program": None}
    created = ExperimentCreate(name=" Study ", experiment_type="other", objective=" Goal ")
    assert created.name == "Study"
    assert created.objective == "Goal"


@pytest.mark.parametrize("key", [None, "short", "no spaces allowed", "a" * 129])
def test_idempotency_keys_are_bounded_and_required(key):
    with pytest.raises(HTTPException) as caught:
        require_idempotency_key(key)
    assert caught.value.status_code == 422


def test_command_identity_canonicalizes_body_order_but_includes_path_and_precondition():
    common = dict(path={"experiment_id": "one"}, precondition='"experiment:one:1"')
    first = canonical_request_hash(body={"name": "Study", "program": "A"}, **common)
    assert first == canonical_request_hash(body={"program": "A", "name": "Study"}, **common)
    assert first != canonical_request_hash(
        body={"name": "Study", "program": "A"},
        path={"experiment_id": "two"},
        precondition=common["precondition"],
    )
    assert first != canonical_request_hash(
        body={"name": "Study", "program": "A"},
        path=common["path"],
        precondition='"experiment:one:2"',
    )
