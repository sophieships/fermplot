"""Metric catalog writes answer and record through the API on the real database (#1360)."""

from uuid import UUID

import pytest

from tests.factories.catalogue_metrics import catalog_state, create_metric, link_sub_metric
from tests.factories.catalogue_units import create_unit
from tests.factories.platform_admins import commit_admin_memberships, commit_platform_admin

pytestmark = pytest.mark.integration

ADMIN = "Catalog Admin"
UNKNOWN = UUID("00000000-0000-4000-8000-0000000000aa")
UNKNOWN_UNIT = {"code": "metric_default_unit_unknown", "field": "default_unit_id"}
RULES = [{"rule": "warmup", "params": {"duration_hours": 0.5}, "severity": "info"}]


@pytest.fixture
def admin(requires_postgres):
    return commit_platform_admin(ADMIN)


@pytest.fixture
def client(admin, api_client):
    return api_client(principal=admin)


def _audit(state, *actions):
    assert [row.action for row in state.audit] == list(actions)
    assert all(row.workspace_id is None for row in state.audit)
    return state.audit


@pytest.mark.parametrize("name", ["", "  "])
def test_blank_metric_names_are_refused_even_with_a_qualifier(client, name):
    create_metric("cw_existing")
    body = {"display_name": name, "method": "HPLC"}
    assert client.post("/api/metrics", json=body).status_code == 422
    assert client.put("/api/metrics/cw_existing", json=body).status_code == 422


def test_legacy_blank_metric_uses_its_code_in_lists_and_sub_metrics(client):
    parent = create_metric("cw_parent")
    child = create_metric("cw_child", name="")
    link_sub_metric(parent, child, priority=1)

    page = client.get("/api/metrics", params={"search": "cw_"}).json()
    assert {row["code"]: row["display_name"] for row in page["metrics"]} == {
        "cw_parent": "Cw Parent",
        "cw_child": "cw_child",
    }
    detail = client.get("/api/metrics/cw_parent").json()
    assert detail["sub_metrics"][0]["display_name"] == "cw_child"


def test_create_stores_qualifiers_and_sub_metrics_without_a_revision(client):
    create_metric("cw_child_a")
    create_metric("cw_child_b")
    before = catalog_state()

    response = client.post(
        "/api/metrics",
        json={
            "display_name": "Glucose",
            "method": "HPLC",
            "basis": "dry",
            "sub_metrics": [
                {"code": "cw_child_b", "priority": 1},
                {"code": "cw_child_a", "priority": 2},
            ],
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["code"], body["version"], body["method"], body["basis"]) == (
        "glucose_method_hplc_basis_dry",
        1,
        "HPLC",
        "dry",
    )
    assert body["sub_metrics"] == [
        {"code": "cw_child_b", "display_name": "Cw Child B", "priority": 1},
        {"code": "cw_child_a", "display_name": "Cw Child A", "priority": 2},
    ]
    after = catalog_state()
    assert after.revisions == before.revisions
    (row,) = _audit(after, "create")
    assert (row.target_type, row.target_id, row.after_json["code"]) == (
        "metric",
        body["id"],
        body["code"],
    )
    assert after.epoch > before.epoch


REFUSED_WRITES = [
    (
        "post",
        "/api/metrics",
        {"display_name": "Cw Existing"},
        (
            409,
            {
                "code": "metric_code_taken",
                "message": "Metric with code 'cw_existing' already exists",
            },
        ),
    ),
    ("post", "/api/metrics", {"display_name": "-"}, (422, {"code": "metric_code_empty"})),
    (
        "post",
        "/api/metrics",
        {"display_name": "Cw Fresh", "default_unit_id": str(UNKNOWN)},
        (422, UNKNOWN_UNIT),
    ),
    (
        "post",
        "/api/metrics",
        {"display_name": "Cw Parent", "sub_metrics": [{"code": "cw_parent"}]},
        (
            422,
            {
                "code": "sub_metric_self_reference",
                "message": "A metric cannot be its own sub-metric.",
            },
        ),
    ),
    (
        "post",
        "/api/metrics",
        {"display_name": "Cw Parent", "sub_metrics": [{"code": "cw_none"}]},
        (
            422,
            {
                "code": "sub_metric_unknown",
                "message": "Unknown or inactive sub-metric codes: cw_none",
            },
        ),
    ),
    (
        "post",
        "/api/metrics",
        {"display_name": "Cw Parent", "sub_metrics": [{"code": "cw_off"}]},
        (
            422,
            {
                "code": "sub_metric_unknown",
                "message": "Unknown or inactive sub-metric codes: cw_off",
            },
        ),
    ),
    (
        "put",
        "/api/metrics/cw_existing",
        {"default_unit_id": str(UNKNOWN)},
        (422, UNKNOWN_UNIT),
    ),
    (
        "put",
        "/api/metrics/cw_existing",
        {"default_unit_id": str(UNKNOWN), "sub_metrics": [{"code": "cw_child"}]},
        (422, UNKNOWN_UNIT),
    ),
    ("put", "/api/metrics/cw_none", {"display_name": "X"}, (404, {"code": "metric_not_found"})),
    ("delete", "/api/metrics/cw_none", None, (404, {"code": "metric_not_found"})),
    ("post", "/api/metrics/cw_none/review", None, (404, {"code": "metric_not_found"})),
    (
        "put",
        f"/api/metric-types/{UNKNOWN}/quality-rules",
        {"quality_rules": RULES},
        (404, {"code": "metric_not_found"}),
    ),
]


def test_refused_metric_write_leaves_catalog_epoch_revisions_and_audit_unchanged(client):
    create_metric("cw_existing")
    create_metric("cw_child")
    create_metric("cw_off", is_active=False)
    before = catalog_state()

    for method, path, payload, expected in REFUSED_WRITES:
        response = client.request(method.upper(), path, json=payload)

        assert (response.status_code, response.json()["detail"]) == expected
        assert catalog_state() == before


def test_update_records_the_pre_change_revision_and_audit(client):
    create_metric(
        "cw_glucose",
        name="Glucose",
        description="Original",
        method="HPLC",
        basis="dry_weight",
        alternative_names=["Dextrose"],
        valid_range_min=0.0,
        valid_range_max=10.0,
    )
    unit = create_unit("cw-g")
    before = catalog_state()

    response = client.put(
        "/api/metrics/cw_glucose",
        json={
            "display_name": "Glucose Feed",
            "method": None,
            "basis": None,
            "default_unit_id": str(unit),
            "validation_max": 20.0,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert {
        key: body[key]
        for key in (
            "display_name",
            "version",
            "description",
            "method",
            "basis",
            "default_unit_id",
            "is_timeseries",
            "alternative_names",
            "validation_min",
            "validation_max",
        )
    } == {
        "display_name": "Glucose Feed",
        "version": 2,
        "description": "Original",
        "method": None,
        "basis": None,
        "default_unit_id": str(unit),
        "is_timeseries": True,
        "alternative_names": ["Dextrose"],
        "validation_min": 0.0,
        "validation_max": 20.0,
    }
    after = catalog_state()
    (revision,) = after.revisions
    assert (revision.version, revision.changed_by, revision.change_note) == (1, ADMIN, None)
    assert (revision.snapshot["name"], revision.snapshot["method"]) == ("Glucose", "HPLC")
    (row,) = _audit(after, "update")
    assert (row.before_json["name"], row.after_json["name"]) == ("Glucose", "Glucose Feed")
    assert (row.before_json["basis"], row.after_json["basis"]) == ("dry_weight", None)
    assert after.epoch > before.epoch


def test_update_without_changes_and_identical_quality_rules_write_nothing(client):
    metric = create_metric("cw_same", name="Same", quality_rules=RULES)
    before = catalog_state()

    update = client.put("/api/metrics/cw_same", json={"display_name": "Same"})
    rules = client.put(f"/api/metric-types/{metric}/quality-rules", json={"quality_rules": RULES})

    assert (update.status_code, update.json()["version"]) == (200, 1)
    assert (rules.status_code, rules.json()) == (200, {"quality_rules": RULES})
    assert catalog_state() == before


def test_update_replaces_sub_metrics(client):
    parent = create_metric("cw_parent")
    link_sub_metric(parent, create_metric("cw_child"), 1)
    create_metric("cw_other")

    response = client.put(
        "/api/metrics/cw_parent",
        json={
            "sub_metrics": [
                {"code": "cw_other", "priority": 2},
                {"code": "cw_child", "priority": 1},
            ]
        },
    )

    assert response.status_code == 200, response.text
    assert [(item["code"], item["priority"]) for item in response.json()["sub_metrics"]] == [
        ("cw_child", 1),
        ("cw_other", 2),
    ]
    after = catalog_state()
    assert [revision.version for revision in after.revisions] == [1]
    _audit(after, "update")


def test_a_sub_metric_only_edit_records_the_hierarchy_before_and_after(client):
    parent = create_metric("cw_parent")
    link_sub_metric(parent, create_metric("cw_child"), 1)
    create_metric("cw_other")

    response = client.put(
        "/api/metrics/cw_parent",
        json={
            "sub_metrics": [
                {"code": "cw_other", "priority": 1},
                {"code": "cw_child", "priority": 2},
            ]
        },
    )

    assert response.status_code == 200, response.text
    (revision,) = client.get("/api/metrics/cw_parent/history").json()
    (row,) = _audit(catalog_state(), "update")
    assert revision["snapshot"]["sub_metrics"] == [{"code": "cw_child", "priority": 1}]
    assert row.before_json == revision["snapshot"]
    assert row.after_json["sub_metrics"] == [
        {"code": "cw_other", "priority": 1},
        {"code": "cw_child", "priority": 2},
    ]
    assert {k: v for k, v in row.after_json.items() if k != "sub_metrics"} == {
        k: v for k, v in row.before_json.items() if k != "sub_metrics"
    }


def test_update_resending_the_stored_sub_metrics_writes_nothing(client):
    parent = create_metric("cw_parent")
    link_sub_metric(parent, create_metric("cw_child"), 1)
    before = catalog_state()

    response = client.put(
        "/api/metrics/cw_parent", json={"sub_metrics": [{"code": "cw_child", "priority": 1}]}
    )

    assert response.status_code == 200, response.text
    assert response.json()["sub_metrics"] == [
        {"code": "cw_child", "display_name": "Cw Child", "priority": 1}
    ]
    assert response.json()["version"] == 1
    assert catalog_state() == before


def test_update_with_the_stored_sub_metrics_still_records_field_changes(client):
    parent = create_metric("cw_parent")
    link_sub_metric(parent, create_metric("cw_child"), 1)

    response = client.put(
        "/api/metrics/cw_parent",
        json={"description": "New", "sub_metrics": [{"code": "cw_child", "priority": 1}]},
    )

    assert (response.status_code, response.json()["version"]) == (200, 2)
    (row,) = _audit(catalog_state(), "update")
    assert row.after_json["description"] == "New"


def test_delete_soft_deletes_and_a_repeat_writes_nothing(client):
    create_metric("cw_gone")

    first = client.delete("/api/metrics/cw_gone")
    once = catalog_state()
    repeat = client.delete("/api/metrics/cw_gone")
    twice = catalog_state()

    assert (first.status_code, repeat.status_code) == (204, 204)
    assert once.metrics["cw_gone"].is_active is False
    (revision,) = once.revisions
    assert (revision.version, revision.change_note) == (1, "Soft-deleted (is_active=False)")
    _audit(once, "delete")
    assert twice == once


def test_review_marks_reviewed_and_a_repeat_writes_nothing(client):
    create_metric("cw_auto", is_reviewed=False)

    first = client.post("/api/metrics/cw_auto/review")
    once = catalog_state()
    repeat = client.post("/api/metrics/cw_auto/review")
    twice = catalog_state()

    assert (first.status_code, first.json()["is_reviewed"], first.json()["version"]) == (
        200,
        True,
        2,
    )
    (revision,) = once.revisions
    assert (revision.version, revision.change_note) == (1, "Marked as reviewed")
    _audit(once, "review")
    assert repeat.json() == first.json()
    assert twice == once


def test_quality_rules_round_trip_with_a_revision_and_audit(client):
    metric = create_metric("cw_rules")

    response = client.put(
        f"/api/metric-types/{metric}/quality-rules", json={"quality_rules": RULES}
    )

    assert (response.status_code, response.json()) == (200, {"quality_rules": RULES})
    assert client.get(f"/api/metric-types/{metric}/quality-rules").json() == {
        "quality_rules": RULES
    }
    after = catalog_state()
    assert [revision.version for revision in after.revisions] == [1]
    (row,) = _audit(after, "update")
    assert (row.target_type, row.target_id, row.after_json) == (
        "metric_quality_rules",
        str(metric),
        {"quality_rules": RULES},
    )


def test_history_lists_revisions_newest_first(client):
    create_metric("cw_history", name="V1")
    for name in ("V2", "V3"):
        assert client.put("/api/metrics/cw_history", json={"display_name": name}).status_code == 200

    history = client.get("/api/metrics/cw_history/history").json()

    assert [(item["version"], item["snapshot"]["name"]) for item in history] == [
        (2, "V2"),
        (1, "V1"),
    ]


def test_unused_metric_role_can_be_assigned_and_cleared_with_revision_history(client):
    create_metric("cw_unused")
    path = "/api/metrics/cw_unused"

    assigned = client.put(path, json={"analysis_role": "product"})
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["analysis_role"] == "product"

    cleared = client.put(path, json={"analysis_role": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["analysis_role"] is None
    assert cleared.json()["version"] == 3

    history = client.get(f"{path}/history").json()
    assert [(item["version"], item["snapshot"]["analysis_role"]) for item in history] == [
        (2, "product"),
        (1, None),
    ]


def test_detail_omits_inactive_sub_metrics(client):
    parent = create_metric("cw_parent")
    link_sub_metric(parent, create_metric("cw_kept"), 1)
    link_sub_metric(parent, create_metric("cw_retired", is_active=False), 2)

    detail = client.get("/api/metrics/cw_parent").json()

    assert [item["code"] for item in detail["sub_metrics"]] == ["cw_kept"]


@pytest.mark.parametrize("memberships", [0, 2], ids=["no_membership", "two_memberships"])
def test_platform_admin_without_workspace_context_can_edit_the_catalog(
    admin, api_client, memberships
):
    principal = commit_admin_memberships(admin, memberships)
    client = api_client(principal=principal)

    created = client.post("/api/metrics", json={"display_name": "Cw Free"})
    updated = client.put("/api/metrics/cw_free", json={"description": "Edited"})

    assert (created.status_code, updated.status_code) == (201, 200)
    _audit(catalog_state(), "create", "update")
