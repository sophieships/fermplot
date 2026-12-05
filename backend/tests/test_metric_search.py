from uuid import UUID, uuid4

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


@pytest.mark.integration
def test_metric_list_pages_past_the_default_limit_in_code_order(
    guarded_database, api_client, principal_factory
):
    engine = create_engine(guarded_database.database_url)
    codes = [f"zqp_{index:02d}" for index in range(51)]
    try:
        with Session(engine) as db:
            db.add_all(
                [
                    MeasurementType(id=UUID(int=1000 - index), code=code, name="Zqp Paged")
                    for index, code in enumerate(codes)
                ]
            )
            db.add(
                MeasurementType(id=uuid4(), code="zqp_retired", name="Zqp Paged", is_active=False)
            )
            db.flush()
            client = api_client(db=db, principal=principal_factory())
            first = client.get("/api/metrics", params={"search": "zqp_"}).json()
            second = client.get("/api/metrics", params={"search": "zqp_", "offset": 50}).json()
    finally:
        engine.dispose()

    assert (first["total"], first["limit"], first["offset"]) == (51, 50, 0)
    assert [row["code"] for row in first["metrics"]] == codes[:50]
    assert (second["total"], second["offset"]) == (51, 50)
    assert [row["code"] for row in second["metrics"]] == codes[50:]


@pytest.mark.integration
def test_metric_search_text_is_literal(guarded_database, api_client, principal_factory):
    engine = create_engine(guarded_database.database_url)
    names = {
        "qvb_backslash": "Qvb a\\b",
        "qvb_percent": "Qvb 5% w/v",
        "qvb_underscore": "Qvb x_y",
        "qvb_plain": "Qvb xay 5 w/v ab",
    }
    try:
        with Session(engine) as db:
            db.add_all(
                [MeasurementType(id=uuid4(), code=code, name=name) for code, name in names.items()]
            )
            db.flush()
            client = api_client(db=db, principal=principal_factory())
            found = {
                search: client.get("/api/metrics", params={"search": search}).json()
                for search in ("a\\b", "\\", "5%", "x_y")
            }
    finally:
        engine.dispose()

    assert [row["code"] for row in found["a\\b"]["metrics"]] == ["qvb_backslash"]
    assert [row["code"] for row in found["\\"]["metrics"]] == ["qvb_backslash"]
    assert [row["code"] for row in found["5%"]["metrics"]] == ["qvb_percent"]
    assert [row["code"] for row in found["x_y"]["metrics"]] == ["qvb_underscore"]
