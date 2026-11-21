"""Tests for timezone validation helpers."""

import pytest

from app.schemas.runs import RunEventCreate


def test_run_event_timezone_validation():
    with pytest.raises(ValueError, match="Invalid timezone"):
        RunEventCreate(event_type="note", timezone="Not/AZone")
