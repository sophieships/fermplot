"""Request body of the clock alignment declaration."""

from typing import Literal

from app.schemas.common import Closed


class ClockAlignmentDeclare(Closed):
    """The statement declared about the zero of a data source's elapsed time."""

    kind: Literal["run_zero"]
