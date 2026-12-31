"""Conditions and retained results for workbook summaries."""

from collections import defaultdict
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Unit
from app.schemas.prepared_study import PreparedCell, PreparedStudy
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.services.excel import ExcelData


def _unit(cell: PreparedCell) -> str | None:
    if isinstance(cell.scalar, RetainedBalanceResult):
        return cell.scalar.unit
    if cell.evidence and cell.evidence.output_unit:
        return cell.evidence.output_unit.symbol
    return None


def label_with_unit(name: str, unit: str | None) -> str:
    return f"{name} ({unit})" if unit is not None else name


def add_study(
    data: ExcelData,
    db: Session,
    matrix: PreparedStudy,
    rows: dict[UUID, dict[str, Any]],
    *,
    multiple: bool,
) -> None:
    data.about.extend(
        [
            ("Experiment", matrix.experiment_name),
            ("Runs in scope", len(matrix.resolved_run_ids)),
            ("Runs exported", len(matrix.rows)),
        ]
    )
    data.settings(
        "Selection",
        matrix.selection.model_dump(mode="json", exclude_none=True, exclude={"run_ids"}),
    )
    if matrix.filter_coverage:
        for exclusion in matrix.filter_coverage.exclusions:
            data.settings(
                f"Filtered out · {exclusion.run_name}",
                exclusion.reason.model_dump(mode="json", exclude_none=True),
            )
    scope = f" · {matrix.experiment_name} ({matrix.experiment_id})" if multiple else ""
    labels = {item.id: item.label + scope for item in matrix.responses}
    symbols = dict(
        db.execute(
            select(Unit.id, Unit.symbol).where(
                Unit.id.in_(
                    {
                        condition.unit_id
                        for member in matrix.rows
                        if member.unit
                        for condition in member.unit.conditions
                        if condition.unit_id is not None
                    }
                )
            )
        ).all()
    )
    for spec in matrix.specs:
        data.settings(
            f"{labels[spec.response_id]} v{spec.version}",
            spec.spec.model_dump(mode="json", exclude_none=True),
        )
    units: dict[UUID, set[str]] = defaultdict(set)
    for item in matrix.rows:
        for cell in item.cells:
            if (symbol := _unit(cell)) is not None:
                units[cell.response_id].add(symbol)
    for member in matrix.rows:
        row = rows[member.id]
        if unit := member.unit:
            row.update(
                {
                    "Design unit": unit.label,
                    "Block": unit.block_label,
                    "Whole plot": unit.whole_plot_label,
                    "Replicate group": unit.replicate_group,
                    "Design role": unit.design_role,
                }
            )
            for condition in unit.conditions:
                symbol = symbols[condition.unit_id] if condition.unit_id else None
                name = label_with_unit(f"{condition.factor_name} · {condition.kind}", symbol)
                row[name] = (
                    float(condition.value_numeric)
                    if condition.value_numeric is not None
                    else condition.value_categorical
                )
        for cell in member.cells:
            scalar = cell.scalar
            symbols_used = units[cell.response_id]
            symbol = next(iter(symbols_used)) if len(symbols_used) == 1 else None
            label = label_with_unit(f"Response · {labels[cell.response_id]}", symbol)
            row[label] = scalar.value if scalar else None
            status = [cell.freshness, scalar.outcome if scalar else cell.unavailable_reason]
            if len(symbols_used) > 1:
                status.append(_unit(cell))
            row[f"{label} · status"] = " · ".join(
                str(value) for value in status if value is not None
            )
            if cell.evidence:
                data.settings(
                    f"{row['Run']} · {label} · window",
                    cell.evidence.window.model_dump(mode="json", exclude_none=True),
                )
                for reason, count in cell.evidence.resolver_exclusions.items():
                    if count:
                        data.exclusions.append(
                            (row["Run"], cell.evidence.metric_name, str(reason), count)
                        )
            if scalar and not isinstance(scalar, RetainedBalanceResult):
                for reason, count in scalar.accounting.model_dump().items():
                    if count and reason != "included":
                        data.exclusions.append((row["Run"], label, reason.replace("_", " "), count))
