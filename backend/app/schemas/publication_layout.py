"""The presentation layout shared by board items and their published copies."""

from typing import Literal

from app.schemas.common import Closed, ResponseModel


class PublicationLayout(Closed, ResponseModel):
    """Width and page break for a board or report item."""

    width: Literal["full", "half"] = "full"
    page_break_before: bool = False
