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
    assert literal_percent.json() == {
        "metrics": [],
        "approved_codes": [],
        "total": 0,
        "limit": 50,
        "offset": 0,
    }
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


@pytest.mark.integration
def test_metric_list_filters_by_any_quantity_kind_and_exact_species(
    development_db, api_client, principal_factory
):
    for code, kind, species in (
        ("options_concentration", "concentration", "ethanol"),
        ("options_delivered", "cumulative_amount_delivered", "ethanol"),
        ("options_glucose", "concentration", "glucose"),
        ("options_removed", "cumulative_amount_removed", "ethanol"),
        ("options_unclassified", None, None),
    ):
        development_db.add(
            MeasurementType(code=code, name="Option filter", quantity_kind=kind, species=species)
        )
    development_db.flush()
    client = api_client(db=development_db, principal=principal_factory())
    kinds = [
        ("quantity_kind", "concentration"),
        ("quantity_kind", "cumulative_amount_delivered"),
    ]
    search = [("search", "Option filter")]
    by_kind = client.get("/api/metrics", params=search + kinds)
    by_species = client.get("/api/metrics", params=search + [("species", "ethanol")])
    combined = client.get(
        "/api/metrics", params=search + kinds + [("species", "ethanol"), ("limit", "1")]
    )
    for reply, total, codes in (
        (by_kind, 3, ["options_concentration", "options_delivered", "options_glucose"]),
        (by_species, 3, ["options_concentration", "options_delivered", "options_removed"]),
        (combined, 2, ["options_concentration"]),
    ):
        assert reply.status_code == 200, reply.text
        assert reply.json()["total"] == total
        assert [row["code"] for row in reply.json()["metrics"]] == codes


@pytest.mark.integration
@pytest.mark.parametrize(
    "code", ["product_cell_content", "product_mass_fraction", "product_active_titer"]
)
def test_titer_basis_metric_detail_has_empty_alternative_names(
    development_db, api_client, principal_factory, code
):
    client = api_client(db=development_db, principal=principal_factory())
    reply = client.get(f"/api/metrics/{code}")
    assert reply.status_code == 200, reply.text
    assert reply.json()["alternative_names"] == []


@pytest.mark.integration
def test_metric_list_filters_harvest_titers(development_db, api_client, principal_factory):
    client = api_client(db=development_db, principal=principal_factory())

    codes = set()
    for offset in (0, 2, 4):
        reply = client.get(
            "/api/metrics",
            params={"response_quantity": "harvest_titer", "limit": 2, "offset": offset},
        )
        assert reply.status_code == 200, reply.text
        page = reply.json()
        assert page["total"] == 6
        assert len(page["metrics"]) == 2
        codes.update(row["code"] for row in page["metrics"])

    assert codes == {
        "ethanol_conc",
        "penicillin_conc",
        "product_concentration",
        "product_cell_content",
        "product_mass_fraction",
        "product_active_titer",
    }


@pytest.mark.integration
def test_selected_metrics_include_quantity_kind_and_species(
    development_db, api_client, principal_factory
):
    metric = MeasurementType(
        id=uuid4(),
        code="options_saved_metric",
        name="Saved ethanol concentration",
        quantity_kind="concentration",
        species="ethanol",
        is_active=False,
    )
    unclassified = MeasurementType(id=uuid4(), code="options_saved_plain", name="Unclassified")
    development_db.add_all([metric, unclassified])
    development_db.flush()
    client = api_client(scientific_db=development_db, principal=principal_factory())
    response = client.get(
        "/api/metric-types/selected", params={"ids": [str(metric.id), str(unclassified.id)]}
    )
    assert response.status_code == 200, response.text
    first, second = response.json()["metrics"]
    assert (first["quantity_kind"], first["species"]) == ("concentration", "ethanol")
    assert (second.get("quantity_kind"), second.get("species")) == (None, None)
