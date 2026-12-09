"""The undeclared Effects read retains its original data."""

import json
from itertools import count
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue

from app.services.effects.fit.result import Scale
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from tests import prepared_study_fixtures
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies
from tests.test_study_effects_units import BLOCKED, VALUES


def _assert_read_matches(actual: JsonValue, expected: JsonValue, path: str = "$") -> None:
    assert type(actual) is type(expected), path
    if isinstance(actual, dict) and isinstance(expected, dict):
        assert actual.keys() == expected.keys(), path
        for key, value in actual.items():
            _assert_read_matches(value, expected[key], f"{path}.{key}")
    elif isinstance(actual, list) and isinstance(expected, list):
        assert len(actual) == len(expected), path
        for index, (value, target) in enumerate(zip(actual, expected, strict=True)):
            _assert_read_matches(value, target, f"{path}[{index}]")
    elif isinstance(actual, float):
        assert actual == pytest.approx(expected, rel=1e-12, abs=0), path
    else:
        assert actual == expected, path


def test_undeclared_design_preserves_the_full_effects_read(prepared_studies, monkeypatch):
    ids = count(1)
    monkeypatch.setattr(prepared_study_fixtures, "uuid4", lambda: UUID(int=next(ids)))
    factor = ActiveFactor(UUID(int=100), "Dose", 1)
    response = prepared_studies.response("Titer")
    runs = [
        prepared_studies.run({response.id: value}, {factor.id: dose}, block_label=block)
        for (block, dose), value in zip(BLOCKED, VALUES, strict=True)
    ]
    read, _, _ = study_effects(
        prepared_studies.study([response], runs),
        [factor],
        {response.id: prepared_studies.scale(Scale.RAW)},
        EFFECTS_PLAN,
    )
    expected = Path(__file__).parent / "fixtures" / "study_effects" / "independent_read.json"
    _assert_read_matches(json.loads(read.model_dump_json()), json.loads(expected.read_text()))
