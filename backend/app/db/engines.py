"""Engine construction for PostgreSQL sessions in UTC."""

import os
from collections.abc import Mapping

import sqlalchemy
from sqlalchemy.engine import URL, Engine, make_url


def create_utc_engine(
    database_url: str | URL,
    *,
    options: str = "",
    connect_args: Mapping[str, object] | None = None,
    **engine_kwargs: object,
) -> Engine:
    """Create a PostgreSQL engine with UTC applied after other libpq options."""
    configured_options = make_url(database_url).normalized_query.get("options")
    url_options = (
        configured_options[-1]
        if configured_options is not None and len(configured_options) > 0
        else os.getenv("PGOPTIONS", "")
    )
    parameters = dict(connect_args or {})
    connection_options = str(parameters.get("options") or "")
    parameters["options"] = " ".join(
        filter(None, (url_options, connection_options, options, "-c TimeZone=UTC"))
    )
    return sqlalchemy.create_engine(database_url, connect_args=parameters, **engine_kwargs)
