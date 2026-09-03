"""Tests for timezone validation helpers."""

import pytest

from app.core.timezone import validate_iana_timezone
from app.schemas.runs import RunEventCreate


def test_validate_iana_timezone_accepts_utc():
    validate_iana_timezone("UTC")


def test_validate_iana_timezone_rejects_invalid():
    with pytest.raises(ValueError, match="Invalid timezone"):
        validate_iana_timezone("Mars/Phobos")


def test_run_event_timezone_validation():
    with pytest.raises(ValueError, match="Invalid timezone"):
        RunEventCreate(event_type="note", timezone="Not/AZone")
