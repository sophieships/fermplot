"""Prepare and record the lab inputs for demo productivity responses."""

from collections.abc import Iterable
from typing import Any

from app.core.withdrawal_kinds import WithdrawalKind
from app.db.corpus.studies import StudyDefinition, StudyProductivityResponse
from app.db.study_api import Journal, StudyApi
from app.schemas.samples import SampleCreateRequest


def plan_productivity_runs(
    study: StudyDefinition, runs: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Resolve and validate every executed run's productivity records."""
    productivity_runs: list[dict[str, Any]] = []
    if any(isinstance(response, StudyProductivityResponse) for response in study.responses):
        for unit in study.units:
            if unit.corpus_run_key is None:
                continue
            if (productivity := unit.productivity) is None:
                raise ValueError(f"{study.key} / {unit.label}: missing productivity run records")
            sample = SampleCreateRequest(
                sample_code="final-harvest",
                sample_name="Final harvest",
                sample_time_hours=productivity.harvest_hours,
                volume_ml=1000 * productivity.harvest_volume_l,
                withdrawal_kind=WithdrawalKind.FINAL_HARVEST,
            )
            productivity_runs.append(
                {
                    "run_id": runs[unit.corpus_run_key]["id"],
                    "sample": sample.model_dump(mode="json", exclude_none=True),
                    "opening": None
                    if productivity.opening is None
                    else productivity.opening.model_dump(),
                }
            )
    return productivity_runs


def author_productivity_runs(
    api: StudyApi, journal: Journal, prefix: str, runs: Iterable[dict[str, Any]]
) -> None:
    """Record the harvest and any zero opening before previewing or recomputing."""
    for entry in runs:
        run_id = entry["run_id"]
        step = f"{prefix}:run:{run_id}"
        path = f"/api/runs/{run_id}"
        journal.command(
            api, step + ":harvest", "POST", path + "/samples", entry["sample"], run_id=run_id
        )
        if entry["opening"] is not None:
            journal.command(
                api, step + ":opening", "PUT", path + "/opening-amounts", entry["opening"]
            )
