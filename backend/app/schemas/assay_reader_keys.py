"""The keys a staged analyser file holds for an assay reader's analyte map."""

from typing import Literal
from uuid import UUID

from app.schemas.common import Closed, ResponseModel

AssayReaderName = Literal["cedex_bio_ht", "vi_cell_xr", "nucleoview"]


class AssayReaderKeyRead(Closed):
    """A test code or result line, and the unit the file states for it, if any."""

    key: str
    unit: str | None


class AssayReaderKeys(Closed, ResponseModel):
    """Every key the staged file holds under the reader, in file order.

    An upload with this reader names each of them in ``analytes``, or its job fails.
    """

    schema_version: Literal[1] = 1
    id: UUID
    reader: AssayReaderName
    keys: list[AssayReaderKeyRead]
