"""Read a retained source file and check its bytes against the upload's checksum."""

from __future__ import annotations

from app.core.digests import sha256_hex
from app.kernel.refusals import CodedError

SOURCE_READ_FAILED = "source_read_failed"
SOURCE_CHECKSUM_MISMATCH = "source_checksum_mismatch"


class SourceFileError(CodedError):
    """Raised when a retained source file is unreadable or is not the uploaded file."""


def read_source_bytes(file_path: str, expected_checksum: str | None) -> tuple[bytes, str]:
    """Read a retained file once and return its bytes with their SHA-256.

    The digest is taken from the bytes returned, so a caller that parses them parses
    what was checked.

    Raises:
        SourceFileError: If the file cannot be read, or its digest is not
            ``expected_checksum``; the context of a mismatch carries both digests.
    """
    try:
        with open(file_path, "rb") as handle:
            payload = handle.read()
    except OSError as exc:
        raise SourceFileError(
            f"Could not read the retained source file: {exc}",
            code=SOURCE_READ_FAILED,
        ) from exc

    actual_checksum = sha256_hex(payload)
    if expected_checksum is not None and actual_checksum != expected_checksum.lower():
        raise SourceFileError(
            "The retained source file does not match its recorded checksum",
            code=SOURCE_CHECKSUM_MISMATCH,
            context={
                "expected_checksum": expected_checksum,
                "actual_checksum": actual_checksum,
            },
        )
    return payload, actual_checksum
