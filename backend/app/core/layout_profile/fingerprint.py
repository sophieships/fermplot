"""A layout's fingerprint: the readable signature of how a file's table is laid out, hashed."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.layout_profile.grammar import DelimitedContainer, LayoutProfile, WorkbookContainer

SIGNATURE_VERSION = 1


def draft_signature(
    container: DelimitedContainer | WorkbookContainer,
    header: Sequence[str],
    units: Sequence[str] | None,
    groups: Sequence[str] | None,
    *,
    across: bool = False,
) -> dict[str, Any]:
    """Return the signature of a table: how its bytes decode, its header cells and units row.

    A delimited file's decode facts are its encoding and delimiter, a workbook's the rows
    its header takes. The header cells keep their order and repeats; the units row's cells
    are trimmed. A two-row header also keeps its group row, each merged label over its span:
    joined header text alone does not say which row a unit stands in. Where the table
    stands, which sheet holds it, and every cell outside the header and units rows are left
    out.
    """
    if isinstance(container, WorkbookContainer):
        decode: dict[str, Any] = {"kind": container.kind, "header_rows": container.header_rows}
    else:
        decode = {
            "kind": container.kind,
            "encoding": container.encoding,
            "delimiter": container.delimiter,
        }
    return {
        "version": SIGNATURE_VERSION,
        **({"across": True} if across else {}),
        "container": decode,
        "header": list(header),
        "units": None if units is None else [cell.strip() for cell in units],
        "groups": None if groups is None else list(groups),
    }


def signature(
    profile: LayoutProfile, units: Sequence[str] | None, groups: Sequence[str] | None
) -> dict[str, Any]:
    """Return the signature of the table a profile found, given its units and group rows."""
    return draft_signature(
        profile.container,
        profile.read_header(),
        units,
        groups,
        across=profile.header.across is not None,
    )


def fingerprint_layout(layout_signature: Mapping[str, Any]) -> str:
    """Return ``layout-v<version>:`` and the SHA-256 of the signature's canonical JSON."""
    digest = canonical_digest(layout_signature, ARTIFACT_V1)
    return f"layout-v{layout_signature['version']}:{digest}"
