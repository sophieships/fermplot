"""The OpenAPI document matches its committed golden snapshot."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.main import app

pytestmark = pytest.mark.core

SNAPSHOT = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "contracts"
    / "fixtures"
    / "golden"
    / "openapi.json"
)


def test_openapi_document_matches_the_committed_snapshot(golden):
    document = json.dumps(app.openapi(), sort_keys=True, indent=2, ensure_ascii=False) + "\n"

    golden(SNAPSHOT, document, "golden-openapi")
