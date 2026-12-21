"""Compare initial designs using the exact planned factor values of each run sheet."""

from decimal import Decimal, localcontext

import numpy as np

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.kernel.refusals import Refusal, RefusalKind
from app.schemas.design_planner import PlannerPreview, PlannerProposal, PlannerRequest
from app.services.design_planner.certificates import efficiency
from app.services.design_planner.generate import generate
from app.services.design_planner.metrics import design_matrix, model_terms, prediction_points, score
from app.services.design_planner.mixed import mixed_proposals
from app.services.design_planner.settings import (
    allowed,
    coded_value,
    interior_levels,
    middle,
    run_sheet,
)


def invalid_design(message: str) -> Refusal:
    return Refusal(RefusalKind.INVALID, "invalid_experiment_design", message=message)


def compare_designs(request: PlannerRequest, etag: str) -> PlannerPreview:
    """Score the exact decimal settings before randomizing their execution order."""
    with localcontext() as context:
        context.prec = 80
        return _compare(request, etag)


def _compare(request: PlannerRequest, etag: str) -> PlannerPreview:
    left = request.capacity - request.count - request.reserve
    if left < 0:
        raise invalid_design(f"Add {-left} slots or reduce the proposed runs or reserve.")
    if request.count - request.centers < 2:
        raise invalid_design("Include at least two non-center runs.")
    center_allowed = all(allowed(axis, middle(axis)) for axis in request.factors)
    if request.centers and not center_allowed:
        raise invalid_design("The center cannot be stored on this grid. Adjust limits or steps.")
    if request.categorical:
        if request.model == "full_quadratic" and not center_allowed:
            raise invalid_design("Mixed quadratic layouts require storable numeric midpoints.")
        if request.model == "full_quadratic" and len(request.factors) == 1 and not request.centers:
            raise invalid_design("Reserve a center to estimate curvature on one numeric axis.")
        proposals = mixed_proposals(request, request.categorical, center_allowed)
        warnings = [
            "Pointwise power assumes one prespecified comparison and independent runs.",
            "Crossed layouts omit search, efficiency, alias and prediction scores.",
        ]
        if not proposals:
            warnings.append("No complete crossed layout fits. Increase the non-center count.")
    else:
        proposals = _numeric_proposals(request, center_allowed)
        warnings = [
            "Searches can miss better designs. Power assumes independent runs and the stated noise."
        ]
        if not any(
            item.metrics and item.metrics.rank == item.metrics.columns for item in proposals
        ):
            warnings.append("No sheet found supports the full model. Other designs may exist.")
    digest = canonical_digest(
        {
            "experiment": etag,
            "request": request.model_dump(mode="json"),
            "proposals": [item.model_dump(mode="json") for item in proposals],
        },
        ARTIFACT_V1,
    )
    return PlannerPreview(
        digest=digest,
        remaining_capacity=left,
        proposals=proposals,
        warnings=warnings,
    )


def _numeric_proposals(request: PlannerRequest, center_allowed: bool) -> list[PlannerProposal]:
    axes = request.factors
    interaction = request.term_indices(request.interaction_factor_ids)
    term = request.term_indices(request.term)
    terms = model_terms(len(axes), request.model, interaction)
    column = 1 + terms.index(term)
    interiors = [
        interior_levels(axis, single_axis=len(axes) == 1)
        if request.model == "full_quadratic"
        else {}
        for axis in axes
    ]
    exact = []
    for axis, levels in zip(axes, interiors, strict=True):
        values = {-1.0: Decimal(axis.low), 1.0: Decimal(axis.high), **levels}
        if center_allowed:
            values[0.0] = middle(axis)
        exact.append(values)
    grid = prediction_points(len(axes), request.model)
    options, pool, predictions = generate(
        grid,
        terms,
        column,
        request.count,
        request.centers,
        center_allowed,
        [tuple(levels) for levels in interiors],
    )
    candidates = design_matrix(pool, terms)
    proposals = []
    for key, rows in options.items():
        points = [tuple(exact[i][value] for i, value in enumerate(row)) for row in rows]
        treatments = points[: request.count - request.centers]
        notes = []
        metrics = bounds = None
        if any(len(set(levels)) < 2 for levels in zip(*treatments, strict=True)):
            notes.append("Each numeric factor needs at least two distinct non-center values.")
        else:
            if any(
                {Decimal(axis.low), Decimal(axis.high)} - set(levels)
                for axis, levels in zip(axes, zip(*points, strict=True), strict=True)
            ):
                notes.append(
                    "Scores use the requested ranges. The proposed runs cover a narrower range."
                )
            rows = np.asarray(
                [[coded_value(a, v) for a, v in zip(axes, point, strict=True)] for point in points]
            )
            metrics = score(rows, terms, column, predictions, request.noise, request.effect)
            if metrics.rank < metrics.columns:
                if key == "plackett_burman" and request.model == "full_quadratic":
                    continue
                notes.append("This design cannot separate all requested model terms.")
                if request.model == "full_quadratic" and len(axes) == 1:
                    notes.append(
                        "Curvature needs three values. Reserve a center or use a finer step."
                    )
            else:
                bounds = efficiency(
                    design_matrix(rows, terms),
                    candidates,
                    predictions,
                    column,
                    request.centers,
                    request.model,
                )
            if not metrics.residual_df:
                notes.append("No residual degrees of freedom remain for estimating noise.")
            elif metrics.estimable and metrics.power is None:
                notes.append("Power is unavailable at this numerical scale.")
        proposals.append(
            PlannerProposal(
                key=key,
                runs=run_sheet(request, points),
                metrics=metrics,
                efficiency=bounds,
                warnings=notes,
            )
        )
    return proposals
