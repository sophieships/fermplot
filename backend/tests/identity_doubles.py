"""Query doubles for the identity tables, shared by the auth and user suites.

The point of these is what they *refuse* to do. An earlier version compared a
column name and a bound value and then applied equality regardless of the
operator the production code had actually written, and silently skipped any
criterion it could not destructure. Mutation testing showed what that cost:
rewriting the sign-in lookup to ``User.email != email`` — which hands an
attacker a session for somebody else's account — left the whole suite green.

So `matches_criterion` evaluates the real operator against the real column, and
raises on anything it cannot evaluate rather than quietly dropping it. A double
that re-implements a filter on behalf of the code under test cannot fail when
the code stops filtering, which is why `JoinedRow` exists too: a join's criteria
are evaluated, not reproduced.
"""

from __future__ import annotations

import operator
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.sql import operators as sql_operators
from sqlalchemy.sql.elements import BindParameter, False_, Null, True_

from app.models.domain import Role, User, UserRole, Workspace, WorkspaceMembership

ADMIN_ROLE_NAME = "admin"
ADMIN_ROLE_ID = UUID("6da0341e-a3d1-4327-9f4d-2469943bfb29")

# `col.is_(True)` and `col == True` mean the same thing to a row in memory; what
# matters is that the double notices when the production code stops asking.
_SUPPORTED_OPERATORS = {
    operator.eq: operator.eq,
    operator.ne: operator.ne,
    sql_operators.is_: operator.eq,
    sql_operators.is_not: operator.ne,
}


class JoinedRow:
    """One row of a join, addressed by the table each column belongs to.

    Lets a criterion naming ``workspace_memberships.is_active`` and one naming
    ``workspaces.status`` be evaluated against the same candidate row without
    the double having to know which filters the query will apply.
    """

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
    raise AssertionError(
        f"Query double cannot read the right-hand side {bind!r} of a criterion."
    )


def matches_criterion(row: Any, criterion: Any) -> bool:
    """Evaluate one SQLAlchemy binary criterion against an in-memory row.

    Args:
        row: The candidate object, or a ``JoinedRow`` for a multi-table query.
        criterion: A ``Column <op> value`` expression.

    Returns:
        Whether the row satisfies the criterion.

    Raises:
        AssertionError: If the criterion is not a simple column-to-value
            comparison in a supported operator. Failing here is the whole
            point: a double that skips what it cannot read lets the code
            under test filter on the wrong thing and still pass.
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

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


class FakeIdentityDB:
    """In-memory stand-in for the identity tables the operator commands write.

    The role vocabulary is read-only here — no command creates a role — which is
    what the unmigrated-database tests rely on.
    """

    def __init__(self, users=None, workspaces=None, roles=None, user_roles=None, memberships=None):
        default_roles = [Role(id=ADMIN_ROLE_ID, name=ADMIN_ROLE_NAME)]
        self.tables = {
            User: list(users or []),
            Workspace: list(workspaces or []),
            Role: default_roles if roles is None else list(roles),
            UserRole: list(user_roles or []),
            WorkspaceMembership: list(memberships or []),
        }
        self._pending = []
        self.committed = 0
        self.rolled_back = 0

    def query(self, entity):
        return FakeQuery(self.tables[entity])

    def add(self, obj):
        self._pending.append(obj)

    def flush(self):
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
