"""Study lifecycle vocabulary, the lifecycle actions and the status moves each one makes."""

from collections.abc import Mapping
from enum import StrEnum
from itertools import chain
from types import MappingProxyType

from sqlalchemy import func

from app.core.clock import transaction_time
from app.core.state_machine import Move, StateMachine


class ExperimentStatus(StrEnum):
    """Lifecycle state of a study; ``legacy`` preserves a pre-planning value verbatim."""

    PLANNED = "planned"
    ACTIVE = "active"
    COMPLETED = "completed"
    ARCHIVED = "archived"
    LEGACY = "legacy"


class ExperimentStatusActor(StrEnum):
    """The lowest workspace role that may make a study lifecycle move."""

    SCIENTIST = "scientist"
    ADMIN = "admin"


_SCIENTIST = frozenset({ExperimentStatusActor.SCIENTIST})
_ADMIN = frozenset({ExperimentStatusActor.ADMIN})
_ARCHIVABLE = (ExperimentStatus.PLANNED, ExperimentStatus.ACTIVE, ExperimentStatus.COMPLETED)

_START = MappingProxyType(
    {
        "started_at": lambda entity: func.coalesce(entity.started_at, transaction_time()),
    }
)
_COMPLETE = MappingProxyType({"completed_at": lambda _entity: transaction_time()})
_ARCHIVE = MappingProxyType(
    {
        "archived_at": lambda _entity: transaction_time(),
        "archived_from_status": lambda entity: entity.status,
    }
)
_RESTORE = MappingProxyType({"archived_from_status": lambda _entity: None})
_CLASSIFY = MappingProxyType({"legacy_status": lambda _entity: None})

EXPERIMENT_ACTIONS: Mapping[str, tuple[Move, ...]] = MappingProxyType(
    {
        "start": (Move(ExperimentStatus.PLANNED, ExperimentStatus.ACTIVE, _SCIENTIST, _START),),
        "complete": (
            Move(ExperimentStatus.ACTIVE, ExperimentStatus.COMPLETED, _SCIENTIST, _COMPLETE),
        ),
        "reopen": (Move(ExperimentStatus.COMPLETED, ExperimentStatus.ACTIVE, _SCIENTIST),),
        "archive": tuple(
            Move(source, ExperimentStatus.ARCHIVED, _ADMIN, _ARCHIVE) for source in _ARCHIVABLE
        ),
        "restore": tuple(
            Move(ExperimentStatus.ARCHIVED, target, _ADMIN, _RESTORE) for target in _ARCHIVABLE
        ),
        "classify_legacy": (
            *(Move(ExperimentStatus.LEGACY, target, _ADMIN, _CLASSIFY) for target in _ARCHIVABLE),
            Move(
                ExperimentStatus.LEGACY,
                ExperimentStatus.ARCHIVED,
                _ADMIN,
                _CLASSIFY,
                chosen=frozenset({"archived_from_status"}),
            ),
        ),
    }
)

EXPERIMENT_STATUS = StateMachine(
    name="experiment_status",
    states=frozenset(ExperimentStatus),
    moves=tuple(chain.from_iterable(EXPERIMENT_ACTIONS.values())),
)
