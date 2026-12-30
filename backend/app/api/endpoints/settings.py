"""Endpoints for system settings management."""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.api.refusals import coded_refusal, refusal_responses
from app.auth import require_auth, require_platform_admin
from app.core.digests import ASCII_COMPACT_FINITE, UTF8_COMPACT, canonical_bytes
from app.core.rate_limit import DATA_LIMIT, WRITE_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import AuditAction, TargetType
from app.models.settings import SystemSetting
from app.schemas.auth import Principal
from app.schemas.common import JsonInteger, ResponseModel
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.global_commands import run_global_command

router = APIRouter()
_SETTING_MISSING = refusal_responses(404, "No such setting", coded_refusal("setting_not_found"))


class SettingResponse(ResponseModel):
    """Response model for a single setting."""

    key: str
    value: str | int | float | bool | dict[str, object] | list[object]
    description: str | None = None


class SettingUpdate(BaseModel):
    """Request model for updating a setting."""

    value: str | JsonInteger | float | bool | dict[str, object] | list[object]

    @field_validator("value")
    @classmethod
    def _require_finite_numbers(cls, value: object) -> object:
        # `FiniteFloat` cannot reach numbers nested in an object or array, and JSONB
        # refuses a non-finite number at any depth.
        canonical_bytes(value, ASCII_COMPACT_FINITE)
        return value


@router.get("/settings/{key}", response_model=SettingResponse, responses=_SETTING_MISSING)
@limiter.limit(DATA_LIMIT)
def get_setting(
    request: Request,
    key: str,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> SettingResponse:
    """Get a single setting by key."""
    setting = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    if setting is None:
        raise HTTPException(404, detail={"code": "setting_not_found"})
    return SettingResponse(key=setting.key, value=setting.value, description=setting.description)


@router.get("/settings", response_model=list[SettingResponse])
@limiter.limit(DATA_LIMIT)
def list_settings(
    request: Request,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> list[SettingResponse]:
    """List all system settings."""
    settings = db.query(SystemSetting).order_by(SystemSetting.key).all()
    return [SettingResponse(key=s.key, value=s.value, description=s.description) for s in settings]


@router.put(
    "/settings/{key}",
    response_model=SettingResponse,
    responses=_SETTING_MISSING,
    dependencies=[Depends(require_platform_admin)],
)
@limiter.limit(WRITE_LIMIT)
def update_setting(
    request: Request,
    key: str,
    update: SettingUpdate,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> SettingResponse:
    """Update a setting value."""
    audit = AuditContext.from_request(request, actor)

    def handler(deadline: float) -> SettingResponse:
        setting = db.scalars(
            select(SystemSetting)
            .where(SystemSetting.key == key)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).first()
        if setting is None:
            raise HTTPException(404, detail={"code": "setting_not_found"})
        if canonical_bytes(setting.value, UTF8_COMPACT) != canonical_bytes(
            update.value, UTF8_COMPACT
        ):
            before = {"value": setting.value}
            setting.value = update.value
            # SQLAlchemy compares with `==`, so it skips the UPDATE for 1 -> true or 1 -> 1.0.
            flag_modified(setting, "value")
            db.flush()
            log_event(
                db,
                ctx=audit,
                action=AuditAction.UPDATE,
                target_type=TargetType.SYSTEM_SETTING,
                target_id=key,
                before=before,
                after={"value": update.value},
                strict=True,
            )
        return SettingResponse(
            key=setting.key, value=setting.value, description=setting.description
        )

    return run_global_command(db, actor, audit_operation="setting.update", handler=handler)


@router.get("/settings/timezone/default")
@limiter.limit(DATA_LIMIT)
def get_default_timezone(
    request: Request,
    actor: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Get the default timezone for data imports."""
    setting = db.query(SystemSetting).filter(SystemSetting.key == "default_timezone").first()
    if setting is None:
        return {"timezone": "UTC"}
    return {"timezone": setting.value}
