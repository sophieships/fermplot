"""Pydantic schema for the active workspace's metric-catalogue state."""

from pydantic import BaseModel


class CatalogueStatus(BaseModel):
    """Whether curated observations in the workspace carry superseded catalogue evidence."""

    stale: bool
