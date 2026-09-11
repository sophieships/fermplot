"""Read bounded operator documents and create private output files exclusively."""

import os
from pathlib import Path


def read_bounded_text(path: Path, *, byte_limit: int, size_error: str) -> str:
    """Read a UTF-8 document within its operator-defined byte limit."""
    with path.open("rb") as handle:
        payload = handle.read(byte_limit + 1)
    if len(payload) > byte_limit:
        raise ValueError(size_error)
    return payload.decode("utf-8")


def write_private_text(path: Path, payload: str) -> None:
    """Create a private text file, refusing any existing destination."""
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
        handle.write(payload)
