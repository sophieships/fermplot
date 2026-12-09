"""Attribution for a published dataset loaded into a workspace."""

from pydantic import BaseModel


class DatasetCitation(BaseModel):
    """The deposit's authors, title, year, DOI, and license."""

    authors: list[str]
    title: str
    year: int
    doi: str
    license: str
