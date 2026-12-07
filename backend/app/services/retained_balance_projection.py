"""Freeze balance evaluator evidence for the retained result readers."""

from collections.abc import Mapping
from dataclasses import fields

from pydantic_core import to_json

from app.schemas.retained_balance_results import RetainedBalanceResult, balance_output_identity
from app.services.scientific_balance_results import BalanceResult


def retain_balance_result(result: BalanceResult) -> RetainedBalanceResult:
    """Project the evaluator outcome without recomputing or omitting its evidence."""
    unit, basis = balance_output_identity(result.method)
    closure = result.closure or result.mass_closure
    evidence = {}
    for field in fields(result):
        if field.name != "repeat_disagreements":
            value = getattr(result, field.name)
            evidence[field.name] = dict(value) if isinstance(value, Mapping) else value
    return RetainedBalanceResult.model_validate_json(
        to_json(
            {
                **evidence,
                "schema_version": 2,
                "unit": unit,
                "basis": basis,
                "volume_source": closure.volume_source if closure else result.volume_source,
                "withdrawal_source": (
                    closure.withdrawal_source if closure else result.withdrawal_source
                ),
                "coverage": closure.coverage if closure else None,
                "missing_terms": closure.missing_terms if closure else (),
                "repeat_disagreements": {
                    role: tuple(
                        {
                            "time_hours": item.time_hours,
                            "level": item.level,
                            "readings": item.readings,
                            "relative_spread": (
                                str(item.relative_spread)
                                if item.relative_spread is not None
                                else None
                            ),
                            "withheld": item.withheld,
                        }
                        for item in items
                    )
                    for role, items in result.repeat_disagreements.items()
                },
            }
        )
    )
