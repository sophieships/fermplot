"""The preview digest: what changes it and what leaves it as it was (#2036)."""

from fractions import Fraction
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import MeasurementType, Unit
from tests.layout_profile_fixtures import CONTROLLER_GERMAN, stress_bytes
from tests.upload_fixtures import _previewed, _staged, previewing as previewing

pytestmark = pytest.mark.integration


def test_the_preview_digest_follows_the_file_the_profile_the_zone_and_each_pinned_entry(
    previewing, client
):
    content = stress_bytes("controller_semicolon_german.csv")
    staged_id = _staged(client, previewing, "export.csv", content)

    def digest(staged=staged_id, profile=CONTROLLER_GERMAN, timezone="Europe/Berlin") -> str:
        return _previewed(client, previewing, staged, profile, timezone)["preview_digest"]

    def change(model, field, value, **match) -> None:
        with Session(engine) as db:
            row = db.query(model).filter_by(**match).one()
            setattr(row, field, value)
            db.commit()

    first = digest()
    assert digest() == first
    assert digest(_staged(client, previewing, "again.csv", content)) == first
    assert digest(_staged(client, previewing, "e.csv", content.replace(b"48,9", b"48,8"))) != first
    assert digest(profile={**CONTROLLER_GERMAN, "number": {"decimal": ",", "missing": ["-"]}}) != (
        first
    )
    assert digest(timezone="UTC") != first

    change(MeasurementType, "method", "unrelated", code="od_600")
    with Session(engine) as db:
        grams = db.query(Unit).filter_by(symbol="g/L").one()
        db.add(Unit(id=uuid4(), symbol="kg/L", name="kg/L", unit_type=grams.unit_type))
        db.commit()
    assert digest() == first

    change(MeasurementType, "method", "probe", code="temperature")
    pinned_metric = digest()
    assert pinned_metric != first

    with Session(engine) as db:
        percent = db.query(Unit).filter_by(symbol="%").one()
        tenth = Unit(id=uuid4(), symbol="‰", name="per mille", unit_type=percent.unit_type)
        tenth.base_unit_id = percent.id
        tenth.set_conversion_factor(Fraction(1, 10))
        db.add(tenth)
        db.commit()
    assert digest() not in {first, pinned_metric}
