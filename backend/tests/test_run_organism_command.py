"""A run's organism and strain set through the run PATCH command, on the real database."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import update

from app.db.database import SessionLocal
from app.models.domain import AuditLog, Organism, Run, Workspace
from tests.unit_resolution_support import create_run, ingest_session

pytestmark = pytest.mark.integration


def _patch(auth, client, run_id, body):
    return client.patch(
        f"/api/runs/{run_id}",
        json={"change_reason": "correction", **body},
        headers={"Authorization": auth, "Idempotency-Key": f"organism-{uuid4()}"},
    )


def _stored(run_id) -> tuple[str | None, str | None, int]:
    with SessionLocal() as db:
        run = db.get_one(Run, run_id)
        return run.organism_code, run.strain, run.data_revision


def _audits(run_id) -> list[AuditLog]:
    with SessionLocal() as db:
        return (
            db.query(AuditLog)
            .filter(AuditLog.target_id == str(run_id), AuditLog.action == "update")
            .order_by(AuditLog.id)
            .all()
        )


def _deactivate(code: str) -> None:
    with SessionLocal() as db:
        db.execute(update(Organism).where(Organism.code == code).values(is_active=False))
        db.commit()


def _declare(run_id, organism_code: str | None, strain: str | None) -> None:
    with SessionLocal() as db:
        db.execute(
            update(Run).where(Run.id == run_id).values(organism_code=organism_code, strain=strain)
        )
        db.commit()


@pytest.fixture
def auth(requires_postgres):
    return ingest_session("scientist")


@pytest.fixture
def run_id(auth) -> UUID:
    return UUID(create_run("Organism command"))


def test_setting_the_organism_moves_the_revision_once_and_audits_both_fields(auth, client, run_id):
    body = {"organism_code": "escherichia_coli", "strain": "K-12"}

    first = _patch(auth, client, run_id, body)
    again = _patch(auth, client, run_id, body)

    assert first.status_code == 200, first.text
    assert first.json()["result"]["data_revision"] == "1"
    assert again.status_code == 200, again.text
    assert again.json()["result"]["data_revision"] == "1"
    assert _stored(run_id) == ("escherichia_coli", "K-12", 1)
    (audit,) = _audits(run_id)
    assert (audit.before_json["organism_code"], audit.before_json["strain"]) == (None, None)
    assert (audit.after_json["organism_code"], audit.after_json["strain"]) == (
        "escherichia_coli",
        "K-12",
    )
    detail = client.get(f"/api/runs/{run_id}", headers={"Authorization": auth}).json()
    assert detail["organism"]["scientific_name"] == "Escherichia coli"
    assert (detail["strain"], detail["data_revision"]) == ("K-12", "1")


def test_one_command_that_renames_and_moves_the_organism_and_origin_bumps_once(
    auth, client, run_id
):
    changed = _patch(
        auth,
        client,
        run_id,
        {
            "name": "Renamed organism run",
            "organism_code": "saccharomyces_cerevisiae",
            "origin_ts_utc": "2025-01-01T08:00:00Z",
        },
    )

    assert changed.status_code == 200, changed.text
    assert changed.json()["result"]["data_revision"] == "1"
    assert _stored(run_id) == ("saccharomyces_cerevisiae", None, 1)
    assert len(_audits(run_id)) == 1


def test_a_rename_alone_moves_no_revision(auth, client, run_id):
    _declare(run_id, "escherichia_coli", "K-12")

    renamed = _patch(auth, client, run_id, {"name": "Only the name"})

    assert renamed.status_code == 200, renamed.text
    assert _stored(run_id) == ("escherichia_coli", "K-12", 0)


@pytest.mark.parametrize(
    ("sent", "stored"),
    [
        ({"strain": " K-12 "}, ("escherichia_coli", "K-12", 0)),
        ({"strain": " MG1655 "}, ("escherichia_coli", "MG1655", 1)),
        ({"strain": ""}, ("escherichia_coli", None, 1)),
        ({"strain": "   "}, ("escherichia_coli", None, 1)),
        ({"strain": None}, ("escherichia_coli", None, 1)),
        ({"organism_code": None, "strain": None}, (None, None, 1)),
        ({"organism_code": "bacillus_subtilis"}, ("bacillus_subtilis", "K-12", 1)),
        ({"description": "no organism field"}, ("escherichia_coli", "K-12", 0)),
    ],
)
def test_an_absent_field_stays_and_a_null_or_blank_one_clears(auth, client, run_id, sent, stored):
    _declare(run_id, "escherichia_coli", "K-12")

    response = _patch(auth, client, run_id, sent)

    assert response.status_code == 200, response.text
    assert _stored(run_id) == stored


@pytest.mark.parametrize(
    ("before", "sent", "detail"),
    [
        (
            (None, None),
            {"organism_code": "contract_nonexistent_organism"},
            {
                "code": "organism_unknown",
                "message": "No organism has the code contract_nonexistent_organism.",
                "organism_code": "contract_nonexistent_organism",
            },
        ),
        (
            (None, None),
            {"organism_code": "homo_sapiens"},
            {
                "code": "organism_inactive",
                "message": "The organism homo_sapiens is inactive and cannot be newly chosen.",
                "organism_code": "homo_sapiens",
            },
        ),
        (
            (None, None),
            {"strain": "K-12"},
            {"code": "run_strain_without_organism", "message": "A strain needs an organism."},
        ),
        (
            ("escherichia_coli", "K-12"),
            {"organism_code": None},
            {"code": "run_strain_without_organism", "message": "A strain needs an organism."},
        ),
    ],
)
def test_a_refused_organism_answers_its_code_and_changes_nothing(
    auth, client, run_id, before, sent, detail
):
    _deactivate("homo_sapiens")
    _declare(run_id, *before)

    refused = _patch(auth, client, run_id, {"name": "Not applied", **sent})

    assert (refused.status_code, refused.json()) == (422, {"detail": detail})
    assert _stored(run_id) == (*before, 0)
    assert _audits(run_id) == []
    with SessionLocal() as db:
        assert db.get_one(Run, run_id).name == "Organism command"


def test_a_strain_edit_keeps_a_current_organism_that_is_now_inactive(auth, client, run_id):
    _declare(run_id, "homo_sapiens", "HEK293")
    _deactivate("homo_sapiens")

    edited = _patch(auth, client, run_id, {"organism_code": "homo_sapiens", "strain": "HEK293T"})

    assert edited.status_code == 200, edited.text
    assert _stored(run_id) == ("homo_sapiens", "HEK293T", 1)


@pytest.mark.parametrize(
    "sent",
    [
        {"organism_code": 562},
        {"organism_code": "Escherichia coli"},
        {"organism_code": "x" * 51},
        {"strain": 12},
        {"strain": "x" * 201},
    ],
)
def test_a_malformed_organism_field_is_a_422(auth, client, run_id, sent):
    _declare(run_id, "escherichia_coli", None)

    refused = _patch(auth, client, run_id, sent)

    assert refused.status_code == 422, refused.text
    assert isinstance(refused.json()["detail"], list)
    assert _stored(run_id) == ("escherichia_coli", None, 0)


def test_an_archived_run_takes_the_command(auth, client, run_id):
    with SessionLocal() as db:
        db.execute(update(Run).where(Run.id == run_id).values(status="archived"))
        db.commit()

    set_ = _patch(auth, client, run_id, {"organism_code": "cricetulus_griseus", "strain": "CHO-K1"})

    assert set_.status_code == 200, set_.text
    assert _stored(run_id) == ("cricetulus_griseus", "CHO-K1", 1)
    with SessionLocal() as db:
        assert db.get_one(Run, run_id).status == "archived"


@pytest.mark.parametrize("role", ["viewer", "technician"])
def test_a_viewer_or_technician_is_refused_on_a_visible_run(
    requires_postgres, client, monkeypatch, role
):
    auth = ingest_session(role)
    run_id = UUID(create_run("Read only"))

    refused = _patch(auth, client, run_id, {"organism_code": "escherichia_coli"})

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "workspace_permission_denied"
    assert _stored(run_id) == (None, None, 0)


def test_a_run_in_another_workspace_is_not_found(auth, client, run_id):
    with SessionLocal() as db:
        other = Workspace(id=uuid4(), slug=f"other-{uuid4().hex[:8]}", name="Other")
        db.add(other)
        db.flush()
        hidden = Run(workspace_id=other.id, name="hidden", status="completed", timezone="UTC")
        db.add(hidden)
        db.commit()
        hidden_id = hidden.id

    refused = _patch(auth, client, hidden_id, {"organism_code": "escherichia_coli"})

    assert (refused.status_code, refused.json()) == (404, {"detail": {"code": "not_found"}})
    assert _stored(hidden_id) == (None, None, 0)
