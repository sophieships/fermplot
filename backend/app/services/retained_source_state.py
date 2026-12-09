"""Whether a source's retained file still holds the bytes its checksum records."""

from __future__ import annotations

import re
from collections.abc import Callable

from app.core.digests import Sha256Stream
from app.models.domain import DataSource, UploadedFile
from app.services.upload_storage import resolve_upload_path

SOURCE_BYTE_LIMIT = 256 * 1024 * 1024


def retained_source_state(
    source: DataSource, uploaded: UploadedFile | None, check_budget: Callable[[], None]
) -> str:
    """Verify retained bytes against their recorded checksum without revealing paths.

    ``check_budget`` raises ``TimeoutError`` once the caller's deadline has passed; it is
    called between file chunks.
    """
    if uploaded is None or uploaded.file_path is None or uploaded.file_path == "":
        return "missing"
    if source.checksum is None or not re.fullmatch(r"[0-9a-fA-F]{64}", source.checksum):
        return "checksum_missing"
    try:
        path = resolve_upload_path(uploaded.file_path)
        if path.stat().st_size > SOURCE_BYTE_LIMIT:
            return "source_too_large"
        digest = Sha256Stream()
        consumed = 0
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                check_budget()
                consumed += len(chunk)
                if consumed > SOURCE_BYTE_LIMIT:
                    raise ValueError("Source byte limit exceeded")
                digest.update(chunk)
    except TimeoutError:
        raise
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError):
        return "unreadable"
    return "verified" if digest.hexdigest() == source.checksum.lower() else "checksum_mismatch"
