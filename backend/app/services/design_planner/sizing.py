"""Bounded count sweep over replicated standard layouts for independent runs."""

from dataclasses import asdict
from decimal import Decimal, localcontext
from math import isfinite, sqrt
from typing import NamedTuple

import numpy as np

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.schemas.design_sizing import (
    Contrast,
    CountRange,
    CountStatus,
    LossPolicy,
    LossStatus,
    SizedDesign,
    SizingFamily,
    SizingMetric,
    SizingRead,
    SizingRequest,
    SizingResult,
    SizingSelection,
    SizingSummary,
)
from app.services.design_planner.generate import standard_designs, worst_variance
from app.services.design_planner.metrics import (
    Precision,
    Term,
    design_matrix,
    model_terms,
    prediction_points,
)
from app.services.design_planner.settings import allowed, middle, run_sheet
from app.services.design_planner.sizing_probability import probabilities, scenarios
from app.services.design_planner.snapshot import PlanningSnapshot

COUNT_LIMIT = 128


class _Layout(NamedTuple):
    spec: SizingFamily
    base: np.ndarray

    def rows(self, count: int) -> np.ndarray:
        if self.spec.allocation == "balanced":
            return np.resize(self.base, (count, self.base.shape[1]))
        return np.pad(self.base, ((0, count - len(self.base)), (0, 0)))


def _layouts(request: SizingRequest, terms: list[Term]) -> list[_Layout]:
    factors = len(request.factors)
    corners = prediction_points(factors, "main_effects")[:-1]
    layouts = []

    def add(family: str, base: np.ndarray) -> None:
        spec = SizingFamily(family=family, base_count=len(base), allocation="balanced")
        layouts.append(_Layout(spec, base))
        if request.model == "full_quadratic":
            layouts.append(_Layout(spec.model_copy(update={"allocation": "extra_centers"}), base))

    if request.model != "full_quadratic":
        if len(corners) <= COUNT_LIMIT:
            add("full_factorial", corners)
        for size in range(4, min(21, len(corners)), 4):
            screen = standard_designs(corners, size, 0, False).get("plackett_burman")
            if (
                screen is not None
                and Precision(design_matrix(screen, terms)).rank == len(terms) + 1
            ):
                add("plackett_burman", screen)
                break
        return layouts

    if not all(allowed(axis, middle(axis)) for axis in request.factors):
        return []
    center = np.zeros((1, factors))
    if factors == 1:
        add("three_level", np.vstack((corners, center)))
    else:
        size = len(corners) + 2 * factors
        add("face_centered_ccd", standard_designs(corners, size, 0, True)["face_centered_ccd"])
        if factors == 3:
            edges = standard_designs(corners, 12, 1, True)["box_behnken"]
            add("box_behnken", np.vstack((edges, center)))
    return layouts


class _Assessment(NamedTuple):
    layout: SizingFamily
    rows: np.ndarray
    df: int
    loss_status: LossStatus
    metrics: list[SizingMetric]

    def sheet(self, request: SizingRequest) -> SizedDesign:
        axes = [(Decimal(a.low), middle(a), Decimal(a.high)) for a in request.factors]
        points = [
            tuple(axis[int(code) + 1] for axis, code in zip(axes, row, strict=True))
            for row in self.rows
        ]
        count = len(self.rows)
        pure_error = count - len(set(points))
        return SizedDesign(
            count=count,
            remaining_capacity=request.capacity - request.reserve - count,
            layout=self.layout,
            runs=run_sheet(
                request, points, {i for i, row in enumerate(self.rows, 1) if not row.any()}
            ),
            residual_df=self.df,
            pure_error_df=pure_error,
            lack_of_fit_df=self.df - pure_error,
            loss_status=self.loss_status,
            metrics=self.metrics,
        )


def _assess(
    read: SizingRead, layout: _Layout, count: int, terms: list[Term], column: int
) -> _Assessment:
    rows = layout.rows(count)
    matrix = design_matrix(rows, terms)
    fit = Precision(matrix)
    variance = float(fit.weights[column] @ fit.weights[column])
    scale = [item.sd * read.coefficient_multiplier for item in read.scenarios]
    errors = [s * sqrt(variance) for s in scale]
    intact = probabilities(read.inputs, fit.df, errors)
    worst = worst_variance(
        matrix,
        fit.fitted_space,
        fit.normalized_weights,
        fit.scales,
        column,
        existing=0,
        cutoff=fit.cutoff,
    )
    loss_status: LossStatus = "estimable"
    loss_errors: list[float | None] = [None] * len(errors)
    loss: list[float | None] = [None] * len(errors)
    if not isfinite(worst):
        loss_status = "rank_loss"
    elif fit.df == 1:
        loss_status = "no_residual_df"
    else:
        retained = [s * sqrt(worst) for s in scale]
        loss = probabilities(read.inputs, fit.df - 1, retained)
        loss_errors = list(retained)
    metrics = [
        SizingMetric(
            standard_error=se,
            probability=p,
            worst_loss_standard_error=lost_se,
            worst_loss_probability=lost_p,
        )
        for se, p, lost_se, lost_p in zip(errors, intact, loss_errors, loss, strict=True)
    ]
    return _Assessment(layout.spec, rows, fit.df, loss_status, metrics)


def _verdict(sheet: _Assessment | SizedDesign, target: float, protect: bool) -> CountStatus:
    if protect and sheet.loss_status == "rank_loss":
        return "rank_loss"
    values = [item.probability for item in sheet.metrics]
    if protect:
        values.extend(item.worst_loss_probability for item in sheet.metrics)
    if any(value is not None and value < target - 1e-10 for value in values):
        return "below_target"
    if any(value is None or value <= target + 1e-10 for value in values):
        return "unresolved"
    return "qualified"


def _record(result: SizingResult, count: int, status: CountStatus) -> None:
    if result.ranges and result.ranges[-1].status == status:
        result.ranges[-1].last = count
    else:
        result.ranges.append(CountRange(first=count, last=count, status=status))


def _check_count(
    read: SizingRead,
    result: SizingResult,
    count: int,
    columns: int,
    sheets: list[_Assessment],
    protect: bool,
) -> None:
    request = read.inputs
    status: CountStatus
    if count <= columns + int(protect):
        status = "insufficient_df"
    elif not read.layouts and request.model == "full_quadratic":
        two_levels = any(
            Decimal(a.high) - Decimal(a.low) == Decimal(a.step or "1e-18") for a in request.factors
        )
        status = "two_levels_only" if two_levels else "midpoint_unavailable"
    elif result.first_found:
        status = "after_first_found"
    elif count > read.count_limit:
        status = "limit_exhausted"
    elif not sheets:
        status = "no_layout"
    else:
        status = "rank_loss"
        for sheet in sheets:
            verdict = _verdict(sheet, request.target, protect)
            if verdict == "qualified":
                result.first_found = sheet.sheet(request)
                status = verdict
                break
            if verdict == "unresolved" or status == "rank_loss":
                status = verdict
    _record(result, count, status)


def _contrast(term: Term) -> tuple[Contrast, int]:
    if len(term) == 1:
        return "high_minus_low", 2
    if term[0] == term[1]:
        return "endpoint_average_minus_midpoint", 1
    return "difference_of_differences", 4


def size_design(
    request: SizingRequest, snapshot: PlanningSnapshot = PlanningSnapshot()
) -> SizingRead:
    """Find the first intact and loss-protected sheets passing every noise scenario."""
    interaction = request.term_indices(request.interaction_factor_ids)
    terms = model_terms(len(request.factors), request.model, interaction)
    term = request.term_indices(request.term)
    column = 1 + terms.index(term)
    contrast, multiplier = _contrast(term)
    label = symbol = None
    if request.response_id is not None:
        evidence = snapshot.evidence
        assert evidence is not None
        label = evidence["response_labels"][str(request.response_id)]
        symbol = evidence["response_unit_symbol"]
    with localcontext() as context:
        context.prec = 80
        layouts = _layouts(request, terms)
        read = SizingRead(
            algorithm_version=2,
            inputs=request,
            warnings=list(snapshot.adoption_warnings),
            response_label=label,
            response_unit_symbol=symbol,
            contrast=contrast,
            coefficient_multiplier=multiplier,
            scenarios=scenarios(request),
            layouts=[layout.spec for layout in layouts],
            count_limit=COUNT_LIMIT,
            intact=SizingResult(first_found=None, ranges=[]),
            any_one_loss=SizingResult(first_found=None, ranges=[]),
        )
        columns = len(terms) + 1
        for count in range(1, request.capacity - request.reserve + 1):
            sheets = []
            if columns < count <= COUNT_LIMIT and read.any_one_loss.first_found is None:
                sheets = [
                    _assess(read, layout, count, terms, column)
                    for layout in layouts
                    if count >= layout.spec.base_count
                ]
            _check_count(read, read.intact, count, columns, sheets, False)
            _check_count(read, read.any_one_loss, count, columns, sheets, True)
        return read


def sizing_selection(read: SizingRead, policy: LossPolicy) -> SizingSelection | None:
    """Keep the selected policy's search evidence, including unresolved earlier counts."""
    result = read.intact if policy == "intact" else read.any_one_loss
    sheet = result.first_found
    if (
        sheet is None
        or _verdict(sheet, read.inputs.target, policy == "any_one_loss") != "qualified"
    ):
        return None
    return SizingSelection(
        request=read.inputs,
        policy=policy,
        proposal=sheet,
        ranges=result.ranges,
        **read.model_dump(include=set(SizingSummary.model_fields)),
    )


def sizing_digest(selection: SizingSelection, etag: str, snapshot: PlanningSnapshot) -> str:
    return canonical_digest(
        {
            "experiment": etag,
            "snapshot": asdict(snapshot),
            "selection": selection.model_dump(mode="json"),
        },
        ARTIFACT_V1,
    )


def review_sizing(request: SizingRequest, etag: str, snapshot: PlanningSnapshot) -> SizingRead:
    """Bind each qualifying allocation to its own loss rule, even when the sheets coincide."""
    read = size_design(request, snapshot)
    if intact := sizing_selection(read, "intact"):
        read.intact.digest = sizing_digest(intact, etag, snapshot)
    if protected := sizing_selection(read, "any_one_loss"):
        read.any_one_loss.digest = sizing_digest(protected, etag, snapshot)
    return read
