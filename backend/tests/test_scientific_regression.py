"""Current scientific output of frozen real ingestion inputs."""

import pytest
from sqlalchemy import create_engine

from tests.scientific_regression.profile import load_profile
from tests.scientific_regression.runner import collect_case, fixture_setup


@pytest.mark.integration
@pytest.mark.parametrize("case", load_profile().cases, ids=lambda case: case.key)
def test_scientific_regression(guarded_database, tmp_path, monkeypatch, case):
    engine = create_engine(guarded_database.database_url)
    try:
        fixture = fixture_setup(engine, tmp_path / "sources", case, monkeypatch)
        actual, inputs, metadata, publications = collect_case(fixture, case)
        if case.key == "preview-0001":
            sentinel = actual["responses"]["product-max"]["result"]
            assert sentinel["outcome"] == "value"
            assert sentinel["value"]["hexadecimal"] == "0x1.f578811b1d92bp+1"
            assert sentinel["accounting"]["included"] == 7
            assert sentinel["origin_ids"][0]["row_index"] == 6
        from tests.scientific_regression.report import compare

        compare(case, actual, inputs, metadata)
    finally:
        engine.dispose()
