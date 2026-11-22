"""The worker's session purge thread deletes dead refresh-token families."""

import threading
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import utc_now
from app.models.domain import User, UserSession
from app.workers.session_purge import run_until_stopped

pytestmark = pytest.mark.integration


def test_the_purge_thread_deletes_dead_sessions_and_keeps_live_ones(guarded_database):
    engine = create_engine(guarded_database.database_url)
    now = utc_now()
    user = User(id=uuid4(), email="purge-thread@fermplot.test", display_name="Purge Thread")
    live, dead = (
        UserSession(
            id=uuid4(),
            user_id=user.id,
            current_token_id=uuid4().hex,
            created_at=now - timedelta(days=created),
            last_rotated_at=now - timedelta(days=rotated),
        )
        for created, rotated in ((20, 13), (30, 15))
    )
    live_id, user_id = live.id, user.id
    with Session(engine) as db:
        db.add(user)
        db.flush()
        db.add_all([live, dead])
        db.commit()
    stopping = threading.Event()
    sessions = sessionmaker(bind=engine)

    def one_pass_then_stop() -> Session:
        stopping.set()
        return sessions()

    try:
        run_until_stopped(one_pass_then_stop, stopping, interval_seconds=3600)
        with Session(engine) as db:
            remaining = set(
                db.scalars(select(UserSession.id).where(UserSession.user_id == user_id))
            )
    finally:
        engine.dispose()

    assert remaining == {live_id}
