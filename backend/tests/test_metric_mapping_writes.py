"""Metric mapping edit and confirmation through HTTP: bodies, rows and audit."""

from uuid import UUID, uuid4

import pytest

from app.db.database import SessionLocal
from app.kernel.wire import RECEIPT_ID_HEADER, REPLAYED_HEADER
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    DataSource,
    MeasurementType,
    MetricMapping,
    Unit,
)
from tests.unit_resolution_support import (
    ingest_session,
    keyed,
    prepare_ingest_env,
    seed_mapping,
)

pytestmark = pytest.mark.integration

UNRESOLVED = "Unresolved mappings must be assigned a metric before confirmation"


@pytest.fixture
def headers(requires_postgres, monkeypatch, tmp_path):
    return {"Authorization": prepare_ingest_env(monkeypatch, tmp_path)}


def _metric_id(code: str) -> UUID:
    with SessionLocal() as db:
        return db.query(MeasurementType.id).filter(MeasurementType.code == code).scalar()


def _unit_id(symbol: str) -> UUID:
    with SessionLocal() as db:
        return db.query(Unit.id).filter(Unit.symbol == symbol).scalar()


def _row(mapping_id: UUID) -> dict[str, object]:
    with SessionLocal() as db:
        mapping = db.get_one(MetricMapping, mapping_id)
        return {
            column.name: getattr(mapping, column.key) for column in MetricMapping.__table__.columns
        }


def _source_workspace(mapping_id: UUID) -> UUID:
    with SessionLocal() as db:
        mapping = db.get_one(MetricMapping, mapping_id)
        return db.get_one(DataSource, mapping.data_source_id).workspace_id


def _audits(mapping_id: UUID) -> list[AuditLog]:
    with SessionLocal() as db:
        return (
            db.query(AuditLog)
            .filter(AuditLog.target_type == "metric_mapping", AuditLog.target_id == str(mapping_id))
            .order_by(AuditLog.id)
            .all()
        )


def _receipts(operation: str) -> list[CommandReceipt]:
    with SessionLocal() as db:
        return db.query(CommandReceipt).filter(CommandReceipt.operation == operation).all()


def _patch(client, headers, mapping_id: UUID, body: dict, *, key: str | None = None):
    return client.patch(
        f"/api/metric-mappings/{mapping_id}", json=body, headers=keyed(headers, key)
    )


def _confirm(
    client, headers, mapping_id: UUID, body: dict | None = None, *, key: str | None = None
):
    return client.post(
        f"/api/metric-mappings/{mapping_id}/confirm", json=body, headers=keyed(headers, key)
    )


def test_update_assigns_an_existing_metric_and_unit_and_confirms(client, headers):
    mapping_id = seed_mapping()
    glucose, grams_per_liter = _metric_id("glucose"), _unit_id("g/L")

    response = _patch(
        client,
        headers,
        mapping_id,
        {
            "measurement_type_code": "glucose",
            "unit_symbol": "g/L",
            "confirm": True,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(mapping_id)
    assert body["current_metric"]["code"] == "glucose"
    assert body["unit"]["symbol"] == "g/L"
    assert body["resolution_method"] == "manual"
    assert body["unit_resolution"] == "resolved"
    assert body["is_confirmed"] is True
    assert [candidate["code"] for candidate in body["candidates"]] == ["od_600", "glucose"]
    row = _row(mapping_id)
    assert (
        row["measurement_type_id"],
        row["unit_id"],
        row["unit_resolution"],
        row["resolution_method"],
        row["candidates_json"],
        row["is_confirmed"],
    ) == (glucose, grams_per_liter, "resolved", "manual", ["od_600", "glucose"], True)
    (receipt,) = _receipts("metric_mapping.update")
    assert (receipt.status_code, receipt.result_kind, receipt.result_id) == (
        200,
        "metric_mapping",
        mapping_id,
    )
    assert response.headers[RECEIPT_ID_HEADER] == str(receipt.id)
    (audit,) = _audits(mapping_id)
    assert audit.action == "update"
    assert audit.workspace_id == _source_workspace(mapping_id)
    assert {
        key: audit.before_json[key]
        for key in ("measurement_type_code", "unit_symbol", "resolution_method", "is_confirmed")
    } == {
        "measurement_type_code": "od_600",
        "unit_symbol": None,
        "resolution_method": "fuzzy",
        "is_confirmed": False,
    }
    assert {
        key: audit.after_json[key]
        for key in ("measurement_type_code", "unit_symbol", "resolution_method", "is_confirmed")
    } == {
        "measurement_type_code": "glucose",
        "unit_symbol": "g/L",
        "resolution_method": "manual",
        "is_confirmed": True,
    }


def test_naming_the_assumed_default_unit_stops_the_assumption(client, headers):
    grams_per_liter = _unit_id("g/L")
    mapping_id = seed_mapping(
        unit_id=grams_per_liter,
        unit_resolution="absent_default",
        unit_origin="metric_default",
        unit_symbol_raw=None,
        resolution_method="exact",
    )

    response = _patch(client, headers, mapping_id, {"unit_id": str(grams_per_liter)})

    assert response.status_code == 200, response.text
    assert response.json()["unit_resolution"] == "resolved"
    assert response.json()["resolution_method"] == "exact"
    row = _row(mapping_id)
    assert (row["unit_id"], row["unit_resolution"], row["unit_origin"]) == (
        grams_per_liter,
        "resolved",
        "mapping",
    )
    (audit,) = _audits(mapping_id)
    assert (audit.action, audit.before_json["unit_origin"], audit.after_json["unit_origin"]) == (
        "update",
        "metric_default",
        "mapping",
    )


def test_naming_the_header_unit_records_an_operator_choice(client, headers):
    grams_per_liter = _unit_id("g/L")
    mapping_id = seed_mapping(
        unit_id=grams_per_liter,
        unit_resolution="resolved",
        unit_origin="header",
        unit_symbol_raw="g/L",
        resolution_method="exact",
    )

    response = _patch(client, headers, mapping_id, {"unit_id": str(grams_per_liter)})

    assert response.status_code == 200, response.text
    assert _row(mapping_id)["unit_origin"] == "mapping"
    (audit,) = _audits(mapping_id)
    assert (
        audit.before_json["unit_origin"],
        audit.after_json["unit_origin"],
        audit.after_json["resolution_method"],
    ) == (
        "header",
        "mapping",
        "exact",
    )


@pytest.mark.parametrize("resolution", ["resolved", "explicit_unresolved"])
def test_clearing_a_unit_records_that_none_is_supplied(client, headers, resolution):
    unit_id = _unit_id("g/L") if resolution == "resolved" else None
    mapping_id = seed_mapping(
        unit_id=unit_id,
        unit_origin="header" if unit_id is not None else None,
        unit_resolution=resolution,
        is_confirmed=True,
    )

    response = _patch(client, headers, mapping_id, {"clear_unit": True})

    assert response.status_code == 200, response.text
    assert response.json()["unit"] is None
    assert response.json()["unit_resolution"] == "absent"
    row = _row(mapping_id)
    assert (row["unit_id"], row["unit_resolution"], row["unit_origin"]) == (None, "absent", None)
    (audit,) = _audits(mapping_id)
    assert (audit.before_json["unit_resolution"], audit.after_json["unit_resolution"]) == (
        resolution,
        "absent",
    )


def test_noop_update_writes_no_audit_and_keeps_the_method(client, headers):
    grams_per_liter = _unit_id("g/L")
    mapping_id = seed_mapping(
        unit_id=grams_per_liter,
        unit_resolution="resolved",
        unit_origin="mapping",
        resolution_method="exact",
        confidence=100.0,
        candidates_json=[],
    )
    before = _row(mapping_id)
    first = client.get(
        f"/api/data-sources/{before['data_source_id']}/metric-mappings", headers=headers
    )

    response = _patch(
        client,
        headers,
        mapping_id,
        {
            "measurement_type_code": "od_600",
            "unit_symbol": "g/L",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json() == first.json()["mappings"][0]
    assert response.json()["resolution_method"] == "exact"
    assert _row(mapping_id) == before
    assert _audits(mapping_id) == []
    assert len(_receipts("metric_mapping.update")) == 1


def test_an_edit_that_moves_an_ignored_channel_off_its_rule_drops_the_reason(client, headers):
    mapping_id = seed_mapping(
        measurement_type_id=None,
        resolution_method="profile",
        confidence=0.0,
        candidates_json=None,
        ignore_reason="setpoint",
    )

    response = _patch(client, headers, mapping_id, {"measurement_type_code": "glucose"})

    assert response.status_code == 200, response.text
    read = response.json()
    assert (read["resolution_method"], read["current_metric"]["code"]) == ("manual", "glucose")
    assert (read["ignore_reason"], _row(mapping_id)["ignore_reason"]) == (None, None)
    (audit,) = _audits(mapping_id)
    assert (audit.before_json["ignore_reason"], audit.after_json["ignore_reason"]) == (
        "setpoint",
        None,
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [("candidates", ["glucose"]), ("resolution_method", "manual"), ("confidence", 100.0)],
)
def test_mapping_patch_refuses_removed_fields(client, headers, field, value):
    mapping_id = seed_mapping()
    before = _row(mapping_id)

    response = _patch(client, headers, mapping_id, {field: value})

    assert response.status_code == 422, response.text
    (detail,) = response.json()["detail"]
    assert (detail["loc"], detail["type"]) == (["body", field], "extra_forbidden")
    assert _row(mapping_id) == before


def test_confirm_records_one_review_audit_with_its_note(client, headers):
    mapping_id = seed_mapping()

    first = _confirm(client, headers, mapping_id, {"note": "checked against the batch record"})
    second = _confirm(client, headers, mapping_id, {"note": "again"})

    assert first.status_code == 200, first.text
    assert first.json()["is_confirmed"] is True
    assert second.status_code == 200, second.text
    assert second.json() == first.json()
    assert _row(mapping_id)["is_confirmed"] is True
    (audit,) = _audits(mapping_id)
    assert audit.action == "review"
    assert audit.before_json["is_confirmed"] is False
    assert audit.after_json["is_confirmed"] is True
    assert audit.after_json["note"] == "checked against the batch record"
    assert len(_receipts("metric_mapping.confirm")) == 2


def _inactive_metric() -> str:
    with SessionLocal() as db:
        db.add(
            MeasurementType(
                id=uuid4(),
                code="retired_signal",
                name="Retired signal",
                current_version=1,
                is_active=False,
            )
        )
        db.commit()
    return "retired_signal"


@pytest.mark.parametrize(
    ("case", "detail"),
    [
        (
            "unknown_metric",
            {"code": "metric_not_found", "message": "Active metric 'no_such_metric' not found"},
        ),
        (
            "inactive_metric",
            {"code": "metric_not_found", "message": "Active metric 'retired_signal' not found"},
        ),
        ("unknown_unit_id", {"code": "unit_not_found"}),
        (
            "unknown_unit_symbol",
            {"code": "unit_not_found", "message": "Unit 'no-such-unit' not found"},
        ),
        ("confirm_unresolved", {"code": "mapping_unresolved", "message": UNRESOLVED}),
    ],
)
def test_update_refusals_write_nothing(client, headers, case, detail):
    mapping_id = (
        seed_mapping(measurement_type_id=None) if case == "confirm_unresolved" else seed_mapping()
    )
    missing_unit = uuid4()
    body = {
        "unknown_metric": {"measurement_type_code": "no_such_metric"},
        "inactive_metric": {"measurement_type_code": _inactive_metric()},
        "unknown_unit_id": {"unit_id": str(missing_unit)},
        "unknown_unit_symbol": {"unit_symbol": "no-such-unit"},
        "confirm_unresolved": {"unit_symbol": "g/L", "confirm": True},
    }[case]
    if case == "unknown_unit_id":
        detail = {**detail, "message": f"Unit {missing_unit} not found"}
    before = _row(mapping_id)

    response = _patch(client, headers, mapping_id, body)

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == detail
    assert _row(mapping_id) == before
    assert _audits(mapping_id) == []
    assert _receipts("metric_mapping.update") == []


def test_confirm_of_an_unresolved_mapping_is_refused(client, headers):
    mapping_id = seed_mapping(measurement_type_id=None)
    before = _row(mapping_id)

    response = _confirm(client, headers, mapping_id, {"note": "looks right"})

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {"code": "mapping_unresolved", "message": UNRESOLVED}
    assert _row(mapping_id) == before
    assert _audits(mapping_id) == []
    assert _receipts("metric_mapping.confirm") == []


@pytest.mark.parametrize("write", ["update", "confirm"])
def test_mapping_writes_below_technician_are_refused(client, headers, monkeypatch, write):
    mapping_id = seed_mapping()
    before = _row(mapping_id)
    viewer = ingest_session("viewer")
    viewer_headers = {"Authorization": viewer}

    response = (
        _patch(client, viewer_headers, mapping_id, {"measurement_type_code": "glucose"})
        if write == "update"
        else _confirm(client, viewer_headers, mapping_id)
    )

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == {"code": "workspace_permission_denied"}
    assert _row(mapping_id) == before
    assert _audits(mapping_id) == []
    assert _receipts(f"metric_mapping.{write}") == []


@pytest.mark.parametrize(
    ("write", "body", "repeated", "changed"),
    [
        (
            "update",
            {"measurement_type_code": "glucose"},
            {"measurement_type_code": "glucose", "unit_id": None, "confirm": False},
            {"measurement_type_code": "od_600"},
        ),
        ("confirm", {"note": "checked"}, {"note": "checked"}, {"note": "checked twice"}),
    ],
)
def test_a_repeated_idempotency_key_replays_and_a_reused_one_is_refused(
    client, headers, write, body, repeated, changed
):
    mapping_id = seed_mapping()
    send = _patch if write == "update" else _confirm
    key = str(uuid4())

    first = send(client, headers, mapping_id, body, key=key)
    replay = send(client, headers, mapping_id, repeated, key=key)
    reused = send(client, headers, mapping_id, changed, key=key)

    assert first.status_code == 200, first.text
    assert REPLAYED_HEADER not in first.headers
    assert replay.status_code == 200, replay.text
    assert replay.headers[REPLAYED_HEADER] == "true"
    assert replay.headers[RECEIPT_ID_HEADER] == first.headers[RECEIPT_ID_HEADER]
    assert replay.json() == first.json()
    assert reused.status_code == 409, reused.text
    assert reused.json()["detail"]["code"] == "idempotency_key_mismatch"
    assert len(_audits(mapping_id)) == 1
    assert len(_receipts(f"metric_mapping.{write}")) == 1


def test_an_invalid_idempotency_key_is_refused(client, headers):
    mapping_id = seed_mapping()

    response = _confirm(client, headers, mapping_id, key="short")

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {
        "code": "idempotency_key_invalid",
        "message": "The Idempotency-Key header has an invalid format.",
    }
    assert _row(mapping_id)["is_confirmed"] is False


def test_an_update_without_an_idempotency_key_is_refused(client, headers):
    mapping_id = seed_mapping()
    before = _row(mapping_id)

    response = client.patch(
        f"/api/metric-mappings/{mapping_id}",
        json={"measurement_type_code": "glucose"},
        headers=headers,
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {
        "code": "idempotency_key_required",
        "message": "Send an Idempotency-Key header with this request.",
    }
    assert _row(mapping_id) == before
    assert _audits(mapping_id) == []
    assert _receipts("metric_mapping.update") == []


def test_a_confirmation_without_an_idempotency_key_commits_and_its_repeat_changes_nothing(
    client, headers
):
    mapping_id = seed_mapping()
    path = f"/api/metric-mappings/{mapping_id}/confirm"

    first = client.post(path, headers=headers)
    repeat = client.post(path, headers=headers)

    assert first.status_code == 200, first.text
    assert repeat.status_code == 200, repeat.text
    assert REPLAYED_HEADER not in repeat.headers
    receipts = _receipts("metric_mapping.confirm")
    assert {str(receipt.id) for receipt in receipts} == {
        first.headers[RECEIPT_ID_HEADER],
        repeat.headers[RECEIPT_ID_HEADER],
    }
    assert all(receipt.result_id == mapping_id for receipt in receipts)
    assert _row(mapping_id)["is_confirmed"] is True
    assert len(_audits(mapping_id)) == 1
