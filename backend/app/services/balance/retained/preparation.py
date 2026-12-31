"""Freeze a stored balance spec and its inputs for fenced publication."""

from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.auth import (
    active_workspace,
    assert_live_response_authority,
    workspace_not_found,
)
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.models.domain import (
    ExperimentResponseSpecMetric,
    ExperimentResponseSpecVersion,
    ScientificManifestAcquisition,
)
from app.schemas.auth import Principal
from app.schemas.balance_specs import ScientificSpecV2, spec_inputs
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.retained_balance import BalanceManifestContext
from app.services.balance.retained.resolve import stream_balance
from app.services.response_result_choices import balance_result_choices
from app.services.retained_catalogue import MAX_CONTEXT_BYTES
from app.services.retained_execution import RETAINED_BUDGET
from app.services.retained_publication import (
    PreparationGuard,
    PreparedBalanceManifest,
    _ChunkWriter,
    _root_digest,
)
from app.services.retained_reservation import ScalarReservation
from app.services.retained_snapshot_budget import scientific_snapshot
from app.services.retained_storage import RetainedStorageError, storage_transaction


def _pinned_spec(
    db: Session, workspace_id: UUID, version_id: UUID
) -> tuple[ScientificSpecV2, ExperimentResponseSpecVersion]:
    version = db.scalar(
        select(ExperimentResponseSpecVersion).where(
            ExperimentResponseSpecVersion.id == version_id,
            ExperimentResponseSpecVersion.workspace_id == workspace_id,
        )
    )
    if version is None:
        raise workspace_not_found()
    spec = ScientificSpecV2.model_validate(version.spec)
    pin = ExperimentResponseSpecMetric
    pins = select(pin.input_key, pin.metric_id).where(
        pin.spec_version_id == version_id, pin.workspace_id == workspace_id
    )
    pinned = dict(db.execute(pins).all())
    if pinned != {key: given.metric_id for key, given in spec_inputs(spec).items()}:
        raise RetainedStorageError("retained_balance_metric_pins")
    return spec, version


def prepare_retained_balance(
    bind: Engine,
    actor: Principal,
    run_id: UUID,
    spec_version_id: UUID,
    reservation: ScalarReservation,
    guard: PreparationGuard,
    *,
    catalogue_plan: PilotCataloguePlan | UUID,
    storage_root: Path,
    run_declaration: ScientificSpecV2 | None = None,
) -> PreparedBalanceManifest:
    """Freeze a stored spec's inputs and chunk references for later publication."""
    workspace_id = active_workspace(actor).id
    with storage_transaction(bind) as db:
        assert_live_response_authority(db, actor)
    deadline = monotonic() + RETAINED_BUDGET.wall_seconds

    def checkpoint() -> None:
        if monotonic() >= deadline:
            raise RetainedStorageError("retained_snapshot_timeout")
        guard.check_active()

    writer = _ChunkWriter(bind, actor, reservation, storage_root, checkpoint)
    with scientific_snapshot(bind, guard, RETAINED_BUDGET) as db:
        if run_declaration is None:
            spec, version = _pinned_spec(db, workspace_id, spec_version_id)
        else:
            spec, version = run_declaration, None
        snapshot, result, _, sources, proofs, digests = stream_balance(
            db,
            workspace_id,
            run_id,
            spec,
            catalogue_plan,
            storage_root,
            checkpoint,
            experiment_id=version.experiment_id if version is not None else None,
            writer=writer,
            version_id=spec_version_id,
        )
        choices = balance_result_choices(db, version, snapshot, result)
        writer.flush()
    assert digests is not None
    context = BalanceManifestContext(
        reservation_id=reservation.held, choices=choices, **dict(snapshot)
    )
    if (
        len(canonical_bytes(context.model_dump(mode="json"), ASCII_COMPACT_FINITE))
        > MAX_CONTEXT_BYTES
    ):
        raise RetainedStorageError("retained_context_limit")
    chunks = tuple(writer.chunks)
    manifest_id = uuid4()
    return PreparedBalanceManifest(
        manifest_id,
        context,
        chunks,
        sources,
        (*proofs, *writer.proofs),
        _root_digest(context, chunks, sources),
        acquisitions=tuple(
            ScientificManifestAcquisition(
                manifest_id=manifest_id,
                input_key=key,
                acquisition_id=info.acquisition.id,
                workspace_id=workspace_id,
                run_id=run_id,
            )
            for key, info in context.inputs.items()
            if info.acquisition is not None
        ),
        result=result,
        execution_id=uuid4(),
        result_id=uuid4(),
        input_digests=digests,
    )
