"""The upload names a layout profile's container reads, and the workbooks none reads."""

from __future__ import annotations

from app.core.layout_profile.grammar import LayoutProfile, WorkbookContainer
from app.core.layout_profile.refusal import (
    LAYOUT_CONTAINER_MISMATCH,
    LAYOUT_WORKBOOK_FORMAT_UNSUPPORTED,
    LAYOUT_WORKBOOK_PROFILE_REQUIRED,
    LayoutRefusal,
)

DELIMITED_EXTENSIONS = (".csv", ".tsv", ".txt", ".lvm")
WORKBOOK_EXTENSIONS = (".xlsx",)
UNSUPPORTED_WORKBOOK_EXTENSIONS = (".xls", ".xlsm", ".xlsb")


def admit_name(filename: str, profile: LayoutProfile | None) -> bool:
    """Return whether an upload is a workbook, or refuse a name its profile does not read.

    Without a profile, a name that is not a workbook's is left to the plain upload's check.

    Raises:
        LayoutRefusal: ``layout_workbook_format_unsupported`` for an ``.xls``, ``.xlsm`` or
            ``.xlsb`` name, ``layout_workbook_profile_required`` for an ``.xlsx`` name
            without a profile, or ``layout_container_mismatch`` for a name the profile's
            container does not read.
    """
    name = filename.lower()
    for extension in UNSUPPORTED_WORKBOOK_EXTENSIONS:
        if name.endswith(extension):
            raise LayoutRefusal(
                LAYOUT_WORKBOOK_FORMAT_UNSUPPORTED,
                f"A {extension} workbook cannot be read; save it as .xlsx",
                {"extension": extension},
            )
    if profile is None:
        if name.endswith(WORKBOOK_EXTENSIONS):
            raise LayoutRefusal(
                LAYOUT_WORKBOOK_PROFILE_REQUIRED,
                "An .xlsx workbook is read only under a layout_profile",
                {},
            )
        return False
    container = profile.container
    workbook = isinstance(container, WorkbookContainer)
    extensions = WORKBOOK_EXTENSIONS if workbook else DELIMITED_EXTENSIONS
    if not name.endswith(extensions):
        raise LayoutRefusal(
            LAYOUT_CONTAINER_MISMATCH,
            f"A {container.kind} layout_profile reads only {', '.join(extensions)} files",
            {"container": container.kind, "extensions": list(extensions)},
        )
    return workbook
