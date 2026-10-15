from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType


@pytest.mark.integration
def test_metric_search_matches_alternative_names(guarded_database, api_client, principal_factory):
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            db.add_all(
                [
                    MeasurementType(
                        id=uuid4(),
                        code="qzx_density",
                        name="Qzx Density",
                        alternative_names=["QZX600", "Qzx 600"],
                    ),
                    MeasurementType(
                        id=uuid4(),
                        code="qzx_scalar_aliases",
                        name="Scalar aliases",
                        alternative_names="QZX600",
                    ),
                    MeasurementType(
                        id=uuid4(), code="qzx_unnamed", name="Unnamed", alternative_names=None
                    ),
                ]
            )
            db.flush()
            client = api_client(db=db, principal=principal_factory())

            by_alias = client.get("/api/metrics", params={"search": "qzx600"})
            by_name = client.get("/api/metrics", params={"search": "Qzx"})
            literal_percent = client.get("/api/metrics", params={"search": "QZX%"})
            last_page = client.get(
                "/api/metrics", params={"search": "Qzx", "limit": 2, "offset": 2}
            )
    finally:
        engine.dispose()

    assert by_alias.status_code == 200, by_alias.text
    assert by_alias.json()["total"] == 1
    assert [row["code"] for row in by_alias.json()["metrics"]] == ["qzx_density"]
    assert [row["code"] for row in by_name.json()["metrics"]] == [
        "qzx_density",
        "qzx_scalar_aliases",
        "qzx_unnamed",
    ]
    assert literal_percent.json() == {"metrics": [], "total": 0, "limit": 50, "offset": 0}
    assert last_page.json()["total"] == 3
    assert [row["code"] for row in last_page.json()["metrics"]] == ["qzx_unnamed"]
