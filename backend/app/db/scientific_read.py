"""The session of one scientific read, importable without a configured database."""

from collections.abc import Callable
from typing import cast

from sqlalchemy import select
from sqlalchemy.orm import Session, SessionTransaction

from app.models.domain import ScientificCatalogEpoch

UNIT_EVIDENCE_FIELDS = (
    "id",
    "code",
    "default_unit_id",
    "data_type",
    "method",
    "basis",
    "wavelength",
    "assay_type",
)


def read_catalog_epoch(db: Session) -> int:
    """Read the catalog epoch without locking; call before resolving catalog inputs."""
    with db.no_autoflush:
        return db.execute(
            select(ScientificCatalogEpoch.revision).where(ScientificCatalogEpoch.id == 1)
        ).scalar_one()


class ScientificReadSession(Session):
    """A session whose every transaction is one REPEATABLE READ, read-only snapshot.

    Open it with ``app.db.database.scientific_read_session``, which sets that isolation.
    """

    _derived: tuple[SessionTransaction, dict[Callable[[Session], object], object]] | None = None

    def once_per_snapshot[T](self, derive: Callable[[Session], T]) -> T:
        """Return ``derive(self)``, computed at most once in the current transaction.

        Every caller in the transaction gets the same object, so none may change it.
        """
        transaction = self.get_transaction() or self.begin()
        if self._derived is None or self._derived[0] is not transaction:
            self._derived = (transaction, {})
        values = self._derived[1]
        if derive not in values:
            values[derive] = derive(self)
        return cast(T, values[derive])
