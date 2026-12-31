"""The release's calculation approvals for a newly migrated database."""

import json
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from time import monotonic
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.db.rate_activation import activate_rates
from app.models.domain import (
    ActivePilotCataloguePlan,
    PilotCatalogueRegistration,
    RetainedStorageCapacity,
    ScientificRateUnit,
)
from app.schemas.catalogue_readiness import (
    PLAN_SCHEMA_VERSION,
    PilotCataloguePlan,
    PilotMetricApproval,
)
from app.schemas.retained_storage_configuration import RetainedStoragePlan
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.catalogue_validation import chain_identity
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.pilot_plan_selection import active_plan
from app.services.retained_storage import retained_file_exclusion
from app.services.retained_storage_operations import (
    InsufficientHeadroom,
    apply_plan,
    document_digest,
    measure,
    plan_template,
)
from app.services.upload_storage import UPLOAD_STORAGE_DIR

RELEASE = "fermPlot release"
STARTER = Path(__file__).with_name("starter.json")


def seed_approvals(db: Session) -> None:
    """Bind the release decisions to this installation's generated IDs, once at bootstrap."""
    db.get_one(ActivePilotCataloguePlan, 1, with_for_update=True)
    if db.scalar(select(PilotCatalogueRegistration.id).limit(1)) is not None:
        return
    if db.scalar(select(ScientificRateUnit.output_unit_id).limit(1)) is not None:
        return
    decisions = json.loads(STARTER.read_text())
    catalogue = load_bounded_catalogue(db)
    metrics, units, *_ = catalogue
    if missing := {m.code for m in metrics} - decisions["metrics"].keys():
        raise ValueError(f"Missing release decision for {sorted(missing)}")
    by_symbol = {unit.symbol: unit for unit in units}
    by_id = {unit.id: unit for unit in units}
    sources = {}
    for symbol, expected in decisions["units"].items():
        unit = by_symbol[symbol]
        root, factor, offset = chain_identity(unit.id, by_id)
        if [unit.unit_type, by_id[root].symbol, str(factor), str(offset)] != expected:
            raise ValueError(f"Review the changed unit definition for {symbol}")
        sources.setdefault(root, []).append(unit.id)

    approvals = []
    for metric in sorted(metrics, key=lambda m: m.code):
        symbol = decisions["metrics"][metric.code]
        if symbol is None:
            continue
        canonical = by_symbol[symbol]
        if metric.default_unit_id not in (None, canonical.id):
            raise ValueError(f"Review the changed default for {metric.code}")
        metric.default_unit_id = canonical.id
        root, _, _ = chain_identity(canonical.id, by_id)
        approvals.append(
            PilotMetricApproval(
                metric_id=metric.id,
                canonical_unit_id=canonical.id,
                source_unit_ids=sources[root],
                absent_unit="adopt_canonical" if metric.code in ("ph", "od_600") else "withhold",
                rationale=f"Release review of {metric.code} in {symbol} and shipped conversions.",
            )
        )
    db.flush()
    reviewed_at = utc_now()
    plan = PilotCataloguePlan(
        schema_version=PLAN_SCHEMA_VERSION,
        expected_catalogue_digest=catalogue_snapshot(*catalogue)["catalogue_digest"],
        reviewer=RELEASE,
        reviewed_at=reviewed_at,
        metrics=approvals,
    )
    register_pilot_plan(db, plan=plan, operator=RELEASE, activate=True)
    activate_rates(db, actor=RELEASE, reviewer=RELEASE, reviewed_at=reviewed_at)


@contextmanager
def starter_storage(db: Session, workspaces: list[UUID]) -> Generator[None]:
    """Keep the volume locked through the first workspace commit, including its audit."""
    if not workspaces or db.get(RetainedStorageCapacity, 1) is not None:
        yield
        return
    active = active_plan(db)
    if active is None or active.registration.operator_actor != RELEASE:
        yield
        return
    with retained_file_exclusion(UPLOAD_STORAGE_DIR, whole_volume=True):
        for workspace_id in workspaces:
            measurement = measure(
                db,
                workspace_id=workspace_id,
                storage_root=UPLOAD_STORAGE_DIR,
                deadline=monotonic() + 60,
            )
            plan = RetainedStoragePlan.model_validate_json(
                canonical_bytes(
                    {
                        **plan_template(measurement),
                        "minimum_free_bytes": 1024**3,
                        "retained_limit_bytes": 2 * 1024**3,
                        "rationale": "Allow 2 GiB of results and leave 1 GiB free on the volume.",
                    },
                    ASCII_COMPACT_FINITE,
                )
            )
            try:
                apply_plan(
                    db,
                    plan,
                    storage_root=UPLOAD_STORAGE_DIR,
                    expected_digest=document_digest(plan),
                    actor=RELEASE,
                    reason=plan.rationale,
                )
            except InsufficientHeadroom:
                print(
                    "Less than 3 GiB free. Retained calculations need a storage allowance. "
                    f"Run python -m app.db.retained_storage --workspace {workspace_id} "
                    "--output storage-review, then review the template and apply with "
                    f"python -m app.db.retained_storage --workspace {workspace_id} "
                    "--apply PLAN --expected-digest DIGEST --actor NAME --reason REASON",
                    file=sys.stderr,
                )
        yield
