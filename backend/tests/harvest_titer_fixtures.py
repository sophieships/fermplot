"""Build a harvest run with paired, manually entered or censored assay results."""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import DataSource, MeasurementType, Run, RunEvent, Unit
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.acquisitions import ensure_source_segment
from app.services.sample_writes import create_assay_result, create_sample
from app.services.scientific_catalog import unit_evidence_fingerprints
from app.services.unit_resolution import load_unit_resolver
from tests.retained_execution_fixtures import refresh_fixture_plan


def _titer_run(
    fixture,
    basis,
    observations,
    *,
    partner=None,
    density=None,
    density_unit="kg/L",
    limits=None,
    manual=False,
):
    primary_code, primary_symbol = {
        "concentration": ("product_concentration", "g/L"),
        "cell_content": ("product_cell_content", "g/g"),
        "mass_fraction": ("product_mass_fraction", "wt%"),
        "active_titer": ("product_active_titer", "U/mL"),
    }[basis]
    partner_code, partner_symbol = (
        ("dry_cell_weight", "g/L") if basis == "cell_content" else ("broth_density", density_unit)
    )
    with Session(fixture.engine) as db:
        run = db.get_one(Run, fixture.run_id)
        primary = db.scalar(select(MeasurementType).where(MeasurementType.code == primary_code))
        primary_unit = db.scalar(select(Unit).where(Unit.symbol == primary_symbol))
        assert primary is not None and primary_unit is not None
        primary.default_unit_id = primary_unit.id
        metrics = [(primary, primary_unit)]
        if partner is not None:
            other = db.scalar(select(MeasurementType).where(MeasurementType.code == partner_code))
            other_unit = db.scalar(select(Unit).where(Unit.symbol == partner_symbol))
            assert other is not None and other_unit is not None
            other.default_unit_id = other_unit.id
            metrics.append((other, other_unit))
        db.flush()
        plan = fixture.plan.model_copy(
            update={
                "metrics": [
                    PilotMetricApproval(
                        metric_id=metric.id,
                        canonical_unit_id=unit.id,
                        source_unit_ids=[unit.id],
                        absent_unit="withhold",
                        rationale="Synthetic assay with a declared unit",
                        conversions=[],
                    )
                    for metric, unit in metrics
                ]
            }
        )
        fixture.plan = refresh_fixture_plan(db, plan)
        original = db.scalar(select(DataSource).where(DataSource.run_id == run.id))
        assert original is not None and run.origin_ts_utc is not None
        source = DataSource(
            run_id=run.id,
            workspace_id=run.workspace_id,
            source_type="csv",
            source_kind="assay",
            uploaded_file_id=original.uploaded_file_id,
            checksum=original.checksum,
        )
        db.add(source)
        db.flush()
        segment = ensure_source_segment(
            db,
            source,
            channel_key="assays",
            channel_kind="assay_results",
            coordinate_frame="sample_collection",
        )
        resolver = load_unit_resolver(db)
        fingerprints = unit_evidence_fingerprints(db)
        for index, (draw_hours, value) in enumerate(observations):
            sample = create_sample(
                db,
                run_id=run.id,
                run_origin=run.origin_ts_utc,
                sample_code=f"sample-{index + 1}",
                sample_ts_utc=run.origin_ts_utc + timedelta(hours=draw_hours),
            )
            for metric, unit in metrics:
                measured = value if metric.id == primary.id else (partner or {}).get(index)
                if measured is not None:
                    create_assay_result(
                        db,
                        workspace_id=run.workspace_id,
                        sample=sample,
                        metric=metric,
                        unit=unit,
                        resolver=resolver,
                        catalogue_fingerprint=fingerprints[str(metric.id)],
                        value_numeric=measured,
                        censoring=(limits or {}).get(index) if metric.id == primary.id else None,
                        data_source_id=None if manual else source.id,
                        acquisition_source_segment=None if manual else segment,
                        result_metadata={"analysis_time_hours": 35},
                    )
        db.add(
            RunEvent(
                run_id=run.id,
                event_type="harvest",
                event_kind="final_harvest",
                event_ts_utc=run.origin_ts_utc + timedelta(hours=30),
            )
        )
        output_unit = (
            primary_unit
            if basis == "active_titer"
            else db.scalar(select(Unit).where(Unit.symbol == "g/L"))
        )
        assert output_unit is not None
        fixture.spec = ScientificSpecV1.model_validate(
            {
                "input": {
                    "metric_id": primary.id,
                    "source_kind": "assay_results",
                    "titer_basis": basis,
                    "density_kg_per_l": density,
                },
                "selection": {
                    "window": {
                        "kind": "event",
                        "event": {
                            "policy": "unique_event_kind:v1",
                            "event_kind": "final_harvest",
                        },
                    }
                },
                "calculation": {
                    "method": "event_value:v1",
                    "parameters": {
                        "selection": "prior",
                        "tolerance_hours": 4,
                        "tolerance_rule": "event_value_tolerance_by_source:v1",
                    },
                },
                "output": {"unit_id": output_unit.id},
            }
        )
        db.commit()
