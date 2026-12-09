"""Score both whole-run productivity variants against clean generator truth."""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

from app.schemas.balance_roles import ROLE_QUANTITY_KINDS, MetricIdentity
from app.schemas.balance_specs import (
    BalanceRole,
    BalanceSelection,
    ProductivityCalculation,
    ProductivityParameters,
    ProductivityVariant,
    ScientificSpecV2,
)
from app.schemas.run_opening_amounts import RunOpeningAmountRead
from app.schemas.scientific_specs import AllWindow, SpecInput
from app.services.balance.evaluator import evaluate_balance_spec
from app.services.scientific_methods import ResolvedEventInstant
from scripts.analysis_scoring.amounts import withdrawal_input
from scripts.analysis_scoring.columns import (
    MAX_BRACKET_GAP_HOURS,
    SERIES,
    VOLUME,
    run_input,
    vessel_facts,
)
from scripts.analysis_scoring.corpus import CorpusRun
from scripts.analysis_scoring.results import Measured, Refused, RunScore
from scripts.synth_data.productivity import PRODUCT_ASSAYS, opening_assay_time


def score_productivity(run: CorpusRun, *, variant: ProductivityVariant) -> RunScore:
    """Evaluate the observed product assays, working volume and withdrawals."""
    truth = run.truth.get("balance", {}).get("volumetric_productivity")
    if truth is None or truth[variant] == 0:
        return None
    assay = PRODUCT_ASSAYS[run.model_key]
    readings = run.channels.get(assay.column)
    if readings is None:
        return Refused("product_assay_missing")
    assay_results = any(
        group["name"] == "assay" and assay.column in group["metrics"]
        for group in run.truth["series_groups"]
    )
    events = {event["event_type"]: event["time_hours"] for event in run.truth["events"]}
    start, end = events["inoculation"], events["harvest"]
    volume = run.channels.get(VOLUME)
    final_l = (
        None
        if volume is None
        else next(
            (
                value
                for time, value in reversed(
                    tuple(zip(volume.times_hours, volume.values, strict=True))
                )
                if time <= end
            ),
            None,
        )
    )
    if final_l is None or final_l <= 0:
        return Refused("final_harvest_withdrawal_missing")
    facts, channels = vessel_facts(run)
    declarations = {}
    if not assay_results or opening_assay_time(readings.times_hours, start, end) is None:
        declarations[assay.species] = RunOpeningAmountRead(
            id=SERIES,
            species=assay.species,
            reason=assay.zero_reason,
            actor_name="Synthetic corpus",
            declared_at=datetime(2000, 1, 1, tzinfo=UTC),
        )
    opening = replace(
        facts.opening, inoculation_hours=start, inoculation_event_count=1, declarations=declarations
    )
    withdrawals = replace(
        facts.channel_withdrawals, harvested=((end, final_l),), final_harvest_hours=end
    )
    facts = replace(facts, opening=opening, channel_withdrawals=withdrawals)
    inputs = withdrawal_input(run)
    inputs["concentration"] = run_input(readings)
    roles: dict[BalanceRole, SpecInput] = {
        role: SpecInput(
            metric_id=UUID(int=index),
            source_kind="assay_results"
            if role == "concentration" and assay_results
            else "measurements",
        )
        for index, role in enumerate(inputs, 1)
    }
    identities = {
        given.metric_id: MetricIdentity(ROLE_QUANTITY_KINDS[role], None)
        for role, given in roles.items()
    }
    identities[roles["concentration"].metric_id] = MetricIdentity("concentration", assay.species)
    spec = ScientificSpecV2(
        schema_version=2,
        inputs=roles,
        selection=BalanceSelection(window=AllWindow(kind="all")),
        calculation=ProductivityCalculation(
            method="volumetric_productivity:v1",
            parameters=ProductivityParameters(
                variant=variant, max_bracket_gap_hours=MAX_BRACKET_GAP_HOURS
            ),
            product_matrix="broth",
        ),
    )
    result = evaluate_balance_spec(
        spec,
        inputs,
        identities,
        {},
        facts=facts,
        channels=channels,
        harvest=ResolvedEventInstant(SERIES, end),
    )
    if result.value is None:
        return Refused(str(result.reason))
    return Measured(result.value, truth[variant])
