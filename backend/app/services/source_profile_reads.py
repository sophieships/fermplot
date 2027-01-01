"""Read a workspace's source profiles, revisions and channel rule status."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.core.listing import keyset_page
from app.models.domain import (
    DataSource,
    Run,
    SourceProfile,
    SourceProfileRevision,
    SourceProfileRevisionState,
    UploadedFile,
)
from app.schemas.channel_rules import StaleChannelRule
from app.schemas.source_profiles import (
    SourceProfilePage,
    SourceProfilePinnedSource,
    SourceProfilePinnedSourcePage,
    SourceProfileRead,
    SourceProfileRevisionEntry,
    SourceProfileRevisionRead,
    SourceProfileRevisionStatus,
    SourceProfileRevisionSummary,
    SourceProfileSummary,
)
from app.services.channel_rules import revision_rules, stale_rules, stale_rules_by_revision
from app.services.source_profiles import revision_sample_order, visible_profile, visible_revision
from app.services.staged_source_files import staged_example


def _summary(profile: SourceProfile, latest: UUID | None) -> SourceProfileSummary:
    return SourceProfileSummary(
        id=profile.id,
        name=profile.name,
        record_revision=profile.record_revision,
        created_by=profile.created_by,
        created_at=profile.created_at,
        retired_at=profile.retired_at,
        latest_approved_revision_id=latest,
    )


def read_profiles(
    db: Session, workspace_id: UUID, *, limit: int, cursor: str | None
) -> SourceProfilePage:
    """List the workspace's profiles newest first behind a scoped cursor."""
    rows, next_cursor = keyset_page(
        db,
        select(SourceProfile).where(SourceProfile.workspace_id == workspace_id),
        scope=f"source_profiles:{workspace_id}",
        cursor=cursor,
        limit=limit,
        moment=SourceProfile.created_at,
        identity=SourceProfile.id,
    )
    latest = {
        profile_id: revision_id
        for profile_id, revision_id in db.execute(
            select(SourceProfileRevision.profile_id, SourceProfileRevision.id)
            .where(
                SourceProfileRevision.profile_id.in_([row.id for row in rows]),
                SourceProfileRevision.state == SourceProfileRevisionState.APPROVED,
            )
            .order_by(
                SourceProfileRevision.profile_id, SourceProfileRevision.revision_number.desc()
            )
            .ext(distinct_on(SourceProfileRevision.profile_id))
        ).all()
    }
    return SourceProfilePage(
        items=[_summary(row, latest.get(row.id)) for row in rows], next_cursor=next_cursor
    )


def _source_counts(
    db: Session,
    workspace_id: UUID,
    revision_ids: list[UUID],
    column: InstrumentedAttribute[UUID | None],
    *criteria: ColumnElement[bool],
) -> dict[UUID | None, int]:
    return dict(
        db.execute(
            select(column, func.count())
            .where(DataSource.workspace_id == workspace_id, column.in_(revision_ids), *criteria)
            .group_by(column)
        ).all()
    )


def _pin_counts(
    db: Session, workspace_id: UUID, revision_ids: list[UUID]
) -> dict[UUID | None, int]:
    return _source_counts(
        db,
        workspace_id,
        revision_ids,
        DataSource.channel_rules_revision_id,
        DataSource.removed_at.is_(None),
    )


def _revision_status(
    revision: SourceProfileRevision, stale: list[dict[str, Any]], pinned_source_count: int
) -> SourceProfileRevisionStatus:
    return SourceProfileRevisionStatus(
        **SourceProfileRevisionSummary.model_validate(revision).model_dump(),
        stale_rules=[StaleChannelRule.model_validate(rule) for rule in stale],
        pinned_source_count=pinned_source_count,
    )


def read_profile(db: Session, workspace_id: UUID, profile_id: UUID) -> SourceProfileRead:
    """Read one profile with every revision, newest first."""
    profile = visible_profile(db, workspace_id, profile_id)
    revisions = db.scalars(
        select(SourceProfileRevision)
        .where(SourceProfileRevision.profile_id == profile.id)
        .order_by(SourceProfileRevision.revision_number.desc())
    ).all()
    latest = next(
        (row.id for row in revisions if row.state == SourceProfileRevisionState.APPROVED), None
    )
    revision_ids = [row.id for row in revisions]
    counts = _source_counts(db, workspace_id, revision_ids, DataSource.source_profile_revision_id)
    pin_counts = _pin_counts(db, workspace_id, revision_ids)
    stale = stale_rules_by_revision(db, revisions)
    return SourceProfileRead(
        **_summary(profile, latest).model_dump(),
        revisions=[
            SourceProfileRevisionEntry(
                **_revision_status(
                    row, stale.get(row.id, []), pin_counts.get(row.id, 0)
                ).model_dump(),
                source_count=counts.get(row.id, 0),
            )
            for row in revisions
        ],
    )


def read_revision(
    db: Session, workspace_id: UUID, profile_id: UUID, revision_id: UUID
) -> SourceProfileRevisionRead:
    """Read one revision of the workspace's profile with the layout and rules its body holds."""
    revision = visible_revision(db, workspace_id, profile_id, revision_id)
    rules = revision_rules(revision)
    pin_counts = _pin_counts(db, workspace_id, [revision_id])
    return SourceProfileRevisionRead(
        **_revision_status(
            revision, stale_rules(db, rules), pin_counts.get(revision_id, 0)
        ).model_dump(),
        profile_id=revision.profile_id,
        example_source_file_id=(
            staged_example(db, workspace_id, revision.example_sha256)
            if revision.state == SourceProfileRevisionState.PROPOSED
            else None
        ),
        layout=json.loads(revision.body)["layout"],
        channels=rules,
        sample_order=revision_sample_order(revision),
    )


def read_pinned_sources(
    db: Session, workspace_id: UUID, profile_id: UUID, revision_id: UUID, *, limit: int, offset: int
) -> SourceProfilePinnedSourcePage:
    """Read a page of the sources whose current rules pin names this revision."""
    visible_revision(db, workspace_id, profile_id, revision_id)
    scope = (
        DataSource.workspace_id == workspace_id,
        DataSource.removed_at.is_(None),
        DataSource.channel_rules_revision_id == revision_id,
    )
    total = db.scalar(select(func.count()).select_from(DataSource).where(*scope)) or 0
    rows = db.execute(
        select(DataSource.id, DataSource.run_id, Run.name, UploadedFile.filename)
        .select_from(DataSource)
        .join(Run, (Run.id == DataSource.run_id) & (Run.workspace_id == DataSource.workspace_id))
        .outerjoin(
            UploadedFile,
            (UploadedFile.id == DataSource.uploaded_file_id)
            & (UploadedFile.workspace_id == DataSource.workspace_id),
        )
        .where(*scope)
        .order_by(DataSource.created_at, DataSource.id)
        .limit(limit)
        .offset(offset)
    )
    return SourceProfilePinnedSourcePage(
        data_sources=[
            SourceProfilePinnedSource(id=source_id, run_id=run_id, run_name=run_name, filename=name)
            for source_id, run_id, run_name, name in rows
        ],
        total=total,
        limit=limit,
        offset=offset,
    )
