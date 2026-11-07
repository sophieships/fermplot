"""Shared run lifecycle vocabulary, its allowed moves and writable statuses."""

from enum import StrEnum
from typing import Literal

from app.core.state_machine import Move, Predicate, StateMachine


class RunStatus(StrEnum):
    """Lifecycle statuses used by run writers and explicit filters."""

    DRAFT = "draft"
    RUNNING = "running"
    COMPLETED = "completed"
    ARCHIVED = "archived"


class RunStatusActor(StrEnum):
    """Who may move a run's status (ADR-0006, "Allowed moves")."""

    COMMAND = "command"
    PUBLICATION = "publication"


RunStatusValue = Literal[
    RunStatus.DRAFT, RunStatus.RUNNING, RunStatus.COMPLETED, RunStatus.ARCHIVED
]
RunPatchStatus = Literal[RunStatus.DRAFT, RunStatus.COMPLETED]
ARCHIVED_RUN_STATUS = RunStatus.ARCHIVED

_COMMAND = frozenset({RunStatusActor.COMMAND})
_PUBLICATION = frozenset({RunStatusActor.PUBLICATION})

RUN_ARCHIVED = Predicate(frozenset({RunStatus.ARCHIVED}))

RUN_STATUS = StateMachine(
    name="run_status",
    states=frozenset(RunStatus),
    moves=(
        Move(RunStatus.DRAFT, RunStatus.COMPLETED, _PUBLICATION),
        Move(RunStatus.COMPLETED, RunStatus.DRAFT, _PUBLICATION),
        Move(RunStatus.DRAFT, RunStatus.ARCHIVED, _COMMAND),
        Move(RunStatus.RUNNING, RunStatus.ARCHIVED, _COMMAND),
        Move(RunStatus.COMPLETED, RunStatus.ARCHIVED, _COMMAND),
        Move(RunStatus.ARCHIVED, RunStatus.DRAFT, _COMMAND),
        Move(RunStatus.ARCHIVED, RunStatus.COMPLETED, _COMMAND),
    ),
)
