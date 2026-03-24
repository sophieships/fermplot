"""Endpoints for system settings management."""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.auth import require_auth
from app.core.rate_limit import WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.settings import SystemSetting
from app.schemas.auth import Principal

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
async def get_setting(
    key: str,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Get a single setting by key."""
    setting = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if not setting:
        raise HTTPException(404, f"Setting '{key}' not found")
    return SettingResponse(
        key=setting.key,
        value=setting.value,
        description=setting.description
    )


@router.get("/settings", response_model=list[SettingResponse])
async def list_settings(
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """List all system settings."""
    settings = db.query(SystemSetting).order_by(SystemSetting.key).all()
    return [
        SettingResponse(
            key=s.key,
            value=s.value,
            description=s.description
        )
        for s in settings
    ]


@router.put("/settings/{key}", response_model=SettingResponse)
@limiter.limit(WRITE_LIMIT)
async def update_setting(
    request: Request,
    key: str,
    update: SettingUpdate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
):
    """Update a setting value."""
    setting = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if not setting:
        raise HTTPException(404, f"Setting '{key}' not found")

    setting.value = update.value
    db.commit()
    db.refresh(setting)

    return SettingResponse(
        key=setting.key,
        value=setting.value,
        description=setting.description
    )


@router.get("/settings/timezone/default")
async def get_default_timezone(
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict:
    """Get the default timezone for data imports.

    Convenience endpoint for the upload flow to get just the timezone value.
    """
    setting = db.query(SystemSetting).filter(
        SystemSetting.key == 'default_timezone'
    ).first()
    if not setting:
        return {"timezone": "UTC"}
    return {"timezone": setting.value}
