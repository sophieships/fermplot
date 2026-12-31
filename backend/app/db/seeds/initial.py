"""The canonical units and scalar approvals shipped for a new lab."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.db.rate_activation import activate_rates
from app.models.domain import Unit
from app.schemas.catalogue_readiness import (
    PLAN_SCHEMA_VERSION,
    PilotCataloguePlan,
    PilotMetricApproval,
)
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.catalogue_validation import chain_identity
from app.services.pilot_catalogue_plans import register_pilot_plan

# The plans in docs/ops apply to existing catalogues. Only the first insert into
# an empty catalogue can carry these defaults without a revision or a backfill.
SHIPPED_UNITS = {
    "acetate_conc": "g/L",
    "acid_bottle_mass": "kg",
    "agitation": "RPM",
    "airflow_lpm": "mol/h",
    "airflow_setpoint": "mol/h",
    "amino_acids": "g/L",
    "amino_acids_delivered": "kg",
    "ammonia_conc": "mM",
    "analyser_sample_flow": "mol/h",
    "ar_percent": "%",
    "base_bottle_mass": "kg",
    "base_weight": "kg",
    "broth_density": "g/L",
    "broth_viscosity": "cP",
    "cell_diameter": "um",
    "cell_specific_productivity": "pg/cell/day",
    "cer": "mmol/L*hr",
    "co2_flow": "mol/h",
    "co2_flow_setpoint": "mol/h",
    "co2_percent": "%",
    "co2_release_total": "kg",
    "do": "%",
    "dry_cell_weight": "g/L",
    "ethanol_conc": "g/L",
    "feed_bottle_mass": "kg",
    "feed_delivered": "kg",
    "glucose": "g/L",
    "glucose_delivered": "kg",
    "glutamate_conc": "mM",
    "glutamine_conc": "mM",
    "glycerol_conc": "g/L",
    "glycerol_delivered": "kg",
    "h2o_percent": "%",
    "inlet_ar_percent": "%",
    "inlet_co2_percent": "%",
    "inlet_h2o_percent": "%",
    "inlet_n2_percent": "%",
    "inlet_o2_percent": "%",
    "ivcd": "10^6 cell day/mL",
    "lactate_conc": "g/L",
    "lactose_conc": "g/L",
    "methanol_conc": "g/L",
    "methanol_delivered": "kg",
    "n2_percent": "%",
    "o2_flow": "mol/h",
    "o2_flow_setpoint": "mol/h",
    "o2_percent": "%",
    "o2_uptake_total": "kg",
    "od_600": "AU",
    "off_gas_flow": "mol/h",
    "osmolality": "mOsm/kg",
    "our": "mmol/L*hr",
    "penicillin_conc": "g/L",
    "ph": "pH",
    "product": "kg",
    "product_concentration": "g/L",
    "productivity": "g/L/h",
    "protease_activity": "AU/mL",
    "sampled_volume": "L",
    "temperature": "C",
    "total_nitrogen": "g/L",
    "vessel_cer": "mol/h",
    "vessel_our": "mol/h",
    "vessel_volume": "L",
    "vessel_weight": "kg",
    "viability_percent": "%",
    "viable_cell_density": "10^6 cells/mL",
    "yield": "%",
}


def initial_units(db: Session) -> dict[str, UUID]:
    ids = {unit.symbol: unit.id for unit in db.scalars(select(Unit))}
    return {code: ids[symbol] for code, symbol in SHIPPED_UNITS.items()}


def approve_initial_catalogue(db: Session) -> None:
    """Register the distribution's decisions with the same checks as an operator plan."""
    db.flush()
    catalogue = load_bounded_catalogue(db)
    metrics, units, *_ = catalogue
    by_id = {unit.id: unit for unit in units}
    roots = {key: chain_identity(key, by_id)[0] for key in by_id}
    actor = "fermPlot shipped catalogue"
    now = utc_now()
    plan = PilotCataloguePlan(
        schema_version=PLAN_SCHEMA_VERSION,
        expected_catalogue_digest=catalogue_snapshot(*catalogue)["catalogue_digest"],
        reviewer=actor,
        reviewed_at=now,
        metrics=[
            PilotMetricApproval(
                metric_id=metric.id,
                canonical_unit_id=target,
                source_unit_ids=[key for key, root in roots.items() if root == roots[target]],
                absent_unit="withhold",
                rationale=f"{metric.code} in {by_id[target].symbol} and its shipped unit family",
            )
            for metric in metrics
            if (target := metric.default_unit_id) is not None
        ],
    )
    register_pilot_plan(db, plan=plan, operator=actor, activate=True)
    activate_rates(db, actor=actor, reviewer=actor, reviewed_at=now)
