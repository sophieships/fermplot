"""Adopt a reviewed canonical-unit plan and repair historical assays atomically."""

from __future__ import annotations

import argparse
import json
import math
import os
from collections import Counter
from itertools import groupby
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.csv_processor import CSVProcessor
from app.core.digests import ASCII_SPACED, Sha256Stream, canonical_bytes, sha256_hex
from app.core.gas_references import MOLAR_FLOW_ROOT
from app.core.quantity_kinds import GAS_FLOW_KINDS
from app.db.engines import create_utc_engine
from app.models.domain import (
    AssayResult,
    AuditAction,
    IngestionJob,
    MeasurementType,
    Run,
    TargetType,
    Unit,
)
from app.services.audit import stage_required_audit
from app.services.audit_context import AuditContext
from app.services.gas_flow_check import canonical_unit_problem
from app.services.metric_revisions import metric_snapshot, stage_metric_revision
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.sample_writes import apply_assay_quality_rules
from app.services.scientific_catalog import metric_species_formulas, unit_evidence_fingerprints
from app.services.scientific_eligibility import EVIDENCE_KEY, assay_unit_evidence
from app.services.unit_resolution import (
    AssayUnitIncompatibleError,
    assay_canonical_value,
    assay_species_basis,
    load_unit_resolver,
)


class CanonicalUnitPlan(BaseModel):
    """Explicit unit symbols for named metrics; null deliberately retains no canonical unit.

    ``replaces`` names, per metric, the one current canonical unit the plan may replace.
    Any other current unit still refuses.
    """

    model_config = ConfigDict(extra="forbid", strict=True)
    workspace_scope: Literal["all"]
    units: dict[str, str | None]
    replaces: dict[str, str] = Field(default_factory=dict, exclude_if=lambda v: not v)


def unfilled_part(db: Session, plan: CanonicalUnitPlan) -> CanonicalUnitPlan | None:
    """Narrow the plan to the units a metric lacks or may replace; None when nothing is left.

    A null entry and an existing default without a reviewed replacement drop out.
    Gas-flow assignments stay until they have a valid molar-flow default. Invalid
    entries stay for adoption to refuse.
    """
    if not plan.units or any(plan.units.get(code) is None for code in plan.replaces):
        return plan
    current = {
        code: (kind, unit)
        for code, kind, unit in db.execute(
            select(MeasurementType.code, MeasurementType.quantity_kind, Unit)
            .outerjoin(Unit, Unit.id == MeasurementType.default_unit_id)
            .where(MeasurementType.code.in_(plan.units))
        )
    }
    units = {}
    for code, symbol in plan.units.items():
        if code not in current:
            units[code] = symbol
        elif symbol is not None:
            kind, unit = current[code]
            if (
                unit is None
                or unit.symbol == plan.replaces.get(code)
                or (
                    kind in GAS_FLOW_KINDS
                    and (
                        symbol != MOLAR_FLOW_ROOT or canonical_unit_problem(kind, unit) is not None
                    )
                )
            ):
                units[code] = symbol
    if not units:
        return None
    replaces = {code: symbol for code, symbol in plan.replaces.items() if code in units}
    return CanonicalUnitPlan(workspace_scope=plan.workspace_scope, units=units, replaces=replaces)


def adopt_canonical_units(
    db: Session,
    plan: CanonicalUnitPlan,
    *,
    actor: str,
    apply: bool = False,
    fill: bool = False,
) -> dict[str, object]:
    """Stage one catalog/backfill transaction, refusing loss of numeric assay visibility.

    The caller commits on success. Reported values, sample and source identities, and
    time-series measurements are never rewritten. Every changed run receives one
    revision and one audit record with canonical before/after digests. A result reported
    in the root paired with its target unit converts through the metric's species, as
    ingestion does, and its unit evidence is written again. Fill mode validates and
    narrows the plan against the current catalog.
    """
    if not actor.strip():
        raise ValueError("An operator actor is required")
    if not plan.units:
        raise ValueError("The canonical-unit plan is empty")
    orphans = sorted(code for code in plan.replaces if plan.units.get(code) is None)
    if orphans:
        raise ValueError(f"Replacements need a target unit: {', '.join(orphans)}")
    db.execute(text("SET LOCAL lock_timeout = '5s'"))
    if apply:
        db.execute(
            text("LOCK TABLE units, unit_aliases, measurement_types IN SHARE ROW EXCLUSIVE MODE")
        )
        db.execute(text("LOCK TABLE assay_results IN SHARE ROW EXCLUSIVE MODE"))
    if fill:
        narrowed = unfilled_part(db, plan)
        if narrowed is None:
            return {"apply": apply, "skipped": True}
        plan = narrowed
    if apply:
        if db.scalar(select(IngestionJob.id).where(IngestionJob.live_status == "running").limit(1)):
            raise ValueError("Drain running ingestion attempts before canonical-unit adoption")
    resolver = load_unit_resolver(db)
    header_parser = CSVProcessor()
    metrics = {
        metric.code: metric
        for metric in db.scalars(
            select(MeasurementType).where(MeasurementType.code.in_(plan.units))
        )
    }
    missing = set(plan.units) - metrics.keys()
    if missing:
        raise ValueError(f"Unknown metric codes: {', '.join(sorted(missing))}")
    targets = {}
    changes = []
    changed: list[tuple[MeasurementType, Unit]] = []
    for code, symbol in sorted(plan.units.items()):
        metric = metrics[code]
        target = resolver.resolve(symbol).unit if symbol is not None else None
        if symbol is not None and (target is None or target.symbol != symbol):
            raise ValueError(f"Unknown canonical unit {symbol!r} for {code}")
        if target is not None and canonical_unit_problem(metric.quantity_kind, target) is not None:
            raise ValueError(f"{code} requires {MOLAR_FLOW_ROOT} as its canonical unit")
        target_id = target.id if target is not None else None
        change = {"code": code, "unit": symbol}
        if metric.default_unit_id not in (None, target_id):
            current = resolver.by_id(metric.default_unit_id)
            if current is None or plan.replaces.get(code) != current.symbol:
                raise ValueError(
                    f"{code} already has another canonical unit. Name its symbol in replaces."
                )
            change["replaced"] = current.symbol
        targets[metric.id] = (metric, target)
        if metric.default_unit_id != target_id:
            assert target is not None, "a plan only changes a metric to a unit it names"
            changes.append(change)
            changed.append((metric, target))
    digest = sha256_hex(plan.model_dump_json().encode())
    ctx = AuditContext(actor_name=actor, source="system", request_id=digest[:32])
    formulas = metric_species_formulas(db, metrics.values())
    fingerprints = None
    if apply:
        for metric, target in changed:
            before = metric_snapshot(db, metric)
            stage_metric_revision(db, metric, actor, before, change_note=f"Canonical plan {digest}")
            metric.default_unit_id = target.id
            stage_required_audit(
                db,
                ctx=ctx,
                action=AuditAction.UPDATE,
                target_type=TargetType.METRIC,
                target_id=str(metric.id),
                before=before,
                after={**metric_snapshot(db, metric), "plan_sha256": digest},
            )
        db.flush()
        fingerprints = unit_evidence_fingerprints(db)
    counts: Counter[str] = Counter()
    changed_runs = 0
    query = (
        select(AssayResult, Run.workspace_id)
        .join(Run, Run.id == AssayResult.run_id)
        .where(AssayResult.measurement_type_id.in_(targets))
        .order_by(AssayResult.run_id, AssayResult.id)
        .execution_options(yield_per=500)
    )
    for (run_id, workspace_id), rows in groupby(
        db.execute(query), key=lambda row: (row[0].run_id, row[1])
    ):
        changed_assays = 0
        before_hash, after_hash, reported_hash = (Sha256Stream() for _ in range(3))
        recovered_units = Counter()
        for result, _ in rows:
            metric, target = targets[result.measurement_type_id]
            counts["assays_inspected"] += 1
            reported_hash.update(
                canonical_bytes(
                    [
                        str(result.id),
                        str(result.sample_id),
                        result.value_numeric,
                        result.value_text,
                        str(result.data_source_id),
                        str(result.ingestion_job_id),
                    ],
                    ASCII_SPACED,
                )
            )
            if target is None:
                counts["retained_without_canonical_unit"] += 1
                continue
            numeric = result.value_numeric is not None and math.isfinite(result.value_numeric)
            unit = resolver.binding_by_id(result.unit_id)
            if (
                numeric
                and unit is None
                and (rejected := resolver.by_id(result.unit_id)) is not None
            ):
                raise AssayUnitIncompatibleError(
                    analyte=metric.code,
                    unit_symbol=rejected.symbol,
                    canonical_symbol=target.symbol,
                    rejected_symbol=rejected.symbol,
                )
            recovered = False
            metadata = result.result_metadata or {}
            header = metadata.get("column_name")
            if (
                unit is None
                and numeric
                and result.data_source_id is not None
                and result.method == "synthetic_csv"
                and metadata.get("synthetic") is True
                and isinstance(header, str)
            ):
                unit = resolver.resolve_stated(header_parser.extract_unit(header)).unit
                recovered = unit is not None
                if recovered:
                    recovered_units[unit.symbol] += 1
                    counts["reported_units_recovered"] += 1
            if numeric and unit is None:
                raise ValueError(
                    f"{metric.code} has a numeric historical assay without a convertible reported "
                    "unit; supply its provenance or retain no canonical unit"
                )
            basis = assay_species_basis(metric, target, unit, formulas) if numeric else None
            value = (
                assay_canonical_value(metric, target, unit, result.value_numeric, basis)
                if numeric
                else None
            )
            canonical_id = target.id if value is not None else None
            before_hash.update(
                canonical_bytes(
                    [
                        str(result.id),
                        str(result.canonical_unit_id),
                        result.canonical_value_numeric,
                    ],
                    ASCII_SPACED,
                )
            )
            after_hash.update(
                canonical_bytes([str(result.id), str(canonical_id), value], ASCII_SPACED)
            )
            counts["canonical_numeric" if value is not None else "without_canonical_numeric"] += 1
            if recovered or (result.canonical_unit_id, result.canonical_value_numeric) != (
                canonical_id,
                value,
            ):
                changed_assays += 1
                if apply:
                    result.canonical_unit_id = canonical_id
                    result.canonical_value_numeric = value
                    if recovered:
                        result.unit_id = unit.id
                    if basis is not None and fingerprints is not None:
                        result.result_metadata = {
                            **metadata,
                            EVIDENCE_KEY: assay_unit_evidence(
                                result,
                                metric,
                                unit,
                                target,
                                catalogue_fingerprint=fingerprints.through_species[str(metric.id)],
                                basis=basis,
                            ),
                        }
                    if (
                        result.measurement_id is None
                        and (result.observation_origin or {}).get("kind") != "source_cell"
                    ):
                        apply_assay_quality_rules(result, metric)
        if not changed_assays:
            continue
        counts["assays_changed"] += changed_assays
        changed_runs += 1
        if apply:
            db.flush()
            (revision,) = bump_run_data_revisions(db, workspace_id=workspace_id, run_ids=[run_id])
            stage_required_audit(
                db,
                ctx=ctx,
                action=AuditAction.UPDATE,
                target_type=TargetType.RUN,
                target_id=str(run_id),
                workspace_id=workspace_id,
                before={"canonical_sha256": before_hash.hexdigest()},
                after={
                    "operation": "canonical_assay_backfill",
                    "plan_sha256": digest,
                    "assay_count": changed_assays,
                    "data_revision": str(revision.data_revision),
                    "canonical_sha256": after_hash.hexdigest(),
                    "reported_values_sha256": reported_hash.hexdigest(),
                    "reported_units_recovered_from_headers": dict(recovered_units),
                },
            )
    if apply:
        db.flush()
    return {
        "apply": apply,
        "plan_sha256": digest,
        "catalog_changes": changes,
        "changed_runs": changed_runs,
        **counts,
    }


def main() -> None:
    """Preview or apply a reviewed plan against an explicitly configured migration database."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--actor", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--fill",
        action="store_true",
        help="adopt only the units a metric lacks and the replacements the plan names",
    )
    args = parser.parse_args()
    database_url = os.environ.get("MIGRATION_DATABASE_URL")
    if database_url in (None, ""):
        parser.error("MIGRATION_DATABASE_URL is required")
    plan = CanonicalUnitPlan.model_validate_json(args.plan.read_text())
    engine = create_utc_engine(database_url, isolation_level="REPEATABLE READ")
    try:
        report = None
        if args.apply and args.fill:
            # The write transaction needs a snapshot taken after it acquires the locks.
            with Session(engine) as db:
                db.execute(text("SET TRANSACTION READ ONLY"))
                narrowed = unfilled_part(db, plan)
            if narrowed is None and args.actor.strip():
                report = {"apply": True, "skipped": True}
        if report is None:
            with Session(engine) as db, db.begin():
                report = adopt_canonical_units(
                    db, plan, actor=args.actor, apply=args.apply, fill=args.fill
                )
        print(json.dumps(report, indent=2, sort_keys=True))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
