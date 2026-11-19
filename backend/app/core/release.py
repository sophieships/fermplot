"""The release image this process runs, as its container environment names it."""

import os


def running_release() -> str | None:
    """Return ``IMAGE_TAG``, or None where no deployment set it."""
    return os.environ.get("IMAGE_TAG") or None
