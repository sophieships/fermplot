"""Current scientific output of frozen real ingestion inputs."""

from time import monotonic

import pytest
from sqlalchemy import create_engine

from tests.scientific_regression.coverage import check_case
from tests.scientific_regression.profile import load_profile
from tests.scientific_regression.readback import readback
from tests.scientific_regression.report import compare
from tests.scientific_regression.runner import collect_case, fixture_setup


@pytest.mark.integration
@pytest.mark.parametrize("case", load_profile().cases, ids=lambda case: case.key)
def test_scientific_regression(guarded_database, tmp_path, monkeypatch, case):
    engine = create_engine(guarded_database.database_url)
    try:
        fixture = fixture_setup(engine, tmp_path / "sources", case, monkeypatch)
        actual, inputs, metadata, publications = collect_case(fixture, case)
        started = monotonic()
        actual["reads"] = readback(fixture, case, publications, actual)
        metadata["readback_seconds"] = monotonic() - started
        check_case(case, actual)
        compare(case, actual, inputs, metadata)
    finally:
        engine.dispose()
