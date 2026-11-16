"""Name the source profile revision each data source is read under."""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import DataSource, SourceProfile, SourceProfileRevision
from app.schemas.source_profile_matches import SourceProfileReference, SourceProfileRevisionRef


def source_profile_references(
    db: Session, sources: Iterable[DataSource]
) -> dict[UUID, SourceProfileReference]:
    """Name the profile and revision each profiled source is read under, by source id."""
    read_under = {
        source.id: source.source_profile_revision_id
        for source in sources
        if source.source_profile_revision_id is not None
    }
    if not read_under:
        return {}
    named = {
        revision.id: SourceProfileReference(
            id=profile.id,
            name=profile.name,
            revision=SourceProfileRevisionRef(
                id=revision.id, revision_number=revision.revision_number
            ),
        )
        for profile, revision in db.execute(
            select(SourceProfile, SourceProfileRevision)
            .join(SourceProfile, SourceProfile.id == SourceProfileRevision.profile_id)
            .where(SourceProfileRevision.id.in_(set(read_under.values())))
        ).all()
    }
    return {source_id: named[revision_id] for source_id, revision_id in read_under.items()}
