"""Read the run list and facet query parameters into validated discovery filters."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import Query

from app.core.run_status import RunStatus
from app.schemas.runs import MAX_SEED, MIN_SEED, DiscoveryText
from app.services.run_discovery import RunDiscoveryFilters, validate_run_discovery_filters


def run_discovery_filters(
    status: list[RunStatus] | None = Query(None),
    # `str`, not `datetime`: FastAPI's datetime coercion reads a date-only value as midnight
    # and erases the whole-day meaning `parse_day_bound` gives it.
    started_after: str | None = Query(None),
    started_before: str | None = Query(None),
    experiment_id: UUID | None = Query(None),
    unassigned: bool = False,
    flagged: bool = False,
    ids: Annotated[list[UUID] | None, Query(max_length=200)] = None,
    search: str | None = Query(None, min_length=1),
    program: str | None = Query(None, min_length=1),
    site: str | None = Query(None, min_length=1),
    organism: str | None = Query(None, min_length=1),
    strain: Annotated[list[DiscoveryText] | None, Query()] = None,
    medium: Annotated[list[DiscoveryText] | None, Query()] = None,
    strain_medium_match: Literal["and", "or"] = "and",
    product: str | None = Query(None, min_length=1),
    model_key: str | None = Query(None, min_length=1),
    operation_mode: str | None = Query(None, min_length=1),
    campaign: str | None = Query(None, min_length=1),
    seed_source: str | None = None,
    seed: int | None = Query(None, ge=MIN_SEED, le=MAX_SEED),
    scale_l_min: float | None = Query(None),
    scale_l_max: float | None = Query(None),
    tag: list[str] | None = Query(None),
) -> RunDiscoveryFilters:
    """Validate the run list and facet query parameters into one filter set."""
    return validate_run_discovery_filters(
        status=status,
        started_after=started_after,
        started_before=started_before,
        experiment_id=experiment_id,
        unassigned=unassigned,
        flagged=flagged,
        ids=ids,
        search=search,
        program=program,
        site=site,
        organism=organism,
        strain=strain,
        medium=medium,
        strain_medium_match=strain_medium_match,
        product=product,
        model_key=model_key,
        operation_mode=operation_mode,
        campaign=campaign,
        seed=seed,
        seed_source=seed_source,
        scale_l_min=scale_l_min,
        scale_l_max=scale_l_max,
        tag=tag,
    )
