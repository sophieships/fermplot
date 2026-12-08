"""Declared state machines: the allowed moves, the ORM hook and the compare-and-set move."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from sqlalchemy import ColumnElement, event, update
from sqlalchemy.orm import InstrumentedAttribute, Session
from sqlalchemy.orm.attributes import PASSIVE_NO_INITIALIZE, get_history

from app.kernel.refusals import Refusal, RefusalKind


@dataclass(frozen=True)
class Move:
    """One allowed move, the actors that may make it and the columns it also sets.

    Each ``sets`` value receives the mapped class and returns the value or SQL expression
    the move writes to that column. ``chosen`` names the columns the move also writes with
    a value its caller chooses.
    """

    source: str
    target: str
    actors: frozenset[str]
    sets: Mapping[str, Callable[[type[object]], Any]] = field(
        default_factory=lambda: MappingProxyType({})
    )
    chosen: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Predicate:
    """A named set of states, readable in Python and in SQL."""

    states: frozenset[str]

    def holds(self, state: str) -> bool:
        """Return whether ``state`` is in the set."""
        return state in self.states

    def sql(self, column: InstrumentedAttribute[str]) -> ColumnElement[bool]:
        """Return the SQL condition that ``column`` is in the set."""
        return column.in_(sorted(self.states))


@dataclass(frozen=True)
class StateMachine:
    """The states of one column and the moves allowed between them."""

    name: str
    states: frozenset[str]
    moves: tuple[Move, ...]

    def __post_init__(self) -> None:
        """Refuse a move that names an undeclared state or appears twice."""
        pairs = [(move.source, move.target) for move in self.moves]
        if len(set(pairs)) != len(pairs):
            raise ValueError(f"{self.name} declares a move twice")
        for source, target in pairs:
            if source not in self.states or target not in self.states or source == target:
                raise ValueError(f"{self.name} declares an invalid move {source} -> {target}")

    def move(self, source: object, target: object) -> Move | None:
        """Return the declared move from ``source`` to ``target``, or None."""
        return next(
            (move for move in self.moves if (move.source, move.target) == (source, target)),
            None,
        )


class MoveRefused(Refusal):
    """A move the declaration does not list, or one its actor may not make."""

    def __init__(self, machine: StateMachine, source: object, target: object) -> None:
        super().__init__(
            RefusalKind.CONFLICT,
            f"{machine.name}_move_refused",
            **{"from": source, "to": target},
        )


@dataclass(frozen=True)
class Transition:
    """The moved fields before and after, for the caller's audit row."""

    before: dict[str, Any]
    after: dict[str, Any]


def _declared_move(
    machine: StateMachine, source: str, target: str, actor: str, values: Mapping[str, Any]
) -> Move:
    move = machine.move(source, target)
    if move is None or actor not in move.actors:
        raise MoveRefused(machine, source, target)
    if missing := move.chosen - values.keys():
        raise ValueError(f"{machine.name} {source} -> {target} needs {sorted(missing)}")
    return move


def transition(
    db: Session,
    machine: StateMachine,
    column: InstrumentedAttribute[str],
    *,
    where: ColumnElement[bool],
    source: str,
    target: str,
    actor: str,
    fences: Iterable[ColumnElement[bool]] = (),
    values: Mapping[str, Any] = MappingProxyType({}),
) -> Transition | None:
    """Make one declared move as a compare-and-set, or return None when no row matched.

    The ``UPDATE`` matches only a row still in ``source`` that passes every fence, and
    also writes ``values``; the move's own columns win over them. It takes no lock of
    its own, so the caller's lock order stands.

    Raises:
        MoveRefused: The move is not declared, or ``actor`` may not make it.
        ValueError: ``values`` lacks a column the move's caller chooses.
    """
    move = _declared_move(machine, source, target, actor, values)
    entity = column.parent.mapper.class_
    companions = {name: compute(entity) for name, compute in move.sets.items()}
    written = (*companions, *sorted(move.chosen))
    statement = (
        update(entity)
        .where(where, column == source, *fences)
        .values({**values, column.key: target, **companions})
        .returning(column, *(getattr(entity, name) for name in written))
        .execution_options(synchronize_session="fetch")
    )
    row = db.execute(statement).one_or_none()
    if row is None:
        return None
    return Transition(before={column.key: source}, after=dict(row._mapping))


def move_locked(
    row: object,
    machine: StateMachine,
    column: InstrumentedAttribute[str],
    *,
    target: str,
    actor: str,
    values: Mapping[str, Any] = MappingProxyType({}),
) -> None:
    """Make one declared move on a row its caller already holds locked.

    Sets ``column`` to ``target`` and writes ``values``, then the move's own columns, so
    the next flush writes exactly what the declaration lists.

    Raises:
        MoveRefused: The move is not declared, or ``actor`` may not make it.
        ValueError: ``values`` lacks a column the move's caller chooses.
    """
    source = getattr(row, column.key)
    move = _declared_move(machine, source, target, actor, values)
    entity = column.parent.mapper.class_
    for name, value in {
        **values,
        column.key: target,
        **{name: compute(entity) for name, compute in move.sets.items()},
    }.items():
        setattr(row, name, value)


@dataclass(frozen=True)
class GuardedColumn:
    """A column whose ORM writes one machine judges."""

    machine: StateMachine
    column: InstrumentedAttribute[str]


_GUARDED: dict[str, GuardedColumn] = {}


def guarded_columns() -> tuple[GuardedColumn, ...]:
    """Return every column ``guard_state_column`` has guarded, in registration order."""
    return tuple(_GUARDED.values())


def guard_state_column(column: InstrumentedAttribute[str], machine: StateMachine) -> None:
    """Refuse, before flush, an ORM write of ``column`` that makes an undeclared move.

    The move is judged from the value the row was loaded with, so several writes before
    one flush are judged as the one move the database will see. An expired column is
    loaded first. An insert is not a move and is not judged.

    Raises:
        ValueError: A machine of the same name already guards a column.
    """
    if machine.name in _GUARDED:
        raise ValueError(f"{machine.name} already guards a column")
    _GUARDED[machine.name] = GuardedColumn(machine, column)

    def check(target: object, value: object, _old: object, _initiator: object) -> None:
        history = get_history(target, column.key, PASSIVE_NO_INITIALIZE)
        loaded = history.deleted or history.unchanged
        if not loaded or loaded[0] == value:
            return
        if machine.move(loaded[0], value) is None:
            raise MoveRefused(machine, loaded[0], value)

    event.listen(column, "set", check, active_history=True)
