"""The organism catalogue answers, records and refuses through the API on the real database."""

from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db.database import SessionLocal
from app.db.seeds.od_dry_weight_factors import DRY_WEIGHT_FACTORS
from app.models.domain import AuditLog, Run, Workspace
from tests.delegated_fixtures import HUMAN, _bearer, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.factories.platform_admins import commit_admin_memberships, commit_platform_admin

pytestmark = pytest.mark.integration

SEEDED = 21
FAKE_TAXON = 2_000_000_001


@pytest.fixture
def admin(requires_postgres):
    return commit_admin_memberships(commit_platform_admin("Organism Admin"), 1)


@pytest.fixture
def client(admin, api_client):
    return api_client(principal=admin)


def _audit() -> list[AuditLog]:
    with SessionLocal() as db:
        return db.scalars(
            select(AuditLog).where(AuditLog.target_type == "organism").order_by(AuditLog.id)
        ).all()


def _run(workspace_id, **columns) -> Run:
    with SessionLocal() as db:
        run = Run(workspace_id=workspace_id, name=f"Organism run {uuid4().hex[:6]}", **columns)
        db.add(run)
        db.commit()
        db.refresh(run)
        return run


def _names(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [row["scientific_name"] for row in response.json()["organisms"]]


def test_the_list_pages_active_rows_by_name_and_adds_inactive_ones_on_request(client):
    everything = client.get("/api/organisms", params={"limit": 200})
    page = client.get("/api/organisms", params={"limit": 5, "offset": 5})

    assert everything.json()["total"] == SEEDED
    assert _names(everything) == sorted(_names(everything))
    assert "Escherichia coli" in _names(everything)
    assert (page.json()["total"], page.json()["limit"], page.json()["offset"]) == (SEEDED, 5, 5)
    assert _names(page) == _names(everything)[5:10]
    assert client.patch("/api/organisms/homo_sapiens", json={"is_active": False}).status_code == 200
    active = client.get("/api/organisms", params={"limit": 200})
    every = client.get("/api/organisms", params={"limit": 200, "include_inactive": True})
    assert (active.json()["total"], every.json()["total"]) == (SEEDED - 1, SEEDED)
    assert "Homo sapiens" not in _names(active)
    assert "Homo sapiens" in _names(every)


def test_search_matches_code_or_name_and_reads_an_underscore_literally(client):
    created = client.post(
        "/api/organisms",
        json={"code": "lambda", "scientific_name": "Probe lambda", "ncbi_taxonomy_id": FAKE_TAXON},
    )
    assert created.status_code == 201, created.text

    underscore = client.get("/api/organisms", params={"search": "_", "limit": 200})
    by_code = client.get("/api/organisms", params={"search": "COLI"})
    by_name = client.get("/api/organisms", params={"search": "probe LAM"})

    assert underscore.json()["total"] == SEEDED
    assert "Probe lambda" not in _names(underscore)
    assert _names(by_code) == ["Escherichia coli"]
    assert _names(by_name) == ["Probe lambda"]
    assert client.get("/api/organisms", params={"search": ""}).status_code == 422


def test_one_organism_reads_by_code_also_when_inactive_and_an_unknown_code_is_404(client):
    client.patch("/api/organisms/vibrio_natriegens", json={"is_active": False})

    inactive = client.get("/api/organisms/vibrio_natriegens")
    unknown = client.get("/api/organisms/no_such_organism")

    assert inactive.status_code == 200, inactive.text
    assert {key: inactive.json()[key] for key in ("code", "ncbi_taxonomy_id", "is_active")} == {
        "code": "vibrio_natriegens",
        "ncbi_taxonomy_id": 691,
        "is_active": False,
    }
    assert (unknown.status_code, unknown.json()) == (
        404,
        {"detail": {"code": "organism_not_found"}},
    )


@pytest.mark.core
def test_published_factors_only_count_600_nm_in_the_range(client):
    response = client.get("/api/organisms/escherichia_coli/dry-weight-factors")
    expected = [row for row in DRY_WEIGHT_FACTORS if row.organism_code == "escherichia_coli"]
    at_600_nm = [row for row in expected if row.wavelength_nm == 600]

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["organism_code"] == "escherichia_coli"
    assert body["range_600_nm"] == {
        "factor_min_g_per_l_per_od": min(row.factor_min_g_per_l_per_od for row in at_600_nm),
        "factor_max_g_per_l_per_od": max(row.factor_max_g_per_l_per_od for row in at_600_nm),
        "count": len(at_600_nm),
    }
    assert len(body["rows"]) == len(expected)
    other_wavelengths = [row for row in body["rows"] if row["wavelength_nm"] != 600]
    assert [row["wavelength_nm"] for row in other_wavelengths] == [660]
    assert (other_wavelengths[0]["authors"], other_wavelengths[0]["doi"]) == (
        "Link H, Anselment B, Weuster-Botz D",
        "10.1007/s11306-008-0114-6",
    )


def test_catalog_organism_without_published_factors_has_no_range(client):
    response = client.get("/api/organisms/homo_sapiens/dry-weight-factors")

    assert response.status_code == 200, response.text
    assert response.json() == {"organism_code": "homo_sapiens", "range_600_nm": None, "rows": []}


def test_published_factors_use_the_catalog_not_found_refusal(client):
    response = client.get("/api/organisms/contract_nonexistent_organism/dry-weight-factors")

    assert (response.status_code, response.json()) == (
        404,
        {"detail": {"code": "organism_not_found"}},
    )


def test_published_factors_require_catalog_authentication(
    requires_postgres, api_client, monkeypatch
):
    monkeypatch.setenv("AUTH_MODE", "jwt")
    client = api_client()

    catalogue = client.get("/api/organisms")
    factors = client.get("/api/organisms/escherichia_coli/dry-weight-factors")

    assert factors.status_code == catalogue.status_code == 401
    assert factors.json() == catalogue.json()
    assert factors.headers["WWW-Authenticate"] == catalogue.headers["WWW-Authenticate"]


def test_every_published_factor_names_an_active_catalog_organism(client):
    response = client.get("/api/organisms", params={"limit": 200})

    assert response.status_code == 200, response.text
    active_codes = {organism["code"] for organism in response.json()["organisms"]}
    assert {row.organism_code for row in DRY_WEIGHT_FACTORS} <= active_codes


def test_each_catalogue_change_writes_one_audit_row(client):
    snapshot = {
        "code": "probe_organism",
        "scientific_name": "Probe organism",
        "ncbi_taxonomy_id": FAKE_TAXON,
    }
    steps = [
        (
            "post",
            "/api/organisms",
            {**snapshot, "scientific_name": "  Probe organism  "},
            201,
            None,
            {**snapshot, "is_active": True},
        ),
        (
            "patch",
            "/api/organisms/probe_organism",
            {"scientific_name": "Probe renamed"},
            200,
            {**snapshot, "is_active": True},
            {**snapshot, "scientific_name": "Probe renamed", "is_active": True},
        ),
        (
            "patch",
            "/api/organisms/probe_organism",
            {"ncbi_taxonomy_id": FAKE_TAXON + 1},
            200,
            None,
            {"ncbi_taxonomy_id": FAKE_TAXON + 1},
        ),
        (
            "patch",
            "/api/organisms/probe_organism",
            {"is_active": False},
            200,
            None,
            {"is_active": False},
        ),
        (
            "patch",
            "/api/organisms/probe_organism",
            {"is_active": True},
            200,
            None,
            {"is_active": True},
        ),
    ]
    for count, (method, path, body, status, before, after) in enumerate(steps, start=1):
        response = client.request(method.upper(), path, json=body)

        assert response.status_code == status, response.text
        rows = _audit()
        assert len(rows) == count, path
        row = rows[-1]
        assert (row.action, row.target_id, row.workspace_id) == (
            "create" if method == "post" else "update",
            "probe_organism",
            None,
        )
        if before is not None:
            assert row.before_json == before
        assert after.items() <= row.after_json.items()
        assert {key: response.json()[key] for key in after} == after


def test_a_patch_that_changes_nothing_answers_the_row_and_writes_no_audit_row(client):
    response = client.patch(
        "/api/organisms/escherichia_coli",
        json={"scientific_name": "Escherichia coli", "ncbi_taxonomy_id": 562, "is_active": True},
    )

    assert response.status_code == 200, response.text
    assert response.json()["scientific_name"] == "Escherichia coli"
    assert _audit() == []


def test_a_workspace_admin_who_is_not_a_platform_admin_is_refused(
    requires_postgres, api_client, principal_factory
):
    workspace_admin = principal_factory("admin", principal_type="user", roles=[])
    client = api_client(principal=workspace_admin)

    created = client.post(
        "/api/organisms",
        json={"code": "probe_organism", "scientific_name": "Probe", "ncbi_taxonomy_id": FAKE_TAXON},
    )
    renamed = client.patch("/api/organisms/escherichia_coli", json={"scientific_name": "E. coli"})

    for response in (created, renamed):
        assert (response.status_code, response.json()) == (
            403,
            {"detail": {"code": "platform_admin_required"}},
        )
    assert _audit() == []


@pytest.mark.parametrize(
    ("method", "path", "body", "detail"),
    [
        (
            "post",
            "/api/organisms",
            {
                "code": "escherichia_coli",
                "scientific_name": "Probe",
                "ncbi_taxonomy_id": FAKE_TAXON,
            },
            {"code": "organism_code_taken", "organism_code": "escherichia_coli"},
        ),
        (
            "post",
            "/api/organisms",
            {
                "code": "probe_organism",
                "scientific_name": "ESCHERICHIA coli",
                "ncbi_taxonomy_id": FAKE_TAXON,
            },
            {"code": "organism_name_taken", "scientific_name": "ESCHERICHIA coli"},
        ),
        (
            "post",
            "/api/organisms",
            {"code": "probe_organism", "scientific_name": "Probe", "ncbi_taxonomy_id": 562},
            {"code": "organism_taxonomy_id_taken", "ncbi_taxonomy_id": 562},
        ),
        (
            "patch",
            "/api/organisms/bacillus_subtilis",
            {"scientific_name": "Escherichia coli"},
            {"code": "organism_name_taken", "scientific_name": "Escherichia coli"},
        ),
        (
            "patch",
            "/api/organisms/bacillus_subtilis",
            {"ncbi_taxonomy_id": 562},
            {"code": "organism_taxonomy_id_taken", "ncbi_taxonomy_id": 562},
        ),
    ],
    ids=["code", "name", "taxonomy_id", "rename", "re_identify"],
)
def test_a_clash_is_a_409_with_the_clashing_value(client, method, path, body, detail):
    response = client.request(method.upper(), path, json=body)

    assert (response.status_code, response.json()) == (409, {"detail": detail})
    assert _audit() == []


def test_a_malformed_body_is_a_422(client):
    valid = {"code": "probe_organism", "scientific_name": "Probe", "ncbi_taxonomy_id": FAKE_TAXON}
    for method, path, body in (
        ("post", "/api/organisms", {"ncbi_taxonomy_id": "562"}),
        ("post", "/api/organisms", {"ncbi_taxonomy_id": 562.0}),
        ("post", "/api/organisms", {"ncbi_taxonomy_id": True}),
        ("post", "/api/organisms", {"ncbi_taxonomy_id": 0}),
        ("post", "/api/organisms", {"code": "Probe-Organism"}),
        ("post", "/api/organisms", {"scientific_name": "   "}),
        ("post", "/api/organisms", {"scientific_name": "x" * 201}),
        ("patch", "/api/organisms/escherichia_coli", {}),
        ("patch", "/api/organisms/escherichia_coli", {"code": "e_coli"}),
        ("patch", "/api/organisms/escherichia_coli", {"is_active": "false"}),
        ("patch", "/api/organisms/escherichia_coli", {"ncbi_taxonomy_id": "562"}),
    ):
        response = client.request(
            method.upper(), path, json={**valid, **body} if method == "post" else body
        )

        assert response.status_code == 422, ((method, path, body), response.text)
        assert _audit() == [], (method, path, body)


def test_a_catalogue_change_changes_no_run_and_the_detail_shows_the_new_name(client, admin):
    workspace = {"X-Workspace-ID": str(admin.workspaces[0].id)}
    run = _run(admin.workspaces[0].id, organism_code="escherichia_coli", strain="K-12")
    first = client.get(f"/api/runs/{run.id}", headers=workspace)
    assert first.status_code == 200, first.text
    assert (first.json()["organism"], first.json()["strain"]) == (
        {
            "code": "escherichia_coli",
            "scientific_name": "Escherichia coli",
            "ncbi_taxonomy_id": 562,
        },
        "K-12",
    )

    client.patch("/api/organisms/escherichia_coli", json={"scientific_name": "Escherichia probe"})
    renamed = client.get(f"/api/runs/{run.id}", headers=workspace)
    client.patch("/api/organisms/escherichia_coli", json={"is_active": False})
    deactivated = client.get(f"/api/runs/{run.id}", headers=workspace)

    assert renamed.json()["organism"]["scientific_name"] == "Escherichia probe"
    assert renamed.headers["ETag"] != first.headers["ETag"]
    assert deactivated.json()["organism"]["code"] == "escherichia_coli"
    with SessionLocal() as db:
        stored = db.get_one(Run, run.id)
        assert (stored.organism_code, stored.strain) == ("escherichia_coli", "K-12")
        assert (stored.data_revision, stored.updated_at) == (run.data_revision, run.updated_at)


def test_a_data_read_credential_reads_the_catalogue_and_cannot_write_it(delegated):
    client, _ = delegated
    secret, _ = _mint(client)

    listed = client.get("/api/organisms", headers=_bearer(secret))
    read = client.get("/api/organisms/cricetulus_griseus", headers=_bearer(secret))
    created = client.post(
        "/api/organisms",
        headers=_bearer(secret),
        json={"code": "probe_organism", "scientific_name": "Probe", "ncbi_taxonomy_id": FAKE_TAXON},
    )

    assert (listed.status_code, listed.json()["total"]) == (200, SEEDED)
    assert (read.status_code, read.json()["ncbi_taxonomy_id"]) == (200, 10029)
    assert created.status_code == 403
    assert created.json()["detail"]["code"] == "delegated_route_denied"
    assert client.get("/api/organisms", headers=HUMAN).status_code == 200


@pytest.mark.parametrize(
    ("statement", "refusal"),
    [
        (
            "UPDATE runs SET organism_code = 'escherichia_coli', strain = ' K-12'",
            "chk_runs_strain_trimmed",
        ),
        (
            "UPDATE runs SET organism_code = 'escherichia_coli', strain = ''",
            "chk_runs_strain_trimmed",
        ),
        (
            "UPDATE runs SET organism_code = 'escherichia_coli', strain = repeat('k', 201)",
            "value too long",
        ),
        ("UPDATE runs SET organism_code = NULL, strain = 'K-12'", "chk_runs_strain_needs_organism"),
        ("UPDATE runs SET organism_code = 'no_such_organism'", "runs_organism_code_fkey"),
        ("DELETE FROM organisms WHERE code = 'cricetulus_griseus'", "runs_organism_code_fkey"),
    ],
    ids=["leading_space", "empty", "too_long", "without_organism", "unknown_code", "delete_named"],
)
def test_the_database_refuses_a_run_organism_that_names_nothing(
    requires_postgres, statement, refusal
):
    with SessionLocal() as db:
        workspace = Workspace(id=uuid4(), slug=f"organism-{uuid4().hex[:8]}", name="Organisms")
        db.add(workspace)
        db.flush()
        db.add(Run(workspace_id=workspace.id, name="Named", organism_code="cricetulus_griseus"))
        db.commit()

        with pytest.raises(DBAPIError, match=refusal):
            db.execute(text(statement))
