"""Name the source profile revision each data source is read under."""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import DataSource, SourceProfile, SourceProfileRevision
from app.schemas.source_profile_matches import SourceProfileReference, SourceProfileRevisionRef


def profile_reference(
    profile: SourceProfile, revision: SourceProfileRevision
) -> SourceProfileReference:
    """Name a profile and one of its revisions."""
    return SourceProfileReference(
        id=profile.id,
        name=profile.name,
        revision=SourceProfileRevisionRef(id=revision.id, revision_number=revision.revision_number),
    )


def profiled_revisions(
    db: Session, revision_ids: set[UUID]
) -> list[tuple[SourceProfile, SourceProfileRevision]]:
    """Return each of these revisions with its profile."""
    if not revision_ids:
        return []
    return list(
        db.execute(
            select(SourceProfile, SourceProfileRevision)
            .join(SourceProfile, SourceProfile.id == SourceProfileRevision.profile_id)
            .where(SourceProfileRevision.id.in_(revision_ids))
        )
        .tuples()
        .all()
    )


def source_profile_references(
    db: Session, sources: Iterable[DataSource]
) -> dict[UUID, SourceProfileReference]:
    """Name the profile and revision each profiled source is read under, by source id."""
    read_under = {
        source.id: source.source_profile_revision_id
        for source in sources
        if source.source_profile_revision_id is not None
    }
    named = {
        revision.id: profile_reference(profile, revision)
        for profile, revision in profiled_revisions(db, set(read_under.values()))
    }
    return {source_id: named[revision_id] for source_id, revision_id in read_under.items()}
