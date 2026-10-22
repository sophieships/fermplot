"""PostgreSQL client targets that keep credentials out of child process argv."""

from __future__ import annotations

from sqlalchemy.engine import URL

SECRET_QUERY_PARAMETERS = frozenset(
    {"oauth_client_secret", "password", "sslpassword"}
)


class OperatorDatabaseError(RuntimeError):
    """Raised when a read-only operator command is not configured safely."""


def client_dbname(parsed: URL) -> str:
    """Render a PostgreSQL client ``--dbname`` that carries no password or secret query.

    Raises:
        OperatorDatabaseError: The query names a parameter in ``SECRET_QUERY_PARAMETERS``.
    """
    secret_parameters = SECRET_QUERY_PARAMETERS.intersection(
        key.lower() for key in parsed.query
    )
    if secret_parameters:
        names = ", ".join(sorted(secret_parameters))
        raise OperatorDatabaseError(
            f"database URL query contains secret parameter(s): {names}"
        )
    return URL.create(
        drivername="postgresql",
        username=parsed.username,
        host=parsed.host,
        port=parsed.port,
        database=parsed.database,
        query=parsed.query,
    ).render_as_string(hide_password=False)
