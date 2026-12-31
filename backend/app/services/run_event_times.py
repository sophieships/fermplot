"""Place events recorded in elapsed hours on the run's origin."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Run, RunEvent
from app.services.run_frame_hours import sample_instant


def project_events(session: Session, run: Run, origin: datetime | None) -> None:
    """Give each event imported with elapsed hours its instant on the origin."""
    hours = RunEvent.import_source["hours"].as_float()
    for event, value in session.execute(
        select(RunEvent, hours).where(RunEvent.run_id == run.id, hours.is_not(None))
    ):
        event.event_ts_utc = sample_instant(value, None, origin)
