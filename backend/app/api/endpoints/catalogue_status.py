"""Metric-catalogue state of the active workspace, read after the workspace shell renders."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace, require_workspace_viewer
from app.core.rate_limit import DATA_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.catalogue_status import CatalogueStatus
from app.services.pilot_catalogue_plans import active_plan_state
from app.services.scientific_catalog import workspace_has_stale_catalogue

router = APIRouter()


@router.get("/catalogue-status", response_model=CatalogueStatus)
@limiter.limit(DATA_LIMIT)
def get_catalogue_status(
    request: Request,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> CatalogueStatus:
    """Report withheld observations in the workspace and whether the pilot plan is current."""
    return CatalogueStatus(
        stale=workspace_has_stale_catalogue(db, active_workspace(actor).id),
        pilot_plan=active_plan_state(db),
    )
