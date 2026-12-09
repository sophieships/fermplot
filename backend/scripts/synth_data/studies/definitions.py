"""The nine designed alpha studies as data.

Each study lists its factors (with the ``RunRecipe`` field a factor drives), the unit grid
with roles, replicate groups and blocks, planned values, references, responses and the
lifecycle target. ``sidecar_study()`` renders one study as its ``studies.json`` model
(``app.db.corpus.studies``), with ``recorded`` left null until generation fills it.

Calendar: ``run_start_day`` is an offset the corpus loader places on the calendar; day 0
is treated as a Monday so inoculations fall on weekdays. The loader anchors the last run
end at load time, so absolute dates shift while the spacing stays.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from app.db.corpus.manifest import AnomalyProfile
from app.db.corpus.studies import (
    AllWindow,
    ResponseDeclaration,
    StudyAnalysisPlan,
    StudyBalanceInput,
    StudyDefinition,
    StudyLifecycle,
    StudyResponse,
    StudyYieldInputs,
    StudyYieldResponse,
)
from app.db.corpus.study_design import ConditionValue, StudyReference
from scripts.synth_data.models import PathologySpec
from scripts.synth_data.studies.productivity import productivity_response

HARVEST_WINDOW = {
    "kind": "event",
    "event_kind": "final_harvest",
    "selection": "prior",
    "tolerance_rule": "event_value_tolerance_by_source:v1",
}


def weekday(day: int) -> int:
    """Move a Saturday or Sunday offset to the following Monday (day 0 is a Monday)."""
    remainder = day % 7
    return day + (7 - remainder) if remainder >= 5 else day


@dataclass(frozen=True)
class FactorSpec:
    """A designed factor and how its planned value reaches the simulator."""

    name: str
    kind: str
    levels: tuple[ConditionValue, ...]
    unit: str | None = None
    recipe_field: str | None = None
    to_recipe: Callable[[ConditionValue], Any] | None = None
    from_recorded: Callable[[Any], ConditionValue] | None = None

    def recipe_value(self, value: ConditionValue) -> Any:
        """Translate a planned level into the recipe field's value."""
        return self.to_recipe(value) if self.to_recipe is not None else value

    def recorded_value(self, value: Any) -> ConditionValue:
        """Translate an achieved recipe-field value back into factor terms."""
        return self.from_recorded(value) if self.from_recorded is not None else value


@dataclass(frozen=True)
class UnitSpec:
    """One design unit; ``executed=False`` leaves it planned with no run."""

    label: str
    sample_role: str
    planned: dict[str, ConditionValue]
    design_role: str = "unspecified"
    replicate_kind: str = "unspecified"
    replicate_group: str | None = None
    block_label: str | None = None
    note: str | None = None
    executed: bool = True
    run_start_day: int = 0
    anomaly_profile: AnomalyProfile = "normal"
    site: str | None = None
    scale_l: float | None = None
    overrides: dict[str, Any] = field(default_factory=dict)
    pathologies: tuple[PathologySpec, ...] = ()


@dataclass(frozen=True)
class StudySpec:
    """A complete designed study."""

    key: str
    code: str
    name: str
    experiment_type: str
    program: str
    site: str
    scale_l: float
    objective: str
    description: str
    factors: tuple[FactorSpec, ...]
    units: tuple[UnitSpec, ...]
    responses: tuple[ResponseDeclaration, ...]
    references: tuple[tuple[str, str], ...] = ()
    lifecycle: StudyLifecycle = field(default_factory=StudyLifecycle)
    analysis_plan: StudyAnalysisPlan | None = None
    seed_base: int = 0
    run_name_override: Callable[[UnitSpec], str] | None = None

    def run_key(self, unit: UnitSpec) -> str:
        """Corpus run key of an executed unit."""
        return f"{self.key}:{unit.label}"

    def run_name(self, unit: UnitSpec) -> str:
        """Site-convention run name such as ``ECP101-DOE08-U07``."""
        if self.run_name_override is not None:
            return self.run_name_override(unit)
        return f"{program_short(self.program)}-{self.code}-{unit.label}"

    def executed_units(self) -> list[UnitSpec]:
        """Units that bind a generated run, in position order."""
        return [unit for unit in self.units if unit.executed]


def program_short(program: str) -> str:
    """``FP-ECP-101`` becomes ``ECP101``."""
    return program.removeprefix("FP-").replace("-", "")


def _response(
    label: str,
    position: int,
    metric_code: str,
    unit: str | None,
    method: str,
    *,
    source_kind: Literal["measurements", "assay_results"] = "measurements",
    objective: str = "descriptive",
    is_primary: bool = False,
    window: dict[str, Any] | None = None,
    range_low: float | None = None,
    range_high: float | None = None,
    target_value: float | None = None,
) -> StudyResponse:
    return StudyResponse.model_validate(
        {
            "label": label,
            "position": position,
            "objective": objective,
            "is_primary": is_primary,
            "target_value": target_value,
            "range_low": range_low,
            "range_high": range_high,
            "metric_code": metric_code,
            "unit": unit,
            "dimensionless": unit is None,
            "source_kind": source_kind,
            "window": window or {"kind": "all"},
            "method": method,
            "quality": ["good"],
        }
    )


def _yield_response(
    label: str,
    position: int,
    *,
    formed: str = "product_concentration",
    formed_source: Literal["measurements", "assay_results"] = "measurements",
    consumed: str = "glucose",
    delivered: str = "glucose_delivered",
) -> StudyYieldResponse:
    return StudyYieldResponse(
        label=label,
        position=position,
        method="yield:v1",
        unit="g/g",
        window=AllWindow(),
        max_bracket_gap_hours=0.5,
        inputs=StudyYieldInputs(
            formed_concentration=StudyBalanceInput(metric_code=formed, source_kind=formed_source),
            consumed_concentration=StudyBalanceInput(
                metric_code=consumed, source_kind="assay_results"
            ),
            sampled_volume=StudyBalanceInput(
                metric_code="sampled_volume", source_kind="measurements"
            ),
            consumed_delivered=StudyBalanceInput(metric_code=delivered, source_kind="measurements"),
        ),
    )


# Block 2 of the E. coli DoE ran on a second lot of the current medium. The lot carries the
# block effect: -5.0 % titer at the centre point (F1 handoff f1-ecoli-cho.md; a lower
# inoculum moved titer only -3.6 %).
BLOCK_TWO_OVERRIDES: dict[str, Any] = {"medium": "M1-L2"}


# ---------------------------------------------------------------------------------------
# 1. E. coli induction DoE (FP-ECP-101, 2 L)
# ---------------------------------------------------------------------------------------


def _ecoli_induction_units() -> tuple[UnitSpec, ...]:
    temperatures = (25, 30, 37)
    inducers = (0.1, 0.5, 1.0)
    corners = {(25, 0.1), (25, 1.0), (37, 0.1), (37, 1.0)}
    centre = (30, 0.5)
    block_days = {"1": (0, 3, 7, 10), "2": (14, 17, 21, 24)}
    units: list[UnitSpec] = []
    position = 0
    for block, days in block_days.items():
        cells: list[tuple[int, float, str, int]] = []
        for temperature in temperatures:
            for inducer in inducers:
                cells.append((temperature, inducer, "factorial", 1))
                if (temperature, inducer) in corners:
                    cells.append((temperature, inducer, "factorial", 2))
        cells.append((*centre, "center_point", 2))
        # Four vessels per inoculation day; the centre points go in first.
        cells.sort(key=lambda cell: (cell[2] != "center_point", cell[0], cell[1], cell[3]))
        for index, (temperature, inducer, role, replicate) in enumerate(cells):
            position += 1
            label = f"U{position:02d}"
            is_centre = (temperature, inducer) == centre
            note = None
            anomaly: AnomalyProfile = "normal"
            if block == "2" and (temperature, inducer) == (37, 1.0) and replicate == 2:
                anomaly = "underperforming"
                note = (
                    "Simulated underperformance reduces specific productivity "
                    "and increases cell death. "
                    "Kept in the analysis as an "
                    "acknowledged outlier rather than re-run."
                )
            units.append(
                UnitSpec(
                    label=label,
                    sample_role="treatment",
                    design_role="center_point" if is_centre else role,
                    replicate_kind="independent",
                    replicate_group=f"T{temperature}-I{inducer:g}",
                    block_label=block,
                    planned={"Induction temperature": temperature, "IPTG": inducer},
                    note=note,
                    run_start_day=weekday(days[index // 4]),
                    anomaly_profile=anomaly,
                    overrides=dict(BLOCK_TWO_OVERRIDES) if block == "2" else {},
                )
            )
    return tuple(units)


ECOLI_INDUCTION_DOE = StudySpec(
    key="ecoli-induction-doe",
    code="DOE08",
    name="FP-101 induction temperature × IPTG DoE",
    experiment_type="process_development",
    program="FP-ECP-101",
    site="Redwood City PD",
    scale_l=2.0,
    seed_base=501_000,
    objective=(
        "Find the induction temperature and IPTG concentration that maximize FP-101 titer at "
        "harvest without acetate exceeding 2 g/L, and check whether the two interact."
    ),
    description=(
        "3 × 3 full factorial in induction temperature (25, 30, 37 C) and IPTG (0.1, 0.5, "
        "1.0 mM) on the 2 L glucose fed-batch platform, run in two blocks two weeks apart "
        f"on separate lots of medium M1, block 2 on lot {BLOCK_TWO_OVERRIDES['medium']}. "
        "Corners are duplicated and the center point is run "
        "in duplicate per block (28 runs). Feed rate, pH 7.0 and DO 30 % are held at the "
        "platform setpoints; induction planned at 14 h EFT. U28 has reduced productivity "
        "and increased cell death and stays in as an "
        "acknowledged outlier."
    ),
    factors=(
        FactorSpec(
            "Induction temperature",
            "numeric",
            (25, 30, 37),
            unit="C",
            recipe_field="production_temperature_c",
        ),
        FactorSpec("IPTG", "numeric", (0.1, 0.5, 1.0), unit="mM", recipe_field="inducer_mm"),
    ),
    units=_ecoli_induction_units(),
    analysis_plan=StudyAnalysisPlan(
        effects_model="full_quadratic",
        factor_codings={"Induction temperature": "number", "IPTG": "number"},
    ),
    responses=(
        _response(
            "Titer at harvest",
            1,
            "product_concentration",
            "g/L",
            "event_value:v1",
            source_kind="assay_results",
            window=HARVEST_WINDOW,
            objective="maximize",
            is_primary=True,
        ),
        _response(
            "Max acetate",
            2,
            "acetate_conc",
            "g/L",
            "max:v1",
            source_kind="assay_results",
            objective="within_range",
            range_low=0.0,
            range_high=2.0,
        ),
        _yield_response("Soluble protein yield on glucose", 3, formed_source="assay_results"),
        productivity_response(4, source_kind="assay_results"),
        _response("Max DCW", 5, "dry_cell_weight", "g/L", "max:v1", source_kind="assay_results"),
    ),
)


# ---------------------------------------------------------------------------------------
# 2. CHO feed strategy DoE (FP-MAB-310, 2 L)
# ---------------------------------------------------------------------------------------


def _cho_feed_units() -> tuple[UnitSpec, ...]:
    units: list[UnitSpec] = []
    cells: list[tuple[int, int, int]] = []
    for bolus in (3, 5, 7):
        for shift_day in (5, 6, 7):
            cells.append((bolus, shift_day, 1))
    cells.extend([(5, 6, 2), (5, 6, 3)])
    cells.sort(key=lambda cell: (cell[2] > 1 or cell[:2] == (5, 6), cell[0], cell[1], cell[2]))
    for index, (bolus, shift_day, _) in enumerate(cells, start=1):
        centre = (bolus, shift_day) == (5, 6)
        units.append(
            UnitSpec(
                label=f"U{index:02d}",
                sample_role="treatment",
                design_role="center_point" if centre else "factorial",
                replicate_kind="independent",
                replicate_group=f"F{bolus}-S{shift_day}",
                planned={"Daily bolus feed": bolus, "Temperature shift day": shift_day},
                # Six vessels from one seed train on Monday, the rest on Wednesday.
                run_start_day=weekday(0 if index <= 6 else 2),
            )
        )
    return tuple(units)


CHO_FEED_DOE = StudySpec(
    key="cho-feed-strategy-doe",
    code="DOE09",
    name="FP-310 bolus feed × temperature-shift DoE",
    experiment_type="process_development",
    program="FP-MAB-310",
    site="Redwood City PD",
    scale_l=2.0,
    seed_base=502_000,
    objective=(
        "Choose the daily bolus feed and the day of the 36.5→33 C shift that maximize "
        "day-14 titer while keeping lactate in check and final viability above 70 %."
    ),
    description=(
        "3 × 3 factorial in daily bolus feed (3, 5, 7 % of feed-start volume per day) and the "
        "temperature-shift day (5, 6, 7) for the FP-310 CHO-K1 fed-batch, with the center "
        "point in triplicate (11 runs, 14 days). Nutrients start on day 3; separate glucose "
        "shots trim concentration three times daily. All vessels came from one seed train "
        "inoculated across two days."
    ),
    factors=(
        FactorSpec(
            "Daily bolus feed",
            "numeric",
            (3, 5, 7),
            unit="%",
            recipe_field="feed_bolus_percent_per_day",
        ),
        FactorSpec(
            "Temperature shift day",
            "numeric",
            (5, 6, 7),
            recipe_field="temperature_shift_h",
            to_recipe=lambda day: float(day) * 24.0,
            from_recorded=lambda hours: round(float(hours) / 24.0, 2),
        ),
    ),
    units=_cho_feed_units(),
    responses=(
        _response(
            "Titer at harvest",
            1,
            "product_concentration",
            "g/L",
            "event_value:v1",
            window=HARVEST_WINDOW,
            objective="maximize",
            is_primary=True,
        ),
        # Whole-run window: the lactate peak sits at the temperature shift, and phase windows
        # resolve only for acquisitions with an absolute time origin, which elapsed-hours
        # corpus CSVs do not carry.
        _response(
            "Max lactate",
            2,
            "lactate_conc",
            "g/L",
            "max:v1",
            source_kind="assay_results",
            objective="minimize",
        ),
        _yield_response("Antibody yield on glucose", 3),
        productivity_response(4),
        _response("Peak VCD", 5, "viable_cell_density", "10^6 cells/mL", "max:v1"),
        _response(
            "Final viability",
            6,
            "viability_percent",
            "%",
            "last:v1",
            objective="within_range",
            range_low=70.0,
            range_high=100.0,
        ),
    ),
)
CHO_FEED_CONSTANTS = {"temperature_c": 36.5, "production_temperature_c": 33.0}


# ---------------------------------------------------------------------------------------
# 3. Pichia methanol setpoint optimisation (FP-KOM-510, 2 L)
# ---------------------------------------------------------------------------------------


def _pichia_units() -> tuple[UnitSpec, ...]:
    units: list[UnitSpec] = []
    position = 0
    for week in range(3):
        for setpoint in (0.5, 1.5, 3.0, 5.0):
            position += 1
            units.append(
                UnitSpec(
                    label=f"U{position:02d}",
                    sample_role="treatment",
                    design_role="factorial",
                    replicate_kind="independent",
                    replicate_group=f"MeOH-{setpoint:g}",
                    planned={"Methanol setpoint": setpoint},
                    block_label=f"Week {week + 1}",
                    run_start_day=weekday(week * 7),
                )
            )
    return tuple(units)


PICHIA_METHANOL = StudySpec(
    key="pichia-methanol-setpoint",
    code="OPT03",
    name="FP-510 methanol setpoint optimization",
    experiment_type="optimization",
    program="FP-KOM-510",
    site="Redwood City PD",
    scale_l=2.0,
    seed_base=503_000,
    objective=(
        "Pick the induction-phase methanol control setpoint that maximizes secreted FP-510 "
        "at harvest without the methanol excursions above 4 g/L seen in the history."
    ),
    description=(
        "Four methanol setpoints (0.5, 1.5, 3.0, 5.0 g/L) in three biological replicates, "
        "one full set per week across three weeks on the 2 L glycerol batch / methanol "
        "fed-batch platform (12 runs, 120 h). The 2 g/L reference run from last year's "
        "history is attached for comparison but is not part of the design."
    ),
    factors=(
        FactorSpec(
            "Methanol setpoint",
            "numeric",
            (0.5, 1.5, 3.0, 5.0),
            unit="g/L",
            recipe_field="methanol_setpoint_g_l",
        ),
    ),
    units=_pichia_units(),
    analysis_plan=StudyAnalysisPlan(
        effects_model="full_quadratic",
        factor_codings={"Methanol setpoint": "number"},
        candidate_upper_limit_response="Max methanol",
    ),
    references=(("history:KOM510-0003", "History reference, 2 g/L methanol"),),
    responses=(
        _response(
            "Product at harvest",
            1,
            "product_concentration",
            "g/L",
            "event_value:v1",
            window=HARVEST_WINDOW,
            objective="maximize",
            is_primary=True,
        ),
        _response(
            "Max methanol",
            2,
            "methanol_conc",
            "g/L",
            "max:v1",
            source_kind="assay_results",
            objective="within_range",
            range_low=0.0,
            range_high=4.0,
        ),
        _yield_response(
            "Secreted protein yield on methanol",
            3,
            consumed="methanol_conc",
            delivered="methanol_delivered",
        ),
        productivity_response(4),
        _response("Max DCW", 5, "dry_cell_weight", "g/L", "max:v1"),
    ),
)


# ---------------------------------------------------------------------------------------
# 4. Yeast clone comparison (FP-YEA-610, 2 L)
# ---------------------------------------------------------------------------------------

YEAST_CLONES = ("A", "B", "C", "D", "E", "F")


def _yeast_units() -> tuple[UnitSpec, ...]:
    units: list[UnitSpec] = []
    days = (0, 3, 7, 10)
    position = 0
    for _ in range(3):
        for clone in ("parent", *YEAST_CLONES):
            position += 1
            is_parent = clone == "parent"
            units.append(
                UnitSpec(
                    label=f"U{position:02d}",
                    sample_role="control" if is_parent else "treatment",
                    design_role="factorial",
                    replicate_kind="independent",
                    replicate_group="parent" if is_parent else f"clone-{clone}",
                    planned={"Clone": clone},
                    # Six vessels per inoculation day, one replicate set per two days.
                    run_start_day=weekday(days[(position - 1) // 6]),
                )
            )
    return tuple(units)


YEAST_CLONES_STUDY = StudySpec(
    key="yeast-clone-comparison",
    code="CMP02",
    name="FP-610 clone comparison, round 2",
    experiment_type="comparison",
    program="FP-YEA-610",
    site="Redwood City PD",
    scale_l=2.0,
    seed_base=504_000,
    objective=(
        "Rank six engineered S. cerevisiae clones against the parent strain on final ethanol "
        "and glycerol by-product under the standard 48 h aerobic fed-batch."
    ),
    description=(
        "Clones A–F and the parent strain in three biological replicates each (21 runs), "
        "with the parent as the control. Same medium lot, same inoculum protocol, six "
        "vessels per inoculation day over two weeks. Ethanol and glycerol are read from "
        "the offline HPLC series at harvest."
    ),
    factors=(FactorSpec("Clone", "categorical", ("parent", *YEAST_CLONES), recipe_field="clone"),),
    units=_yeast_units(),
    responses=(
        _response(
            "Final ethanol",
            1,
            "ethanol_conc",
            "g/L",
            "last:v1",
            source_kind="assay_results",
            objective="maximize",
            is_primary=True,
        ),
        _response(
            "Final glycerol",
            2,
            "glycerol_conc",
            "g/L",
            "last:v1",
            source_kind="assay_results",
            objective="minimize",
        ),
        _yield_response(
            "Ethanol yield on glucose", 3, formed="ethanol_conc", formed_source="assay_results"
        ),
        productivity_response(4, "ethanol_conc", source_kind="assay_results"),
        _response("Max DCW", 5, "dry_cell_weight", "g/L", "max:v1"),
    ),
)


# ---------------------------------------------------------------------------------------
# 5. Bacillus medium × pH (FP-BAC-720, 15 L)
# ---------------------------------------------------------------------------------------


def _bacillus_units() -> tuple[UnitSpec, ...]:
    units: list[UnitSpec] = []
    position = 0
    # Two 15 L vessels; one pair per week.
    for week, medium in enumerate(("M1", "M2", "M3")):
        for ph in (6.8, 7.2):
            position += 1
            units.append(
                UnitSpec(
                    label=f"U{position:02d}",
                    sample_role="treatment",
                    design_role="factorial",
                    replicate_kind="independent",
                    replicate_group=f"{medium}-pH{ph:g}",
                    planned={"Medium": medium, "pH setpoint": ph},
                    run_start_day=weekday(week * 7),
                )
            )
    units.append(
        UnitSpec(
            label="U07",
            sample_role="control",
            design_role="unspecified",
            replicate_kind="independent",
            replicate_group="current-process",
            planned={"Medium": "M1", "pH setpoint": 7.2},
            note="Current process (M1, pH 7.2) run as the control in week 4.",
            run_start_day=weekday(21),
        )
    )
    units.append(
        UnitSpec(
            label="U08",
            sample_role="blank",
            design_role="unspecified",
            replicate_kind="unspecified",
            planned={"Medium": "M2", "pH setpoint": 7.2},
            note=(
                "Uninoculated M2 medium blank for the protease assay background. Planned for "
                "week 4 in the second vessel; not executed because the vessel went to the "
                "FP-710 campaign."
            ),
            executed=False,
            run_start_day=weekday(21),
        )
    )
    return tuple(units)


BACILLUS_MEDIUM_PH = StudySpec(
    key="bacillus-medium-ph",
    code="DOE04",
    name="FP-720 medium × pH at 15 L",
    experiment_type="process_development",
    program="FP-BAC-720",
    site="Basel Pilot",
    scale_l=15.0,
    seed_base=505_000,
    objective=(
        "Test whether medium M2 or M3 improves FP-720 protease activity over the current M1 "
        "process at 15 L, and whether pH 6.8 reduces the late protease loss seen at 7.2."
    ),
    description=(
        "Medium (M1, M2, M3) × pH setpoint (6.8, 7.2) full factorial at 15 L, one pair of "
        "vessels per week for three weeks, then the current process (M1, pH 7.2) as a "
        "control in week 4. An uninoculated M2 assay blank was planned for the same week "
        "but never executed. Protease activity is the primary response; titer at harvest "
        "is recorded for the mass balance."
    ),
    factors=(
        FactorSpec("Medium", "categorical", ("M1", "M2", "M3"), recipe_field="medium"),
        FactorSpec("pH setpoint", "numeric", (6.8, 7.2), recipe_field="ph_setpoint"),
    ),
    units=_bacillus_units(),
    responses=(
        _response(
            "Max protease activity",
            1,
            "protease_activity",
            "AU/mL",
            "max:v1",
            source_kind="assay_results",
            objective="maximize",
            is_primary=True,
        ),
        _response(
            "Titer at harvest",
            2,
            "product_concentration",
            "g/L",
            "event_value:v1",
            window=HARVEST_WINDOW,
        ),
        _yield_response("Secreted protein yield on glucose", 3),
        productivity_response(4),
    ),
)


# ---------------------------------------------------------------------------------------
# 6. E. coli scale-up ladder (FP-ECP-101)
# ---------------------------------------------------------------------------------------

SCALE_SITES = {
    2.0: "Redwood City PD",
    15.0: "Redwood City PD",
    250.0: "Basel Pilot",
    2000.0: "Durham GMP",
}


def _scale_up_units() -> tuple[UnitSpec, ...]:
    units: list[UnitSpec] = []
    starts = {2.0: 0, 15.0: 14, 250.0: 35, 2000.0: 70}
    position = 0
    for scale, start in starts.items():
        for replicate in range(2):
            position += 1
            units.append(
                UnitSpec(
                    label=f"U{position:02d}",
                    sample_role="treatment",
                    design_role="factorial",
                    replicate_kind="independent",
                    replicate_group=f"{scale:g}L",
                    planned={"Vessel capacity": scale},
                    run_start_day=weekday(start + replicate * 3),
                    site=SCALE_SITES[scale],
                    scale_l=scale,
                )
            )
    return tuple(units)


ECOLI_SCALE_UP = StudySpec(
    key="ecoli-scale-up-ladder",
    code="SCL01",
    name="FP-101 scale-up ladder 2 L → 2,000 L",
    experiment_type="characterization",
    program="FP-ECP-101",
    site="Redwood City PD",
    scale_l=2.0,
    seed_base=506_000,
    objective=(
        "Show that the FP-101 fed-batch keeps its titer and oxygen-transfer margin from the "
        "2 L development scale through 15 L, 250 L and the 2,000 L GMP vessel."
    ),
    description=(
        "Two runs at each of 2, 15, 250 and 2,000 L (8 runs) with the frozen induction "
        "recipe (30 C, 0.5 mM IPTG). 2 L and 15 L at Redwood City PD, 250 L at Basel "
        "Pilot, 2,000 L at Durham GMP. Compare the derived OUR traces alongside the minimum "
        "DO at each scale. DO must stay above 20 %."
    ),
    factors=(
        FactorSpec(
            "Vessel capacity",
            "numeric",
            (2, 15, 250, 2000),
            unit="L",
            recipe_field="scale_l",
            to_recipe=float,
        ),
    ),
    units=_scale_up_units(),
    responses=(
        _response(
            "Titer at harvest",
            1,
            "product_concentration",
            "g/L",
            "event_value:v1",
            window=HARVEST_WINDOW,
            objective="maximize",
            is_primary=True,
            source_kind="assay_results",
        ),
        _response(
            "Min DO",
            2,
            "do",
            "%",
            "min:v1",
            objective="within_range",
            range_low=20.0,
            range_high=100.0,
        ),
        _yield_response("Soluble protein yield on glucose", 3, formed_source="assay_results"),
        productivity_response(4, source_kind="assay_results"),
    ),
)
SCALE_UP_CONSTANTS = {"production_temperature_c": 30.0, "inducer_mm": 0.5}


# ---------------------------------------------------------------------------------------
# 7. CHO manufacturing campaign (FP-MAB-411, 2,000 L)
# ---------------------------------------------------------------------------------------

CAMPAIGN_LOTS = ("ML-2501", "ML-2502", "ML-2503", "ML-2504")


def _campaign_units() -> tuple[UnitSpec, ...]:
    units: list[UnitSpec] = []
    for index in range(24):
        batch = index + 1
        note = None
        anomaly: AnomalyProfile = "normal"
        pathologies: tuple[PathologySpec, ...] = ()
        if batch == 17:
            anomaly = "process_development"
            note = (
                "The temperature shift ran 24 hours late. From 168 h, the recorded pH "
                "reads 0.065 units high; this measurement fault does not drive the controller."
            )
            pathologies = (
                PathologySpec(
                    kind="offset", metric="pH", start_h=168.0, duration_h=144.0, magnitude=0.065
                ),
            )
        elif batch == 21:
            anomaly = "underperforming"
            note = (
                "B21 produced less product and lost viability faster than the campaign "
                "baseline. Reduced productivity and greater death sensitivity define this scenario."
            )
        units.append(
            UnitSpec(
                label=f"B{batch:02d}",
                sample_role="treatment",
                design_role="unspecified",
                replicate_kind="unspecified",
                replicate_group=None,
                planned={"Medium lot": CAMPAIGN_LOTS[index // 6]},
                note=note,
                run_start_day=weekday(index * 15),
                anomaly_profile=anomaly,
                pathologies=pathologies,
            )
        )
    return tuple(units)


CHO_CAMPAIGN = StudySpec(
    key="cho-manufacturing-campaign",
    code="CAMP26",
    name="FP-411 2,000 L manufacturing campaign 2026",
    experiment_type="characterization",
    program="FP-MAB-411",
    site="Durham GMP",
    scale_l=2000.0,
    seed_base=507_000,
    objective=(
        "Document the 24-batch FP-411 campaign at 2,000 L against the titer and viability "
        "control limits, and record every batch that ran outside them."
    ),
    description=(
        "Twenty-four 13-day fed-batches inoculated roughly every two weeks over twelve months "
        "at Durham GMP, using four medium lots of six batches each. Lot assignments are "
        "recorded, while the model uses the same M1 medium properties throughout. B17's "
        "temperature shift ran a day late and its recorded pH reads high from 168 h. B21 "
        "has reduced productivity and increased death sensitivity; both stay in the record. "
        "Titer at harvest is judged against the 3.0–6.0 g/L release window and "
        "final viability against the 70 % floor."
    ),
    factors=(FactorSpec("Medium lot", "categorical", CAMPAIGN_LOTS),),
    units=_campaign_units(),
    responses=(
        _response(
            "Titer at harvest",
            1,
            "product_concentration",
            "g/L",
            "event_value:v1",
            window=HARVEST_WINDOW,
            objective="within_range",
            is_primary=True,
            range_low=3.0,
            range_high=6.0,
        ),
        _response(
            "Final viability",
            2,
            "viability_percent",
            "%",
            "last:v1",
            objective="within_range",
            range_low=70.0,
            range_high=100.0,
        ),
        _yield_response("Antibody yield on glucose", 3),
        productivity_response(4),
        _response("Peak VCD", 5, "viable_cell_density", "10^6 cells/mL", "max:v1"),
    ),
    lifecycle=StudyLifecycle(
        status="completed",
        conclusion=(
            "Observed endpoint evaluation is pending corpus generation. Medium-lot labels "
            "are assigned metadata; this simulation does not estimate a biological lot effect."
        ),
    ),
)


# ---------------------------------------------------------------------------------------
# 8. Penicillin golden-batch characterisation (FP-PEN-810, 250 L)
# ---------------------------------------------------------------------------------------


def _penicillin_units() -> tuple[UnitSpec, ...]:
    return tuple(
        UnitSpec(
            label=f"R{index:02d}",
            sample_role="treatment",
            design_role="unspecified",
            replicate_kind="independent",
            replicate_group="platform",
            planned={},
            # Two 250 L vessels; a pair every three weeks around the 9-day cycle.
            run_start_day=weekday(((index - 1) // 2) * 21 + ((index - 1) % 2)),
        )
        for index in range(1, 7)
    )


PENICILLIN_GOLDEN = StudySpec(
    key="penicillin-golden-batch",
    code="GB01",
    name="FP-810 golden-batch characterisation at 250 L",
    experiment_type="characterization",
    program="FP-PEN-810",
    site="Basel Pilot",
    scale_l=250.0,
    # 508_060 rather than 508_000: the six seeds 508_001-508_006 happen to draw a 3 % CV
    # (F1 handoff f1-penicillium.md); 508_061-508_066 give 7.6 %, inside the 5-8 % band.
    seed_base=508_060,
    objective=(
        "Establish the FP-810 penicillin and broth-viscosity operating band at 250 L from six "
        "platform runs against the declared golden batch."
    ),
    description=(
        "Six 220 h lactose fed-batches with the frozen platform recipe, two vessels every "
        "three weeks. The 2025 golden batch is attached as the reference. Penicillin at "
        "harvest must land in the declared 18–30 g/L band and broth viscosity must stay "
        "below 400 cP so the 2,000 L transfer keeps its oxygen margin."
    ),
    factors=(),
    units=_penicillin_units(),
    references=(("history:PEN810-0002", "Golden batch GB-2025-02"),),
    responses=(
        _response(
            "Penicillin at harvest",
            1,
            "penicillin_conc",
            "g/L",
            "event_value:v1",
            window=HARVEST_WINDOW,
            objective="within_range",
            is_primary=True,
            range_low=18.0,
            range_high=30.0,
        ),
        _response(
            "Max broth viscosity",
            2,
            "broth_viscosity",
            "cP",
            "max:v1",
            source_kind="assay_results",
            objective="within_range",
            range_low=0.0,
            range_high=400.0,
        ),
        _yield_response("Penicillin yield on glucose", 3, formed="penicillin_conc"),
        productivity_response(4, "penicillin_conc"),
    ),
)


# ---------------------------------------------------------------------------------------
# 9. Sensor and range challenge fixtures (existing QA pathology runs, unchanged)
# ---------------------------------------------------------------------------------------

QA_FIXTURES = (
    ("clean", 1001),
    ("do_probe_spike", 1002),
    ("ph_probe_flatline", 1003),
    ("temp_warmup", 1004),
    ("negative_glucose", 1005),
    ("range_excursion", 1006),
    ("dropout", 1007),
)


def _qa_units() -> tuple[UnitSpec, ...]:
    return tuple(
        UnitSpec(
            label=f"U{index + 1:02d}",
            sample_role="treatment",
            design_role="unspecified",
            replicate_kind="unspecified",
            planned={"Scenario": name},
            run_start_day=weekday(index * 2),
            overrides={"seed": seed},
        )
        for index, (name, seed) in enumerate(QA_FIXTURES)
    )


QA_FIXTURE_STUDY = StudySpec(
    key="qa-fixtures",
    code="QA",
    name="Sensor and range challenge fixtures",
    experiment_type="characterization",
    program="Synthetic QA",
    site="Redwood City PD",
    scale_l=2.0,
    seed_base=0,
    objective=(
        "Keep the seven sensor-pathology fixtures (probe spike, flatline, warm-up, impossible "
        "value, range excursion, dropout, and a clean control) in one place for exercising "
        "the quality rules."
    ),
    description=(
        "The unchanged v2 quality-rule test suite: one clean E. coli glucose run and six "
        "runs with a single deliberate sensor pathology each. Software fixtures, not "
        "biological replicates."
    ),
    factors=(FactorSpec("Scenario", "categorical", tuple(name for name, _ in QA_FIXTURES)),),
    units=_qa_units(),
    responses=(
        _response(
            "Last glucose",
            1,
            "glucose",
            "g/L",
            "last:v1",
            source_kind="assay_results",
            is_primary=True,
        ),
        _response("Max temperature", 2, "temperature", "C", "max:v1"),
        _response("Min DO", 3, "do", "%", "min:v1"),
        productivity_response(4, source_kind="assay_results"),
    ),
    run_name_override=lambda unit: f"QA-{unit.label}",
)


# Studies are authored in this order and the experiments list shows the newest first, so
# the fixtures go first to be listed last.
STUDIES: tuple[StudySpec, ...] = (
    QA_FIXTURE_STUDY,
    ECOLI_INDUCTION_DOE,
    CHO_FEED_DOE,
    PICHIA_METHANOL,
    YEAST_CLONES_STUDY,
    BACILLUS_MEDIUM_PH,
    ECOLI_SCALE_UP,
    CHO_CAMPAIGN,
    PENICILLIN_GOLDEN,
)

# Day offset at which each study's own day 0 sits on the corpus calendar. The fixtures come
# before the history so the runs list, newest start first, ends with them.
STUDY_START_DAY = {
    "qa-fixtures": 0,
    "penicillin-golden-batch": 380,
    "cho-manufacturing-campaign": 350,
    "pichia-methanol-setpoint": 420,
    "yeast-clone-comparison": 448,
    "bacillus-medium-ph": 469,
    "ecoli-scale-up-ladder": 476,
    "ecoli-induction-doe": 518,
    "cho-feed-strategy-doe": 560,
}

# Recipe fields every executed unit of a study sets besides its factors.
STUDY_CONSTANTS: dict[str, dict[str, Any]] = {
    CHO_FEED_DOE.key: CHO_FEED_CONSTANTS,
    ECOLI_SCALE_UP.key: SCALE_UP_CONSTANTS,
}


def sidecar_study(spec: StudySpec) -> StudyDefinition:
    """Render one study spec as its sidecar model."""
    return StudyDefinition.model_validate(
        dict(
            key=spec.key,
            name=spec.name,
            experiment_type=spec.experiment_type,
            program=spec.program,
            objective=spec.objective,
            description=spec.description,
            factors=[
                dict(
                    name=factor.name,
                    kind=factor.kind,
                    unit=factor.unit,
                    dimensionless=factor.unit is None,
                    position=position,
                    levels=list(factor.levels),
                )
                for position, factor in enumerate(spec.factors, start=1)
            ],
            units=[
                dict(
                    label=unit.label,
                    position=position,
                    corpus_run_key=spec.run_key(unit) if unit.executed else None,
                    sample_role=unit.sample_role,
                    design_role=unit.design_role,
                    replicate_kind=unit.replicate_kind,
                    replicate_group=unit.replicate_group,
                    block_label=unit.block_label,
                    note=unit.note,
                    planned=dict(unit.planned),
                    recorded=None,
                )
                for position, unit in enumerate(spec.units, start=1)
            ],
            references=[
                StudyReference(corpus_run_key=key, label=label, position=position)
                for position, (key, label) in enumerate(spec.references, start=1)
            ],
            responses=list(spec.responses),
            lifecycle=spec.lifecycle,
            analysis_plan=spec.analysis_plan,
        )
    )
