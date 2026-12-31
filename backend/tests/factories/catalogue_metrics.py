"""Committed catalogue metrics and the observable state a metric catalog write may change."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select, text

from app.db.database import SessionLocal
from app.models.domain import AuditLog, MeasurementType, MetricHierarchy, MetricRevision
from tests.factories.platform_admins import commit_platform_admin


def create_metric(code: str, **fields: object) -> UUID:
    """Commit one metric and return its id."""
    values = {"name": code.replace("_", " ").title(), "is_active": True, "is_reviewed": True}
    with SessionLocal() as db:
        metric = MeasurementType(id=uuid4(), code=code, current_version=1, **{**values, **fields})
        db.add(metric)
        db.commit()
        return metric.id


def link_sub_metric(parent: UUID, child: UUID, priority: int) -> None:
    """Commit one parent-child link."""
    with SessionLocal() as db:
        db.add(MetricHierarchy(parent_metric_id=parent, child_metric_id=child, priority=priority))
        db.commit()


@dataclass(frozen=True)
class CatalogState:
    """Every metric row, link, revision and catalog audit row, and the catalogue epoch."""

    metrics: dict
    links: tuple
    revisions: tuple
    audit: tuple
    epoch: int


def catalog_state() -> CatalogState:
    """Read the committed state a metric catalog write may change."""
    with SessionLocal() as db:
        return CatalogState(
            metrics={
                row.code: row
                for row in db.execute(
                    select(
                        MeasurementType.code,
                        MeasurementType.current_version,
                        MeasurementType.is_active,
                        MeasurementType.is_reviewed,
                        MeasurementType.quality_rules,
                        MeasurementType.updated_at,
                    )
                )
            },
            links=tuple(
                db.execute(
                    select(
                        MetricHierarchy.parent_metric_id,
                        MetricHierarchy.child_metric_id,
                        MetricHierarchy.priority,
                    ).order_by(MetricHierarchy.parent_metric_id, MetricHierarchy.priority)
                ).all()
            ),
            revisions=tuple(
                db.execute(
                    select(
                        MetricRevision.measurement_type_id,
                        MetricRevision.version,
                        MetricRevision.changed_by,
                        MetricRevision.change_note,
                        MetricRevision.snapshot,
                    ).order_by(MetricRevision.measurement_type_id, MetricRevision.version)
                ).all()
            ),
            audit=tuple(
                db.execute(
                    select(
                        AuditLog.action,
                        AuditLog.target_type,
                        AuditLog.target_id,
                        AuditLog.workspace_id,
                        AuditLog.before_json,
                        AuditLog.after_json,
                    )
                    .where(AuditLog.target_type.in_(("metric", "metric_quality_rules")))
                    .order_by(AuditLog.id)
                ).all()
            ),
            epoch=db.scalar(text("SELECT revision FROM scientific_catalog_epoch WHERE id = 1")),
        )


def approve_copper(api_client, unit_id: UUID) -> None:
    """Add and approve a separate metric through the installation administrator's API."""
    client = api_client(principal=commit_platform_admin("Copper reviewer"))
    added = client.post(
        "/api/metrics", json={"display_name": "Copper", "default_unit_id": str(unit_id)}
    )
    assert added.status_code == 201, added.text
    review = client.get("/api/metrics/copper").json()["calculation"]
    approved = client.post(
        "/api/metrics/copper/review",
        json={"review_digest": review["review_digest"], "absent_unit": "withhold"},
    )
    assert approved.status_code == 200, approved.text
    assert client.get("/api/metrics/copper").json()["calculation"]["status"] == "approved"
