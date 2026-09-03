"""System settings model for application configuration."""

from sqlalchemy import Column, String, Text
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP
from sqlalchemy.sql import text

from app.models.base import Base


class SystemSetting(Base):
    """Key-value store for administrator-editable system-wide configuration settings.

    Attributes:
        key: Unique setting identifier (e.g., 'default_timezone').
        value: Setting value as JSONB.
        description: Human-readable description of the setting.
        updated_at: Timestamp of last modification.
    """

    __tablename__ = "system_settings"

    key = Column(String(100), primary_key=True)
    value = Column(JSONB, nullable=False)
    description = Column(Text, nullable=True)
    updated_at = Column(
        "updated_at",
        TIMESTAMP(timezone=True),
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
    )
