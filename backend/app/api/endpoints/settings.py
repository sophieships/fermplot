"""Endpoints for system settings management."""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.authorization import require_platform_admin
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import AuditAction, TargetType
from app.models.settings import SystemSetting
from app.schemas.auth import Principal
from app.services.audit import log_event
from app.services.audit_context import AuditContext

router = APIRouter()


class SettingResponse(BaseModel):
    """Response model for a single setting."""

    key: str
    value: str | int | float | bool | dict | list
    description: str | None = None


class SettingUpdate(BaseModel):
    """Request model for updating a setting."""

    value: str | int | float | bool | dict | list


@router.get("/settings/{key}", response_model=SettingResponse)
@limiter.limit(DATA_LIMIT)
def get_setting(
    request: Request,
    key: str,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Get a single setting by key."""
    setting = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if not setting:
        raise HTTPException(404, detail={"code": "setting_not_found"})
    return SettingResponse(key=setting.key, value=setting.value, description=setting.description)


@router.get("/settings", response_model=list[SettingResponse])
@limiter.limit(DATA_LIMIT)
def list_settings(
    request: Request,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """List all system settings."""
    settings = db.query(SystemSetting).order_by(SystemSetting.key).all()
    return [SettingResponse(key=s.key, value=s.value, description=s.description) for s in settings]


@router.put(
    "/settings/{key}",
    response_model=SettingResponse,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def update_setting(
    request: Request,
    key: str,
    update: SettingUpdate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Update a setting value."""
    setting = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if not setting:
        raise HTTPException(404, detail={"code": "setting_not_found"})

    before = {"value": setting.value}
    setting.value = update.value
    log_event(
        db,
        ctx=AuditContext.from_request(request, actor),
        action=AuditAction.UPDATE,
        target_type=TargetType.SYSTEM_SETTING,
        target_id=key,
        before=before,
        after={"value": update.value},
    )
    db.commit()
    db.refresh(setting)

    return SettingResponse(key=setting.key, value=setting.value, description=setting.description)


@router.get("/settings/timezone/default")
@limiter.limit(DATA_LIMIT)
def get_default_timezone(
    request: Request,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict:
    """Get the default timezone for data imports."""
    setting = db.query(SystemSetting).filter(SystemSetting.key == "default_timezone").first()
    if not setting:
        return {"timezone": "UTC"}
    return {"timezone": setting.value}
