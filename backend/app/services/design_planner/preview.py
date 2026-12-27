"""Compare new run sheets with fixed prior observations at their exact planned settings."""

from dataclasses import asdict
from decimal import Decimal, localcontext

import numpy as np
from pydantic import MISSING

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.study_levels import study_level_label
from app.schemas.design_planner import (
    PlannerEfficiency,
    PlannerMetrics,
    PlannerPreview,
    PlannerProposal,
    PlannerRequest,
)
from app.services.design_planner.certificates import efficiency
from app.services.design_planner.generate import generate
from app.services.design_planner.metrics import (
    Blocks,
    Term,
    design_matrix,
    model_terms,
    prediction_points,
    score,
)
from app.services.design_planner.mixed import mixed_proposals
from app.services.design_planner.settings import (
    allowed,
    coded_value,
    interior_levels,
    middle,
    run_sheet,
)
from app.services.design_planner.snapshot import PlanningSnapshot, Point, free_slots, invalid_design


def _coded(request: PlannerRequest, points: list[Point]) -> np.ndarray:
    return np.asarray(
        [
            [coded_value(a, v) for a, v in zip(request.factors, point, strict=True)]
            for point in points
        ]
    ).reshape(-1, len(request.factors))


def _sheets(
    request: PlannerRequest,
    snapshot: PlanningSnapshot,
    prior: np.ndarray,
    blocks: Blocks,
    terms: list[Term],
    column: int,
    grid: np.ndarray,
    center_allowed: bool,
    warnings: list[str],
) -> tuple[dict[str, list[Point]], np.ndarray]:
    axes = request.factors
    center = tuple(middle(axis) for axis in axes)

    def feasible(point: Point) -> bool:
        return all(allowed(axis, v) for axis, v in zip(axes, point, strict=True))

    original = {row.values for row in snapshot.rows}
    for point in original:
        if any(
            not Decimal(a.low) <= v <= Decimal(a.high) for a, v in zip(axes, point, strict=True)
        ):
            raise invalid_design("Include every original planned setting within the factor ranges.")
    treatments = sorted({row.values for row in snapshot.rows if not row.center})
    repeatable = [point for point in treatments if feasible(point)]
    if not all(map(feasible, original)):
        warnings.append(
            "Some original settings fall between the requested steps. They remain in the "
            "design but cannot be repeated, mirrored or repaired on this grid."
        )
    alternatives = {}
    if repeatable:
        alternatives["repeats"] = repeatable
        mirrors = [
            tuple(2 * c - v for c, v in zip(center, point, strict=True)) for point in repeatable
        ]
        if legal := [point for point in mirrors if feasible(point)]:
            alternatives["foldover"] = legal

    interiors = [
        interior_levels(axis, single_axis=len(axes) == 1)
        if request.model == "full_quadratic"
        else {}
        for axis in axes
    ]
    exact = [
        {-1.0: Decimal(axis.low), 0.0: middle(axis), 1.0: Decimal(axis.high), **levels}
        for axis, levels in zip(axes, interiors, strict=True)
    ]
    options, pool, historical = generate(
        grid,
        terms,
        column,
        request.count,
        request.centers,
        center_allowed,
        [tuple(levels) for levels in interiors],
        prior,
        blocks,
        _coded(request, treatments),
        {key: _coded(request, points) for key, points in alternatives.items()},
        followup=bool(snapshot.rows),
    )
    sheets = {
        key: [tuple(exact[i][v] for i, v in enumerate(row)) for row in rows]
        for key, rows in options.items()
    }
    for key, indices in historical.items():
        sheets[key] = [alternatives[key][i] for i in indices]
    missing = [row for row in snapshot.rows if row.missing]
    lost_centers = [row.values for row in missing if row.center]
    if any(point != center for point in lost_centers):
        warnings.append("Repair requires the original midpoint for each missing center.")
    elif len(lost_centers) > request.centers:
        warnings.append(f"Repair requires a center count of at least {len(lost_centers)}.")
    elif missing and len(missing) - len(lost_centers) != request.count - request.centers:
        warnings.append("Repair needs one non-center run per missing non-center unit.")
    elif missing and all(feasible(row.values) for row in missing):
        sheets["repair"] = [row.values for row in missing if not row.center]

    offered = sorted({point for points in sheets.values() for point in points})
    common = np.unique(np.vstack((pool, _coded(request, offered))), axis=0)
    for points in sheets.values():
        points.extend([center] * request.centers)
    return sheets, blocks.additions(design_matrix(common, terms))


def compare_designs(
    request: PlannerRequest, etag: str, snapshot: PlanningSnapshot = PlanningSnapshot()
) -> PlannerPreview:
    """Score the exact decimal settings before randomizing their execution order."""
    with localcontext() as context:
        context.prec = 80
        return _compare(request, etag, snapshot)


def _compare(request: PlannerRequest, etag: str, snapshot: PlanningSnapshot) -> PlannerPreview:
    left = free_slots(request, snapshot.existing_count)
    scale = snapshot.response_scale
    if request.analysis_scale is not MISSING:
        if snapshot.rows or snapshot.existing_count:
            raise invalid_design("Only an initial design can assume an analysis scale.")
        scale = request.analysis_scale
    if not snapshot.rows and request.count - request.centers < 2:
        raise invalid_design("Include at least two non-center runs.")
    center_allowed = all(allowed(axis, middle(axis)) for axis in request.factors)
    if request.centers and not center_allowed:
        raise invalid_design("The center cannot be stored on this grid. Adjust limits or steps.")
    contributing = sorted(
        (row.block, row.values)
        for row in snapshot.rows
        if not row.missing and (not row.pending or request.response_id is None)
    )
    prior = [point for _, point in contributing]
    if request.categorical:
        if snapshot.rows or snapshot.existing_count:
            raise invalid_design("Mixed previews require an initial design without prior data.")
        if request.model == "full_quadratic" and not center_allowed:
            raise invalid_design("Mixed quadratic layouts require storable numeric midpoints.")
        if request.model == "full_quadratic" and len(request.factors) == 1 and not request.centers:
            raise invalid_design("Reserve a center to estimate curvature on one numeric axis.")
        proposals = mixed_proposals(request, request.categorical, center_allowed)
        baseline = None
        warnings = [
            "Pointwise power assumes one prespecified comparison and independent runs.",
            "Crossed layouts omit search, efficiency, alias and prediction scores.",
        ]
        if request.categorical.pair is not None and len(request.categorical.levels) > 2:
            if len(request.term) == 2:
                warnings.append("Effects does not test this pair of slopes separately.")
            else:
                warnings.append(
                    "Effects adjusts for multiple label comparisons and may omit this pair. "
                    "This power is for the pair alone."
                )
        if any(
            loss.all_runs.rank < item.mixed.columns
            for item in proposals
            if item.mixed is not None
            for loss in item.mixed.losses
        ):
            warnings.append(
                "Effects cannot fit this model after rank loss, even if a contrast survives."
            )
        if not proposals:
            warnings.append("No complete crossed layout fits. Increase the non-center count.")
    else:
        blocks = Blocks(tuple(block for block, _ in contributing), request.block_label or "")
        proposals, baseline, warnings = _numeric_proposals(
            request, snapshot, prior, blocks, center_allowed
        )
    if scale == "log":
        warnings.append("Noise and the target change use the natural-log response scale.")
    warnings.extend(snapshot.adoption_warnings)
    ids = request.factor_ids()
    missing = {row.values for row in snapshot.rows if row.missing} - set(prior)
    return PlannerPreview(
        digest=comparison_digest(request, etag, snapshot, proposals),
        existing_count=snapshot.existing_count,
        contributing_count=len(prior),
        pending_unit_ids=[row.unit_id for row in snapshot.rows if row.pending],
        missing_unit_ids=[row.unit_id for row in snapshot.rows if row.missing],
        missing_settings=[
            {identity: study_level_label(v) for identity, v in zip(ids, point, strict=True)}
            for point in sorted(missing)
        ],
        response_scale=scale,
        prediction_block=request.block_label,
        baseline=baseline,
        remaining_capacity=left,
        proposals=proposals,
        warnings=warnings,
    )


def _numeric_proposals(
    request: PlannerRequest,
    snapshot: PlanningSnapshot,
    prior: list[Point],
    blocks: Blocks,
    center_allowed: bool,
) -> tuple[list[PlannerProposal], PlannerMetrics | None, list[str]]:
    runs = request.count - request.centers
    axes = request.factors
    interaction = request.term_indices(request.interaction_factor_ids)
    term = request.term_indices(request.term)
    terms = model_terms(len(axes), request.model, interaction)
    column = 1 + terms.index(term)
    grid = prediction_points(len(axes), request.model)
    predictions = design_matrix(grid, terms)
    x = _coded(request, prior)
    uncovered = {row.block for row in snapshot.rows} - set(blocks.prior)
    pending = {row.values for row in snapshot.rows if row.pending} - set(prior)
    original = [row.values for row in snapshot.rows if not row.center]
    warnings = [
        "Searches can miss better designs. Power assumes independent runs and the stated noise.",
    ]
    if snapshot.rows and request.response_id is not None:
        warnings.append("Only current numeric results count toward prior information.")
    elif snapshot.rows:
        warnings.append("All planned model units count, including units awaiting results.")
    if prior and blocks.phase not in blocks.prior:
        warnings.append("A new block assumes an additive shift shared by every setting.")

    alternate = None
    alternate_label = None
    if prior and not uncovered:
        if blocks.phase in blocks.prior:
            phase = next(
                f"New block {i}"
                for i in range(len(blocks.prior) + 1)
                if f"New block {i}" not in blocks.prior
            )
            alternate_label = "Separate additive block"
        else:
            phase = min(blocks.prior)
            alternate_label = f"Same block as {phase or 'the unlabeled runs'}"
        alternate = Blocks(blocks.prior, phase)

    def metrics(
        rows: np.ndarray, layout: Blocks, notes: list[str], label: str
    ) -> PlannerMetrics | None:
        assert request.effect is not MISSING
        result = score(rows, terms, column, predictions, request.noise, request.effect, layout)
        if result is None:
            notes.append(f"{label} scores withheld because the design is ill-conditioned.")
        elif result.worst_loss_full_rank is not None and result.worst_loss_estimable is None:
            notes.append(f"{label} loss estimates withheld because a refit is ill-conditioned.")
        return result

    sheets, candidates = _sheets(
        request, snapshot, x, blocks, terms, column, grid, center_allowed, warnings
    )
    proposals = []
    efficiencies: dict[tuple[Point, ...], PlannerEfficiency | None] = {}
    for key, points in sheets.items():
        treatments = original + points[:runs]
        notes = []
        stats = bounds = alternative = None
        shared = len(set(points).intersection(prior))
        if uncovered - {blocks.phase}:
            notes.append("An existing block would still have no results. Add a run to that block.")
        elif pending - set(points):
            notes.append(
                "A pending setting would still have no result. Complete or cover it first."
            )
        elif not treatments or any(
            len(set(levels)) < 2 for levels in zip(*treatments, strict=True)
        ):
            notes.append("Each numeric factor needs at least two distinct non-center values.")
        else:
            if any(
                {Decimal(axis.low), Decimal(axis.high)} - set(levels)
                for axis, levels in zip(axes, zip(*treatments, strict=True), strict=True)
            ):
                notes.append("Scores use the requested ranges. Treatments cover a narrower range.")
            rows = np.vstack((x, _coded(request, points)))
            stats = metrics(rows, blocks, notes, "Design")
            if stats is not None and stats.rank < stats.columns:
                if key == "plackett_burman" and request.model == "full_quadratic":
                    continue
                notes.append("This design cannot separate all requested model terms.")
                if request.model == "full_quadratic" and len(axes) == 1:
                    notes.append(
                        "Curvature needs three values. Reserve a center or use a finer step."
                    )
            elif stats is not None and runs:
                allocation = tuple(sorted(points))
                if allocation not in efficiencies:
                    efficiencies[allocation] = efficiency(
                        blocks.combined(design_matrix(rows, terms)),
                        candidates,
                        blocks.additions(predictions),
                        column,
                        len(prior),
                        request.centers,
                        request.model,
                    )
                bounds = efficiencies[allocation]
            if stats is not None:
                if not stats.residual_df:
                    notes.append("No residual degrees of freedom remain for estimating noise.")
                elif stats.estimable and stats.power is None:
                    notes.append("Power is unavailable at this numerical scale.")
            if prior and not shared and blocks.phase not in blocks.prior:
                notes.append("No shared setting directly checks the shift between blocks.")
            if alternate is not None:
                alternative = metrics(rows, alternate, notes, "Alternative block")
        proposals.append(
            PlannerProposal(
                key=key,
                runs=run_sheet(request, points, request.center_orders()),
                metrics=stats,
                efficiency=bounds,
                shared_settings=shared,
                alternative_phase=alternative,
                alternative_label=alternate_label if alternative else None,
                warnings=notes,
            )
        )
    if not any(item.full_rank() for item in proposals):
        warnings.append("No sheet found supports the full model. Other designs may exist.")
    baseline = metrics(x, blocks, warnings, "Baseline") if prior else None
    return proposals, baseline, warnings


def comparison_digest(
    request: PlannerRequest, etag: str, snapshot: PlanningSnapshot, proposals: list[PlannerProposal]
) -> str:
    """Bind the ordered sheets to the inputs that can be reloaded under write locks."""
    with localcontext() as context:
        context.prec = 80
        return canonical_digest(
            {
                "experiment": etag,
                "snapshot": asdict(snapshot),
                "request": request.model_dump(mode="json"),
                "proposals": [item.model_dump(mode="json") for item in proposals],
            },
            ARTIFACT_V1,
        )
