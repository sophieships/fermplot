"""Wake an idle job loop when an enqueue commits, through PostgreSQL ``NOTIFY``.

The enqueuing transaction sends the wake, so PostgreSQL delivers it on commit and drops
it on rollback. Each worker process holds one listening connection; a loop that misses a
wake still claims the job at its next poll.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterable

import psycopg
from psycopg import sql
from sqlalchemy import func, make_url, select
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)
CHANNEL = "fermplot_job_wake"
APPLICATION_NAME = "fermplot-job-wake"
_CONNECT_TIMEOUT_SECONDS = 5


def wake_on_commit(db: Session, kind: str) -> None:
    """Wake the loops of ``kind`` once the transaction of ``db`` commits."""
    db.execute(select(func.pg_notify(CHANNEL, kind)))


class JobWake:
    """The worker's one listener, which sets the wake event of each kind it is told of."""

    def __init__(
        self,
        database_url: str,
        kinds: Iterable[str],
        *,
        retry_seconds: float = 5.0,
        idle_seconds: float = 1.0,
    ) -> None:
        self._conninfo = (
            make_url(database_url)
            .set(drivername="postgresql")
            .render_as_string(hide_password=False)
        )
        self._events = {kind: threading.Event() for kind in kinds}
        self._retry = retry_seconds
        self._idle = idle_seconds

    def event(self, kind: str) -> threading.Event:
        """Return the event a loop of ``kind`` waits on while idle."""
        return self._events[kind]

    def _ring_all(self) -> None:
        for event in self._events.values():
            event.set()

    def run_until_stopped(self, stopping: threading.Event) -> None:
        """Listen until ``stopping`` is set, reconnecting after ``retry_seconds`` on a loss.

        Every event is set on each connect, since wakes sent while disconnected were
        lost, and once more on stop, so an idle loop sees ``stopping`` without its poll.
        """
        try:
            while not stopping.is_set():
                try:
                    self._listen(stopping)
                except Exception:  # noqa: BLE001 - a lost listener leaves the loops polling
                    logger.warning(
                        "Job wake listener lost; loops poll until it reconnects", exc_info=True
                    )
                stopping.wait(self._retry)
        finally:
            self._ring_all()

    def _listen(self, stopping: threading.Event) -> None:
        with psycopg.connect(
            self._conninfo,
            autocommit=True,
            connect_timeout=_CONNECT_TIMEOUT_SECONDS,
            application_name=APPLICATION_NAME,
        ) as connection:
            connection.execute(sql.SQL("LISTEN {}").format(sql.Identifier(CHANNEL)))
            self._ring_all()
            while not stopping.is_set():
                for notice in connection.notifies(timeout=self._idle):
                    event = self._events.get(notice.payload)
                    if event is not None:
                        event.set()
