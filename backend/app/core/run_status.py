"""Shared run lifecycle vocabulary and writable statuses."""

from enum import StrEnum
from typing import Literal


class RunStatus(StrEnum):
    """Lifecycle statuses used by run writers and explicit filters."""

    DRAFT = "draft"
    RUNNING = "running"
    COMPLETED = "completed"
    ARCHIVED = "archived"


RunPatchStatus = Literal[RunStatus.DRAFT, RunStatus.RUNNING, RunStatus.COMPLETED]
ARCHIVED_RUN_STATUS = RunStatus.ARCHIVED
