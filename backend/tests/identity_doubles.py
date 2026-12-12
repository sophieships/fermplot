"""Identity rows and query doubles, shared by the auth and user suites.

`matches_criterion` evaluates the real operator against the real column and raises on
anything it cannot evaluate: a double that skips a criterion cannot fail when the code
stops filtering (a `User.email != email` sign-in lookup once left the suite green).
"""

from __future__ import annotations

import operator
from contextlib import nullcontext
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm.exc import MultipleResultsFound, NoResultFound
from sqlalchemy.sql import operators as sql_operators
from sqlalchemy.sql.dml import Insert
from sqlalchemy.sql.elements import BindParameter, False_, Null, True_

from app.models.domain import (
    AccessRequest,
    AuditLog,
    Role,
    User,
    UserRole,
    UserSession,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.auth import Principal

ROLE_IDS = {
    "admin": UUID("00000000-0000-0000-0000-0000000000a1"),
    "scientist": UUID("00000000-0000-0000-0000-0000000000a2"),
    "technician": UUID("00000000-0000-0000-0000-0000000000a3"),
    "viewer": UUID("00000000-0000-0000-0000-0000000000a4"),
}
ADMIN_ROLE_ID = ROLE_IDS["admin"]

# `col.is_(True)` and `col == True` mean the same thing to a row in memory; what
# matters is that the double notices when the production code stops asking.
_SUPPORTED_OPERATORS = {
    operator.eq: operator.eq,
    operator.ge: lambda actual, expected: (
        actual is not None and expected is not None and actual >= expected
    ),
    operator.ne: operator.ne,
    sql_operators.is_: operator.eq,
    sql_operators.is_not: operator.ne,
    sql_operators.in_op: lambda actual, expected: actual in expected,
}


def make_user(
    email: str = "ada@example.com",
    *,
    password_hash: str | None = None,
    is_active: bool = True,
) -> User:
    """Build an unsaved user row with a fresh id."""
    return User(
        id=uuid4(),
        email=email,
        display_name="Ada Lovelace",
        password_hash=password_hash,
        is_active=is_active,
        link_generation=0,
        reset_generation=0,
    )


def synthetic_principal(platform_roles: list[str]) -> Principal:
    """Build a caller with no stored identity, for routes refused before any write."""
    return Principal(
        id=uuid4(),
        display_name="caller",
        principal_type="user",
        roles=platform_roles,
        platform_roles=platform_roles,
    )


class JoinedRow:
    """One row of a join, addressed by the table each column belongs to."""

    def __init__(self, **entities_by_table: Any):
        self._by_table = entities_by_table

    def value_for(self, table_name: str, key: str) -> Any:
        """Return one column's value from the side of the join that owns it."""
        if table_name not in self._by_table:
            raise AssertionError(
                f"Join double has no {table_name!r} side; it holds "
                f"{sorted(self._by_table)}. Extend the double rather than "
                "loosening the code under test."
            )
        return getattr(self._by_table[table_name], key, None)


def _expected_value(bind: Any) -> Any:
    """Return the literal a criterion compares against."""
    if isinstance(bind, BindParameter):
        return bind.value
    if isinstance(bind, True_):
        return True
    if isinstance(bind, False_):
        return False
    if isinstance(bind, Null):
        return None
    raise AssertionError(f"Query double cannot read the right-hand side {bind!r} of a criterion.")


def matches_criterion(row: Any, criterion: Any) -> bool:
    """Evaluate one SQLAlchemy binary criterion against an in-memory row.

    Raises:
        AssertionError: The criterion is not a supported column-to-value comparison.
            A double that skips what it cannot read lets the code under test pass.
    """
    column = getattr(criterion, "left", None)
    bind = getattr(criterion, "right", None)
    key = getattr(column, "key", None)
    comparison = getattr(criterion, "operator", None)

    if key is None or bind is None:
        raise AssertionError(
            f"Query double cannot evaluate {criterion!r}: it is not a "
            "column-to-value comparison. Extend the double rather than "
            "loosening the code under test."
        )
    if comparison not in _SUPPORTED_OPERATORS:
        raise AssertionError(
            f"Query double does not implement operator {comparison!r} on column "
            f"{key!r}. Add it here so the criterion is actually evaluated."
        )

    if isinstance(row, JoinedRow):
        table = getattr(column, "table", None)
        table_name = getattr(table, "name", None)
        if table_name is None:
            raise AssertionError(f"Cannot tell which table {key!r} belongs to")
        actual = row.value_for(table_name, key)
    else:
        actual = getattr(row, key, None)

    return _SUPPORTED_OPERATORS[comparison](actual, _expected_value(bind))


class FakeQuery:
    """Chainable query double over one in-memory table."""

    def __init__(self, rows):
        self._rows = list(rows)

    def filter(self, *criteria):
        rows = self._rows
        for criterion in criteria:
            rows = [row for row in rows if matches_criterion(row, criterion)]
        return FakeQuery(rows)

    def join(self, *_args, **_kwargs):
        return self

    def order_by(self, *_args):
        return self

    def populate_existing(self):
        # This double has no identity-map cache; concurrency is tested in PostgreSQL.
        return self

    def with_for_update(self, **_lock_options):
        # Sequential unit cases share one in-memory row; PostgreSQL tests prove locking.
        return self

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def one(self):
        if not self._rows:
            raise NoResultFound()
        if len(self._rows) != 1:
            raise MultipleResultsFound()
        return self._rows[0]

    def update(self, values, synchronize_session="auto"):
        for row in self._rows:
            for column, value in values.items():
                setattr(row, column.key, value)
        return len(self._rows)


class _Probe:
    """Row stand-in used to assert a criterion really is the equality it looks like."""

    def __init__(self, **fields):
        self.__dict__.update(fields)


class _RoleNameQuery:
    """Stands in for the ``Role.name`` join principal resolution runs."""

    def __init__(self, db):
        self.db = db
        self.user_id = None

    def join(self, *_args, **_kwargs):
        return self

    def filter(self, *criteria):
        for criterion in criteria:
            if getattr(getattr(criterion, "left", None), "key", None) == "user_id":
                assert matches_criterion(_Probe(user_id=criterion.right.value), criterion)
                self.user_id = criterion.right.value
        return self

    def order_by(self, *_args):
        return self

    def all(self):
        return [(name,) for name in sorted(self.db.role_names_for_user(self.user_id))]


class _WorkspaceAccessQuery:
    """Stands in for the membership join, evaluating the query's own criteria."""

    def __init__(self, db):
        self.db = db
        self.criteria = []

    def join(self, *_args, **_kwargs):
        return self

    def filter(self, *criteria):
        self.criteria.extend(criteria)
        return self

    def order_by(self, *_args):
        return self

    def all(self):
        rows = []
        for membership in self.db.tables[WorkspaceMembership]:
            workspace = self.db.get(Workspace, membership.workspace_id)
            if workspace is None:
                continue
            candidate = JoinedRow(
                workspace_memberships=membership,
                workspaces=workspace,
            )
            if not all(matches_criterion(candidate, c) for c in self.criteria):
                continue
            rows.append((workspace, self.db.role_name(membership.role_id)))
        return rows


class FakeIdentityDB:
    """In-memory stand-in for the identity tables the user surface reads and writes."""

    def __init__(
        self,
        users=None,
        user_roles=None,
        workspaces=None,
        memberships=None,
        roles=None,
        access_requests=None,
        flush_error=None,
    ):
        vocabulary = [Role(id=role_id, name=name) for name, role_id in ROLE_IDS.items()]
        self.tables = {
            User: list(users or []),
            Role: vocabulary if roles is None else list(roles),
            UserRole: list(user_roles or []),
            Workspace: list(workspaces or []),
            WorkspaceMembership: list(memberships or []),
            UserSession: [],
            AccessRequest: list(access_requests or []),
        }
        self._pending = []
        self.flush_error = flush_error
        self.committed = 0
        self.rolled_back = 0
        self.audit_rows = []

    def begin_nested(self):
        return nullcontext()

    def execute(self, statement):
        if not isinstance(statement, Insert) or statement.table.name != AuditLog.__tablename__:
            raise AssertionError(f"Unexpected statement against the identity double: {statement}")
        self.audit_rows.append(dict(statement.compile().params))

    def query(self, *entities):
        # Never compare mapped attributes with ``==`` here: that builds a SQL
        # expression instead of answering a question about the arguments.
        first = entities[0]
        if not isinstance(first, type):
            return _RoleNameQuery(self)
        if len(entities) > 1:
            return _WorkspaceAccessQuery(self)
        return FakeQuery(self.tables[first])

    def get(self, model, object_id):
        return next((row for row in self.tables[model] if row.id == object_id), None)

    def add(self, obj):
        self._pending.append(obj)

    def flush(self):
        if self.flush_error is not None:
            error, self.flush_error = self.flush_error, None
            raise error
        for obj in self._pending:
            if hasattr(type(obj), "id") and getattr(obj, "id", None) is None:
                obj.id = uuid4()
            self.tables[type(obj)].append(obj)
        self._pending = []

    def commit(self):
        self.flush()
        self.committed += 1

    def rollback(self):
        self._pending = []
        self.rolled_back += 1

    def role_name(self, role_id):
        return next((role.name for role in self.tables[Role] if role.id == role_id), "unknown")

    def role_names_for_user(self, user_id):
        return [
            self.role_name(assignment.role_id)
            for assignment in self.tables[UserRole]
            if assignment.user_id == user_id
        ]
