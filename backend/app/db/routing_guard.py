"""libpq connection-routing names shared by the development and test database guards."""

from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import contextmanager

ROUTING_QUERY_KEYS = frozenset({"database", "dbname", "host", "hostaddr", "port", "service"})
LIBPQ_ROUTING_ENVIRONMENT = frozenset(
    {
        "PGDATABASE",
        "PGHOST",
        "PGHOSTADDR",
        "PGPASSFILE",
        "PGPASSWORD",
        "PGPORT",
        "PGSERVICE",
        "PGSERVICEFILE",
        "PGUSER",
    }
)


@contextmanager
def without_libpq_routing_environment() -> Generator[None]:
    """Temporarily remove ambient libpq connection-routing variables."""
    saved = {name: os.environ[name] for name in LIBPQ_ROUTING_ENVIRONMENT if name in os.environ}
    for name in LIBPQ_ROUTING_ENVIRONMENT:
        os.environ.pop(name, None)
    try:
        yield
    finally:
        for name in LIBPQ_ROUTING_ENVIRONMENT:
            os.environ.pop(name, None)
        os.environ.update(saved)
