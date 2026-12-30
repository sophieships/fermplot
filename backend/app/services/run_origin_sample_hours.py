"""Hold a run's first derived origin to the hours already supplied for its samples."""

from collections.abc import Callable, Mapping
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kernel.refusals import CodedError
from app.models.domain import Sample
from app.services.run_frame_hours import ElapsedHoursDisagree, hours_on_origin

NAMED_SAMPLE_LIMIT = 10


class RunOriginHoursDisagree(CodedError, ValueError):
    """Stored samples' supplied hours are not the hours a first derived origin gives them.

    ``context`` carries the origin and, under ``conflicts``, each row's kind, id, sample
    code, supplied hours and derived hours.
    """

    code = "run_origin_hours_disagree"


def refuse_disagreeing_sample_hours(session: Session, run_id: UUID, origin: datetime) -> None:
    """Refuse an origin that any stored sample's supplied hours disagree with.

    Raises:
        RunOriginHoursDisagree: Naming every disagreeing sample, in timestamp order.
    """
    samples = session.execute(
        select(Sample.id, Sample.sample_code, Sample.sample_ts_utc, Sample.sample_time_hours)
        .where(
            Sample.run_id == run_id,
            Sample.sample_ts_utc.is_not(None),
            Sample.sample_time_hours.is_not(None),
        )
        .order_by(Sample.sample_ts_utc, Sample.id)
    )
    conflicts = []
    for sample in samples:
        try:
            hours_on_origin(
                "sample_time_hours", sample.sample_ts_utc, origin, sample.sample_time_hours
            )
        except ElapsedHoursDisagree as exc:
            conflicts.append(
                {
                    "kind": "sample",
                    "id": str(sample.id),
                    "sample_code": sample.sample_code,
                    "supplied_hours": exc.supplied_hours,
                    "derived_hours": exc.derived_hours,
                }
            )
    if conflicts:
        raise RunOriginHoursDisagree(
            f"Stored sample hours disagree with the derived run origin {origin.isoformat()} "
            f"(samples: {len(conflicts)})",
            context={"origin_ts_utc": origin.isoformat(), "conflicts": conflicts},
        )


def origin_hours_message(
    detail: Mapping[str, object], quoted: Callable[[object], str]
) -> str | None:
    """Name the samples an origin refusal recorded, up to ``NAMED_SAMPLE_LIMIT`` of them."""
    conflicts = detail.get("conflicts")
    if not isinstance(conflicts, list) or not conflicts:
        return None
    named = " ".join(
        f"Sample {quoted(row['sample_code'])} ({row['id']}): {row['supplied_hours']} h supplied, "
        f"{round(row['derived_hours'], 6)} h from its timestamp."
        for row in conflicts[:NAMED_SAMPLE_LIMIT]
    )
    unnamed = len(conflicts) - NAMED_SAMPLE_LIMIT
    more = f" {unnamed} more samples disagree." if unnamed > 0 else ""
    return (
        "Stored sample hours disagree with the origin this file gives the run, "
        f"{detail.get('origin_ts_utc')}. {named}{more} "
        "Correct the samples or declare the run's origin, then try again."
    )
