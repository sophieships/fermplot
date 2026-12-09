"""The undeclared Effects read retains its original bytes."""

from itertools import count
from pathlib import Path
from uuid import UUID

from app.services.effects.fit.result import Scale
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from tests import prepared_study_fixtures
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies
from tests.test_study_effects_units import BLOCKED, VALUES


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
    assert read.model_dump_json() == expected.read_text().rstrip()
