"""Select the scientific ingestion path from the persisted source discriminator."""

from app.models.domain import DataSource, DataSourceKind


def is_assay_source(data_source: DataSource | None) -> bool:
    """Return whether this data source's rows belong to the assay pipeline."""
    return data_source is not None and data_source.source_kind == DataSourceKind.ASSAY
