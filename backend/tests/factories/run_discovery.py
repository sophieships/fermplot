"""Deterministic workspace-owned runs for discovery and acceptance tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy.orm import Session

from app.models.domain import Run


def create_run_discovery_fixture(
    db: Session,
    workspace_id: UUID,
    *,
    count: int = 55,
    name_prefix: str = "Discovery",
) -> list[Run]:
    """Create a lightweight company-scale discovery fixture."""
    if count < 51:
        raise ValueError("run discovery fixtures require at least 51 runs")

    created_base = datetime(2025, 1, 1, tzinfo=timezone.utc)
    runs: list[Run] = []
    for index in range(1, count + 1):
        program = None if index % 13 == 0 else f"Program {index % 3}"
        site = None if index % 17 == 0 else ("Redwood City PD" if index % 2 else "Durham GMP")
        name = (
            f"{name_prefix} Needle % Run {index:03d}"
            if index == 1
            else f"{name_prefix} Run {index:03d}"
        )
        tags = ["company_history", f"cohort_{index % 4}"]
        if index % 10 == 0:
            tags.append("golden_batch_candidate")
        created_offset = count if index >= count - 1 else index
        runs.append(
            Run(
                id=uuid5(
                    NAMESPACE_URL,
                    f"fermplot-run-discovery:{workspace_id}:{name_prefix}:{index}",
                ),
                workspace_id=workspace_id,
                name=name,
                description=f"Deterministic discovery fixture row {index}",
                status=("running" if index % 11 == 0 else "completed"),
                timezone="UTC",
                run_start_ts_utc=created_base + timedelta(days=index),
                organism_code=("escherichia_coli", "cricetulus_griseus")[index % 2],
                strain=(None, "CHO-K1")[index % 2],
                run_metadata={
                    "program": program,
                    "site": site,
                    "scale_l": (2.0, 15.0, 250.0, 2000.0)[index % 4],
                    "product": f"Product {index % 5}",
                    "model_key": ("ecoli_recombinant", "cho_fed_batch")[index % 2],
                    "operation_mode": "fed_batch",
                    "anomaly_profile": ("underperforming" if index % 9 == 0 else "normal"),
                    "campaign": "company_history_test",
                    "seed": 900_000 + index,
                    "tags": tags,
                },
                created_at=created_base + timedelta(seconds=created_offset),
                updated_at=created_base + timedelta(seconds=created_offset),
            )
        )
    db.add_all(runs)
    db.flush()
    return runs
