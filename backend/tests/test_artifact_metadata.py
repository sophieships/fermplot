"""Artifact kind metadata and canonical encoding require no persisted study or retained result."""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.auth import require_auth
from app.schemas.auth import Principal
from app.services.artifact_canonical import CanonicalizationError, canonical_bytes


def test_artifact_kinds_report_the_schemas_the_frontend_shares(client, monkeypatch):
    actor = Principal(
        id=uuid4(), display_name="Synthetic reader", principal_type="user", roles=["viewer"]
    )
    monkeypatch.setitem(client.app.dependency_overrides, require_auth, lambda: actor)
    listed = client.get("/api/artifact-kinds")
    assert listed.status_code == 200, listed.text
    kinds = {entry["kind"]: entry for entry in listed.json()["kinds"]}
    assert set(kinds) == {"timeseries:v1", "response_table:v1", "kpi:v1", "markdown:v1"}
    for entry in kinds.values():
        assert entry["renderer_profile"] == "interactive-v1"
        assert entry["spec_schema"]["type"] == "object"
        assert entry["payload_schema"]["type"] == "object"
    assert kinds["markdown:v1"]["supports_async_preparation"] is False


def test_canonical_payload_bytes_are_stable_and_finite():
    assert canonical_bytes({"b": 1, "a": [2, -0.0]}) == b'{"a":[2,0.0],"b":1}'
    assert canonical_bytes({"unicode": "µ"}) == '{"unicode":"µ"}'.encode()
    assert canonical_bytes({"d": Decimal("1.10")}) == b'{"d":"1.1"}'
    assert canonical_bytes({"d": Decimal("1E+2")}) == b'{"d":"100"}'
    assert canonical_bytes({"d": Decimal("-0.00")}) == b'{"d":"0"}'
    with pytest.raises(CanonicalizationError):
        canonical_bytes({"value": float("inf")})
    with pytest.raises(CanonicalizationError):
        canonical_bytes({"value": Decimal("NaN")})
    with pytest.raises(CanonicalizationError):
        canonical_bytes({"when": datetime(2026, 1, 1, tzinfo=timezone.utc), "bad": {1: "x"}})
