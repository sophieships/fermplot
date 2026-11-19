"""Canonical numerical dependency identities for response admission and freshness."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ASCII_COMPACT_FINITE, canonical_digest
from app.core.job_status import JOB_TERMINAL
from app.models.domain import Job, ResponseJob
from app.schemas.common import ClosedStrict, Digest, Revision
from app.schemas.scientific_specs import MethodName
from app.services import retained_execution, scientific_methods


@dataclass(frozen=True)
class MatchingResponseJob:
    """Latest matching operational state, with live jobs preferred over terminal history."""

    id: UUID
    state: str
    dependency_digest: str


def matching_response_jobs(
    db: Session, workspace_id: UUID, experiment_id: UUID, digests: list[str]
) -> dict[str, MatchingResponseJob]:
    """Resolve one bounded matching job per dependency identity without exposing authority."""
    subject = ResponseJob
    query = select(subject.id, Job.state, subject.dependency_digest).join(
        Job, Job.id == subject.id
    ).where(
        subject.workspace_id == workspace_id, subject.experiment_id == experiment_id,
        subject.dependency_digest.in_(digests),
    ).distinct(subject.dependency_digest).order_by(
        subject.dependency_digest, JOB_TERMINAL.sql(Job.state), Job.enqueue_order.desc(),
    )
    return {
        row.dependency_digest: MatchingResponseJob(row.id, row.state, row.dependency_digest)
        for row in db.execute(query)
    }


class ResponseDependencies(ClosedStrict):
    """All current inputs that can change a response execution's scientific result."""

    workspace_id: UUID
    experiment_id: UUID
    run_id: UUID
    response_id: UUID
    spec_version_id: UUID
    spec_digest: Digest
    method: MethodName
    run_data_revision: Revision
    catalogue_epoch: Revision
    plan_registration_id: UUID
    plan_digest: Digest
    evaluator_implementation_digest: Digest
    resolver_implementation_digest: Digest

    @property
    def digest(self) -> str:
        """Return the canonical identity shared by admission and prepared reads."""
        return canonical_digest(self.model_dump(mode="json"), ASCII_COMPACT_FINITE)

    def job_fields(self) -> dict:
        """Return immutable admission pins stored on a new response job."""
        return {
            "run_data_revision": int(self.run_data_revision),
            "catalogue_epoch": int(self.catalogue_epoch),
            "resolver_implementation_digest": self.resolver_implementation_digest,
            "dependency_digest": self.digest,
        }


def current_response_dependencies(
    *,
    workspace_id: UUID,
    experiment_id: UUID,
    run_id: UUID,
    response_id: UUID,
    spec_version_id: UUID,
    spec_digest: str,
    method: str,
    run_data_revision: int,
    catalogue_epoch: int,
    plan_registration_id: UUID,
    plan_digest: str,
) -> ResponseDependencies:
    """Pin current numerical generations and both executing implementations."""
    return ResponseDependencies(
        workspace_id=workspace_id,
        experiment_id=experiment_id,
        run_id=run_id,
        response_id=response_id,
        spec_version_id=spec_version_id,
        spec_digest=spec_digest,
        method=method,
        run_data_revision=str(run_data_revision),
        catalogue_epoch=str(catalogue_epoch),
        plan_registration_id=plan_registration_id,
        plan_digest=plan_digest,
        evaluator_implementation_digest=scientific_methods.IMPLEMENTATION_DIGEST,
        resolver_implementation_digest=retained_execution.RESOLVER_IMPLEMENTATION_DIGEST,
    )
