from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType


@pytest.mark.integration
def test_two_measurement_types_cannot_share_a_code(guarded_database):
    engine = create_engine(guarded_database.database_url)
    code = str(uuid4())
    try:
        with Session(engine) as db:
            db.add(MeasurementType(id=uuid4(), code=code, name="First"))
            db.flush()
            db.add(MeasurementType(id=uuid4(), code=code, name="Second"))
            with pytest.raises(IntegrityError):
                db.flush()
    finally:
        engine.dispose()
