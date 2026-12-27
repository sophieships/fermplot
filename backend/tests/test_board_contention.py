"""A team of editors starts at the same ETag. Every edit is delivered twice."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import batched
from uuid import UUID, uuid4

import pytest
from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import require_auth
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import AuditLog, Board, CommandReceipt, TargetType
from app.services.command_receipts import advisory_lock_key
from tests.database_synchronization import (
    wait_for_advisory_lock_waiter,
    wait_for_blocked_session,
    wait_for_lock_waiters,
)
from tests.delegated_fixtures import SUITE_PASSWORD, _seed_member
from tests.password_fixtures import suite_password_hash
from tests.planning_fixtures import planning as planning

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class Edit:
    editor: int
    board: str
    etag: str

    @property
    def key(self) -> str:
        return f"edit-key-{self.editor}"

    def send(self, client):
        return client.put(
            f"/api/boards/{self.board}",
            headers={
                "X-Test-Editor": str(self.editor),
                "Idempotency-Key": self.key,
                "If-Match": self.etag,
            },
            json={"title": f"Edit by {self.editor}"},
        )


def _burst(client, engine, edits, actors):
    # The first two editors and their duplicates must all fit in the pool while
    # the board is locked. Use the blocking session itself to observe the waits.
    first = edits[0]
    key = advisory_lock_key(
        DEVELOPMENT_SANDBOX_ID, actors[first.editor].id, "boards.update", first.key
    )
    with ThreadPoolExecutor(max_workers=4) as pool:
        with Session(engine) as blocker:
            blocker.get_one(Board, UUID(first.board), with_for_update=True)
            pairs = [
                (edit, pool.submit(edit.send, client), pool.submit(edit.send, client))
                for edit in edits
            ]
            wait_for_blocked_session(blocker)
            wait_for_advisory_lock_waiter(blocker, key)
            wait_for_lock_waiters(blocker, minimum_waiters=4)
        return [(edit, a.result(), b.result()) for edit, a, b in pairs]


def _winner(client, board, attempts):
    winners = []
    detail = client.get(f"/api/boards/{board}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["board"]["record_revision"] == 2
    current = detail.headers["ETag"]
    for edit, first, second in attempts:
        assert first.status_code == second.status_code, (first.text, second.text)
        assert first.json() == second.json()
        if first.status_code == 412:
            assert first.json()["detail"] == {
                "code": "precondition_failed",
                "current_record_revision": "2",
                "etag": current,
            }
            continue
        assert first.status_code == 200, first.text
        assert {r.headers.get("Command-Replayed") for r in (first, second)} == {None, "true"}
        assert first.headers["ETag"] == second.headers["ETag"] == current
        assert first.json()["result"] == {"kind": "board", "id": board, "record_revision": "2"}
        winners.append((edit, first))
    assert len(winners) == 1
    edit, receipt = winners[0]
    assert detail.json()["board"]["title"] == f"Edit by {edit.editor}"
    return edit, receipt


def _assert_ledgers(engine, expected):
    with Session(engine) as db:
        receipts = db.scalars(select(CommandReceipt)).all()
        audits = db.scalars(select(AuditLog).where(AuditLog.target_type == TargetType.BOARD)).all()
        assert Counter(
            (str(row.id), str(row.result_id), row.principal_id, row.result_record_revision)
            for row in receipts
        ) == Counter(expected)
        assert Counter(
            (str(row.receipt_id), row.target_id, row.principal_id) for row in audits
        ) == Counter(row[:3] for row in expected)


@pytest.mark.parametrize(("teams", "size"), [(1, 2), pytest.param(10, 10, marks=pytest.mark.scale)])
def test_duplicate_edits_advance_each_board_once(planning, api_client, monkeypatch, teams, size):
    client, engine, captain = planning
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "true")
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "20000")
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "30000")
    actors = [
        captain.model_copy(update={"id": uuid4(), "display_name": f"Editor {i}"})
        for i in range(teams * size)
    ]
    with Session(engine) as db, db.begin():
        for i, actor in enumerate(actors):
            _seed_member(
                db,
                user_id=actor.id,
                email=f"editor-{i}@example.com",
                name=actor.display_name,
                role="scientist",
                password=suite_password_hash(SUITE_PASSWORD),
            )

    def editor(request: Request):
        index = request.headers.get("X-Test-Editor")
        return captain if index is None else actors[int(index)]

    api_client(client=client, overrides={require_auth: editor})
    edits = []
    expected = []
    for team in range(teams):
        created = client.post(
            "/api/boards",
            headers={"Idempotency-Key": f"create-team-{team}"},
            json={"title": f"Team {team}"},
        )
        assert created.status_code == 201, created.text
        board = created.json()["result"]["id"]
        expected.append((created.json()["receipt_id"], board, captain.id, 1))
        edits.extend(Edit(team * size + i, board, created.headers["ETag"]) for i in range(size))

    answers = _burst(client, engine, edits, actors)
    for team, attempts in enumerate(batched(answers, size, strict=True)):
        board = attempts[0][0].board
        winner, original = _winner(client, board, attempts)
        expected.append((original.json()["receipt_id"], board, actors[winner.editor].id, 2))
        later = client.put(
            f"/api/boards/{board}",
            headers={"Idempotency-Key": f"final-key-{team}", "If-Match": original.headers["ETag"]},
            json={"title": f"Final {team}"},
        )
        assert later.status_code == 200, later.text
        expected.append((later.json()["receipt_id"], board, captain.id, 3))

        retry = winner.send(client)
        assert retry.status_code == 200, retry.text
        assert retry.headers["Command-Replayed"] == "true"
        assert retry.json() == original.json()
        assert retry.headers["ETag"] == original.headers["ETag"]
        final = client.get(f"/api/boards/{board}")
        assert final.status_code == 200, final.text
        assert final.headers["ETag"] == later.headers["ETag"]
        assert final.json()["board"]["record_revision"] == 3
        assert final.json()["board"]["title"] == f"Final {team}"
    _assert_ledgers(engine, expected)
