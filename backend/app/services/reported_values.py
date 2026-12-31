"""Source values for run display, export, and retained-unit checks."""

import numpy as np
from numpy.typing import NDArray

from app.services.channel_fetch import StoredChannel


def reported_values(stored: StoredChannel) -> NDArray[np.float64] | None:
    """Return every point's value as the source reported it, NaN where it held no number.

    A channel whose source unit differs from its unit stores the reported values; any other
    reports the value ingestion stored. None means the unit differs and the row predates
    the writer of reported values (``docs/contracts/measurement-rw.md``).
    """
    channel = stored.channel
    if channel.unit_id is not None and channel.source_unit_id not in (None, channel.unit_id):
        return stored.source_value
    return np.where(stored.unavailable, np.nan, stored.stored_value)
