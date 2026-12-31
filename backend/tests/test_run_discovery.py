"""PostgreSQL contract coverage for company-scale run discovery."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import get_args
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.endpoints.runs import (
    list_run_facets,
    list_runs,
)
from app.api.run_discovery import run_discovery_filters
from app.core.elapsed import InvalidRunFilter
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import (
    COMPANY_HISTORY_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.kernel.refusals import Refusal
from app.main import app
from app.models.domain import Experiment, Run, Workspace
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.runs import RunSortField
from app.services.run_comparison import run_summary_from_model
from app.services.run_discovery import (
    RunDiscoveryFilters,
    apply_run_discovery_filters,
    validate_run_discovery_filters,
)
from tests.database_synchronization import _count_statements
from tests.factories.run_discovery import create_run_discovery_fixture


def _filters(**overrides) -> RunDiscoveryFilters:
    return replace(validate_run_discovery_filters(), **overrides)


def _actor(workspace: Workspace, *, role: str = "scientist") -> Principal:
    access = WorkspaceAccess(
        id=workspace.id,
        slug=workspace.slug,
        name=workspace.name,
        role=role,
    )
    return Principal(
        id=UUID("00000000-0000-0000-0000-000000000201"),
        display_name="Discovery Scientist",
        principal_type="user",
        roles=[],
        workspaces=[access],
        active_workspace=access,
    )


def _bounds(after: str | None, before: str | None) -> RunDiscoveryFilters:
    return run_discovery_filters(
        status=None,
        started_after=after,
        started_before=before,
        experiment_id=None,
        search=None,
        program=None,
        site=None,
        organism=None,
        product=None,
        model_key=None,
        operation_mode=None,
        campaign=None,
        seed=None,
        scale_l_min=None,
        scale_l_max=None,
        tag=None,
    )


# A date names a whole day: without this, "started on or before 1 July" excluded every run
# that started at 09:00 on 1 July.
def test_a_date_only_upper_bound_covers_the_whole_day():
    filters = _bounds("2024-07-01", "2024-07-01")

    assert filters.started_after == datetime(2024, 7, 1, tzinfo=timezone.utc)
    assert filters.started_before == datetime(2024, 7, 2, tzinfo=timezone.utc)


def test_started_bounds_are_utc_even_when_the_caller_says_nothing():
    filters = _bounds("2024-07-01T09:30:00", None)

    assert filters.started_after == datetime(2024, 7, 1, 9, 30, tzinfo=timezone.utc)


def test_an_explicit_offset_is_honoured():
    filters = _bounds("2024-07-01T09:30:00+08:00", None)

    assert filters.started_after == datetime(2024, 7, 1, 1, 30, tzinfo=timezone.utc)


def test_an_instant_upper_bound_is_taken_literally():
    filters = _bounds(None, "2024-07-01T09:30:00Z")

    assert filters.started_before == datetime(2024, 7, 1, 9, 30, tzinfo=timezone.utc)


@pytest.mark.parametrize("value", ["last tuesday", "2024-13-01", ""])
def test_discovery_rejects_a_started_bound_it_cannot_parse(value: str):
    with pytest.raises(Refusal, match="must be an ISO 8601 date or datetime"):
        _bounds(value, None)


# `after=2026-08-24&before=2026-08-23` is inverted by one day, and the date-only upper bound
# advances to 2026-08-24 before the comparison, so a `>` check saw two equal instants.
def test_discovery_rejects_a_window_inverted_by_a_single_day():
    with pytest.raises(InvalidRunFilter, match="started_after must be earlier than"):
        _bounds("2026-08-24", "2026-08-23")


def test_discovery_rejects_identical_instant_bounds():
    with pytest.raises(InvalidRunFilter, match="started_after must be earlier than"):
        _bounds("2026-08-24T10:00:00Z", "2026-08-24T10:00:00Z")


def test_discovery_rejects_an_inverted_started_window():
    with pytest.raises(InvalidRunFilter, match="started_after must be earlier than"):
        run_discovery_filters(
            status=None,
            started_after="2025-07-01",
            started_before="2024-07-01",
            experiment_id=None,
            search=None,
            program=None,
            site=None,
            organism=None,
            product=None,
            model_key=None,
            operation_mode=None,
            campaign=None,
            seed=None,
            scale_l_min=None,
            scale_l_max=None,
            tag=None,
        )


@pytest.mark.parametrize("bound", [float("nan"), float("inf"), float("-inf")])
def test_discovery_rejects_non_finite_scale_bounds(bound: float):
    with pytest.raises(InvalidRunFilter, match="scale_l bounds must be finite") as error:
        run_discovery_filters(
            status=None,
            started_after=None,
            started_before=None,
            experiment_id=None,
            search=None,
            program=None,
            site=None,
            organism=None,
            product=None,
            model_key=None,
            operation_mode=None,
            campaign=None,
            seed=None,
            scale_l_min=bound,
            scale_l_max=None,
            tag=None,
        )

    assert error.value.status == 422


def test_model_summary_treats_malformed_discovery_values_as_missing():
    summary = run_summary_from_model(
        Run(
            id=uuid4(),
            workspace_id=uuid4(),
            name="Malformed metadata",
            status="completed",
            data_revision=0,
            created_at=datetime.now(timezone.utc),
            run_metadata={
                "program": "",
                "scale_l": 10**1000,
                "seed": 2**63,
                "tags": [""],
            },
        )
    )

    assert summary.program is None
    assert summary.scale_l is None
    assert summary.seed is None
    assert summary.tags is None


@pytest.mark.integration
def test_discovery_selects_by_status_and_started_window(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            company = db.get(Workspace, COMPANY_HISTORY_ID)
            assert company is not None
            runs = create_run_discovery_fixture(db, company.id)
            runs[0].status = "archived"
            runs[1].strain = "Archive_7"
            runs[2].run_metadata = {"medium": "Archive_7"}
            runs[3].strain = "ArchiveX7"
            db.commit()

            actor = _actor(company)
            request = MagicMock(spec=Request)

            def page(filters: RunDiscoveryFilters):
                return list_runs(
                    request=request,
                    filters=filters,
                    limit=200,
                    offset=0,
                    actor=actor,
                    db=db,
                )

            matching = page(_filters(search="archive_7"))
            assert {run.id for run in matching.runs} == {str(runs[1].id), str(runs[2].id)}
            default_page = page(_filters())
            archived = page(_filters(statuses=("archived",)))
            open_statuses = page(_filters(statuses=("running", "completed")))
            windowed = page(_bounds("2025-01-05", "2025-01-07"))

            assert default_page.total == open_statuses.total == len(runs) - 1
            assert runs[0].name not in {run.name for run in default_page.runs}
            assert [run.name for run in archived.runs] == [runs[0].name]
            # A date-only upper bound covers its whole day, so the run started on 7 January
            # is in and the one started at midnight on 8 January is out.
            assert [run.name for run in windowed.runs] == [
                "Discovery Run 006",
                "Discovery Run 005",
                "Discovery Run 004",
            ]
    finally:
        engine.dispose()


@pytest.mark.integration
def test_discovery_is_workspace_local_for_every_role(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            company = db.get(Workspace, COMPANY_HISTORY_ID)
            sandbox = db.get(Workspace, DEVELOPMENT_SANDBOX_ID)
            quarantine = db.scalar(select(Workspace).where(Workspace.status == "quarantined"))
            assert company is not None
            assert sandbox is not None
            assert quarantine is not None

            create_run_discovery_fixture(
                db,
                company.id,
                count=51,
                name_prefix="Company",
            )
            create_run_discovery_fixture(
                db,
                sandbox.id,
                count=51,
                name_prefix="Sandbox",
            )
            create_run_discovery_fixture(
                db,
                quarantine.id,
                count=51,
                name_prefix="Quarantine",
            )
            db.commit()

            request = MagicMock(spec=Request)
            for workspace, visible_prefix in (
                (company, "Company"),
                (sandbox, "Sandbox"),
            ):
                for role in ("viewer", "technician", "scientist", "admin"):
                    actor = _actor(workspace, role=role)
                    first_page = list_runs(
                        request=request,
                        filters=_filters(),
                        limit=50,
                        offset=0,
                        actor=actor,
                        db=db,
                    )
                    second_page = list_runs(
                        request=request,
                        filters=_filters(),
                        limit=50,
                        offset=50,
                        actor=actor,
                        db=db,
                    )
                    facets = list_run_facets(
                        request=request,
                        filters=_filters(),
                        actor=actor,
                        db=db,
                    )

                    visible_runs = [*first_page.runs, *second_page.runs]
                    assert first_page.total == facets.total == 51
                    assert len(first_page.runs) == 50
                    assert len(second_page.runs) == 1
                    assert len({run.id for run in visible_runs}) == 51
                    assert all(run.name.startswith(visible_prefix) for run in visible_runs)
                    assert all(not run.name.startswith("Quarantine") for run in visible_runs)
                    assert facets.facets.program.missing_count == 3
                    assert facets.facets.site.missing_count == 3
                    assert facets.facets.tags.missing_count == 0
                    assert facets.facets.seed.missing_count == 0
                    assert facets.facets.scale_l.missing_count == 0
                    company_history = next(
                        bucket
                        for bucket in facets.facets.tags.buckets
                        if bucket.value == "company_history"
                    )
                    assert company_history.count == 51
                    assert len(facets.facets.seed.buckets) == 50
                    assert all(bucket.count == 1 for bucket in facets.facets.seed.buckets)
    finally:
        engine.dispose()


@pytest.mark.integration
def test_discovery_contract_is_workspace_local_and_bounded(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            index_names = set(
                db.scalars(
                    text(
                        """
                        SELECT indexname
                        FROM pg_indexes
                        WHERE schemaname = 'public'
                          AND tablename = 'runs'
                        """
                    )
                )
            )
            declared_run_indexes = {
                "idx_runs_experiment_id",
                "idx_runs_metadata_tags_gin",
                "idx_runs_status",
                "idx_runs_workspace_created_id",
                "idx_runs_workspace_name",
                "idx_runs_workspace_seed",
                "idx_runs_workspace_status_created",
                "uq_runs_workspace_corpus_run_key",
            }
            # Subset, not equality: the database also carries the primary key and
            # `uq_runs_id_workspace`, which are constraints rather than declared indexes.
            assert declared_run_indexes.issubset(index_names)
            company = db.get(Workspace, COMPANY_HISTORY_ID)
            sandbox = db.get(Workspace, DEVELOPMENT_SANDBOX_ID)
            quarantine = db.scalar(select(Workspace).where(Workspace.status == "quarantined"))
            assert company is not None
            assert sandbox is not None
            assert quarantine is not None

            company_runs = create_run_discovery_fixture(db, company.id)
            malformed_metadata = dict(company_runs[-1].run_metadata)
            malformed_metadata.update(
                {
                    "seed": 1.5,
                    "scale_l": {"liters": 2000},
                    "tags": ["company_history", 7],
                    "program": "",
                }
            )
            company_runs[-1].run_metadata = malformed_metadata
            overflow_metadata = dict(company_runs[-2].run_metadata)
            overflow_metadata["seed"] = 2**63
            company_runs[-2].run_metadata = overflow_metadata
            normalized_scale_metadata = dict(company_runs[-3].run_metadata)
            normalized_scale_metadata["scale_l"] = 2
            company_runs[-3].run_metadata = normalized_scale_metadata
            empty_metadata = dict(company_runs[-4].run_metadata)
            empty_metadata["tags"] = [""]
            company_runs[-4].run_metadata = empty_metadata
            stale_organism = company_runs[-6]
            stale_organism.run_metadata = {
                **stale_organism.run_metadata,
                "organism": "Escherichia coli",
            }
            stale_organism.organism_code = None
            create_run_discovery_fixture(db, sandbox.id, name_prefix="Sandbox")
            create_run_discovery_fixture(db, quarantine.id, name_prefix="Quarantine")
            db.flush()
            db.execute(
                text(
                    """
                    UPDATE runs
                    SET metadata = jsonb_set(metadata, '{scale_l}', '1e1000'::jsonb)
                    WHERE id = :run_id
                    """
                ),
                {"run_id": company_runs[-5].id},
            )
            db.commit()
            actor = _actor(company)
            request = MagicMock(spec=Request)

            with _count_statements(engine) as statements:
                first_page = list_runs(
                    request=request,
                    filters=_filters(),
                    limit=50,
                    offset=0,
                    actor=actor,
                    db=db,
                )
            # Count and page: a constant number of statements per page, never one per row.
            assert len(statements) == 2
            assert first_page.total == 55
            assert len(first_page.runs) == 50
            assert [run.created_at for run in first_page.runs] == sorted(
                (run.created_at for run in first_page.runs),
                reverse=True,
            )
            assert [run.id for run in first_page.runs[:2]] == sorted(
                (str(company_runs[-2].id), str(company_runs[-1].id)),
                reverse=True,
            )

            second_page = list_runs(
                request=request,
                filters=_filters(),
                limit=50,
                offset=50,
                actor=actor,
                db=db,
            )
            assert len(second_page.runs) == 5
            assert not ({run.id for run in first_page.runs} & {run.id for run in second_page.runs})
            malformed_summary = next(
                run
                for run in [*first_page.runs, *second_page.runs]
                if run.id == str(company_runs[-1].id)
            )
            assert malformed_summary.seed is None
            assert malformed_summary.scale_l is None
            assert malformed_summary.tags is None
            overflow_summary = next(
                run
                for run in [*first_page.runs, *second_page.runs]
                if run.id == str(company_runs[-2].id)
            )
            assert overflow_summary.seed is None
            huge_scale_summary = next(
                run
                for run in [*first_page.runs, *second_page.runs]
                if run.id == str(company_runs[-5].id)
            )
            assert huge_scale_summary.scale_l is None
            empty_tag_summary = next(
                run
                for run in [*first_page.runs, *second_page.runs]
                if run.id == str(company_runs[-4].id)
            )
            assert empty_tag_summary.tags is None
            assert all(
                not run.name.startswith(("Sandbox", "Quarantine")) for run in first_page.runs
            )

            needle = list_runs(
                request=request,
                filters=_filters(search="Needle % Run"),
                limit=50,
                offset=0,
                actor=actor,
                db=db,
            )
            assert [run.name for run in needle.runs] == ["Discovery Needle % Run 001"]
            assert needle.runs[0].seed == 900_001

            program_zero = list_runs(
                request=request,
                filters=_filters(program="Program 0"),
                limit=200,
                offset=0,
                actor=actor,
                db=db,
            )
            assert program_zero.total == sum(
                run.run_metadata["program"] == "Program 0" for run in company_runs
            )
            assert all(run.program == "Program 0" for run in program_zero.runs)

            scalar_filters = {
                "statuses": ("running",),
                "site": "Durham GMP",
                "organism": "Cricetulus griseus",
                "product": "Product 3",
                "model_key": "ecoli_recombinant",
                "operation_mode": "fed_batch",
                "campaign": "company_history_test",
                "seed": 900_023,
            }
            for field, value in scalar_filters.items():
                response = list_runs(
                    request=request,
                    filters=_filters(**{field: value}),
                    limit=200,
                    offset=0,
                    actor=actor,
                    db=db,
                )
                expected = [
                    run
                    for run in company_runs
                    if (
                        (run.status,)
                        if field == "statuses"
                        else getattr(run.organism, "scientific_name", None)
                        if field == "organism"
                        else run.operation_mode
                        if field == "operation_mode"
                        else run.run_metadata[field]
                    )
                    == value
                ]
                assert response.total == len(expected), field
                assert all(
                    ((run.status,) if field == "statuses" else getattr(run, field)) == value
                    for run in response.runs
                ), field

            e_coli = list_runs(
                request=request,
                filters=_filters(organism="Escherichia coli"),
                limit=200,
                offset=0,
                actor=actor,
                db=db,
            )
            assert e_coli.total == 26
            assert str(stale_organism.id) not in {run.id for run in e_coli.runs}

            bounded_scale = list_runs(
                request=request,
                filters=_filters(scale_l_min=15.0, scale_l_max=250.0),
                limit=200,
                offset=0,
                actor=actor,
                db=db,
            )
            assert {run.scale_l for run in bounded_scale.runs} == {15.0, 250.0}

            tagged = list_runs(
                request=request,
                filters=_filters(tags=("company_history", "cohort_2")),
                limit=200,
                offset=0,
                actor=actor,
                db=db,
            )
            assert tagged.total == sum(
                {"company_history", "cohort_2"}.issubset(run.run_metadata["tags"])
                for run in company_runs
            )
            assert all(
                {"company_history", "cohort_2"}.issubset(run.tags or []) for run in tagged.runs
            )
            company_history = list_runs(
                request=request,
                filters=_filters(tags=("company_history",)),
                limit=200,
                offset=0,
                actor=actor,
                db=db,
            )
            assert company_history.total == 53
            combined = list_runs(
                request=request,
                filters=_filters(
                    program="Program 0",
                    site="Durham GMP",
                    tags=("company_history", "cohort_2"),
                ),
                limit=200,
                offset=0,
                actor=actor,
                db=db,
            )
            assert all(
                run.program == "Program 0"
                and run.site == "Durham GMP"
                and {"company_history", "cohort_2"}.issubset(run.tags or [])
                for run in combined.runs
            )

            with _count_statements(engine) as statements:
                facets = list_run_facets(
                    request=request,
                    filters=_filters(),
                    actor=actor,
                    db=db,
                )
            assert len(statements) == 2
            assert facets.total == 55
            assert facets.facets.program.missing_count == sum(
                not run.run_metadata["program"] for run in company_runs
            )
            assert facets.facets.site.missing_count == sum(
                run.run_metadata["site"] is None for run in company_runs
            )
            assert facets.facets.tags.missing_count == 2
            assert facets.facets.seed.missing_count == 2
            assert facets.facets.scale_l.missing_count == 2
            assert [(bucket.value, bucket.count) for bucket in facets.facets.organism.buckets] == [
                ("Cricetulus griseus", 28),
                ("Escherichia coli", 26),
            ]
            assert facets.facets.organism.missing_count == 1
            assert facets.facets.tags.buckets[0].value == "company_history"
            assert facets.facets.tags.buckets[0].count == 53
            scale_two = [bucket for bucket in facets.facets.scale_l.buckets if bucket.value == 2.0]
            assert len(scale_two) == 1
            assert scale_two[0].count == 14
            assert len(facets.facets.seed.buckets) == 50
            assert [bucket.value for bucket in facets.facets.seed.buckets] == list(
                range(900_001, 900_051)
            )
            for facet in facets.facets.model_dump().values():
                ordering = [(-bucket["count"], bucket["value"]) for bucket in facet["buckets"]]
                assert ordering == sorted(ordering)

            filtered_facets = list_run_facets(
                request=request,
                filters=_filters(program="Program 0"),
                actor=actor,
                db=db,
            )
            assert filtered_facets.total == program_zero.total
            assert [bucket.value for bucket in filtered_facets.facets.program.buckets] == [
                "Program 0"
            ]
            assert filtered_facets.facets.program.missing_count == 0
    finally:
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("filters", "index"),
    [
        ({"tags": ("golden_batch_candidate",)}, "idx_runs_metadata_tags_gin"),
        ({"seed": 900_010}, "idx_runs_workspace_seed"),
    ],
)
def test_a_metadata_filter_probes_its_expression_index(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
    filters: dict,
    index: str,
):
    monkeypatch.setenv("ENV", "development")
    engine = create_engine(guarded_database.database_url)
    statements = []

    def capture(_connection, _cursor, statement, parameters, _context, _executemany):
        statements.append((statement, parameters))

    try:
        with Session(engine) as db:
            seed_development(db)
            company = db.get(Workspace, COMPANY_HISTORY_ID)
            assert company is not None
            create_run_discovery_fixture(db, company.id)
            db.commit()
            db.execute(text("ANALYZE runs"))
            query = apply_run_discovery_filters(select(Run.id), _filters(**filters))
            event.listen(engine, "before_cursor_execute", capture)
            try:
                matched = db.scalars(query).all()
            finally:
                event.remove(engine, "before_cursor_execute", capture)
            assert matched
            connection = db.connection()
            # A bitmap scan needs an index condition, so with every other scan off a plan
            # names an index only when the filter's expression matches it. Other indexes
            # cannot win on cost.
            for scan in ("seqscan", "indexscan", "indexonlyscan"):
                connection.exec_driver_sql(f"SET LOCAL enable_{scan} = off")
            [(statement, parameters)] = statements
            [plan] = connection.exec_driver_sql(
                f"EXPLAIN (FORMAT JSON) {statement}", parameters
            ).scalar_one()
            indexes = set()
            nodes = [plan["Plan"]]
            while nodes:
                node = nodes.pop()
                indexes.add(node.get("Index Name"))
                nodes.extend(node.get("Plans", []))
    finally:
        engine.dispose()

    assert index in indexes, indexes


@pytest.mark.integration
def test_run_list_orders_by_every_sort_field_with_nulls_last_and_an_id_tiebreak(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    day = datetime(2025, 1, 1, tzinfo=timezone.utc)

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            names = {uuid4(): "Yeast", uuid4(): "Bacteria"}
            for id_, name in names.items():
                db.add(Experiment(id=id_, name=name, workspace_id=DEVELOPMENT_SANDBOX_ID))
            db.flush()
            yeast, bacteria = names
            twin_fields = {
                "experiment_id": yeast,
                "organism_code": "escherichia_coli",
                "name": "Bravo",
                "status": "running",
                "run_start_ts_utc": day + timedelta(hours=48),
                "run_end_ts_utc": day + timedelta(hours=72),
                "duration_hours": 24.0,
                "created_at": day + timedelta(seconds=2),
                "strain": "B",
                "run_metadata": {"program": "Pear", "site": "Oslo", "scale_l": 250, "medium": "A"},
            }
            runs = [
                Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, **twin_fields),
                Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, **twin_fields),
                Run(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    name="Alpha",
                    status="completed",
                    run_start_ts_utc=day,
                    run_end_ts_utc=day + timedelta(hours=120),
                    duration_hours=120.0,
                    created_at=day + timedelta(seconds=5),
                    experiment_id=bacteria,
                    organism_code="escherichia_coli",
                    strain="A",
                    run_metadata={"program": "Fig", "site": "Zurich", "scale_l": 2, "medium": "B"},
                ),
                Run(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    name="Charlie",
                    status="draft",
                    run_start_ts_utc=day + timedelta(hours=96),
                    run_end_ts_utc=day + timedelta(hours=144),
                    duration_hours=48.0,
                    created_at=day + timedelta(seconds=1),
                    run_metadata={"program": "Apple", "site": "Lima", "scale_l": 15},
                ),
                Run(
                    id=uuid4(),
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    name="Delta",
                    status="completed",
                    created_at=day + timedelta(seconds=3),
                    run_metadata={},
                ),
            ]
            db.add_all(runs)
            db.commit()
            for run in runs:
                db.refresh(run)

            def sort_value(run: Run, field: str):
                metadata = run.run_metadata or {}
                if field == "start_time":
                    return run.run_start_ts_utc
                if field == "end_time":
                    return run.run_end_ts_utc
                if field == "experiment_name":
                    return names.get(run.experiment_id)
                if field in {"program", "site", "scale_l", "medium"}:
                    return metadata.get(field)
                return getattr(run, field)

            def expected(field: str, order: str) -> list[str]:
                by_id = sorted(runs, key=lambda run: run.id, reverse=True)
                present = [run for run in by_id if sort_value(run, field) is not None]
                missing = [run for run in by_id if sort_value(run, field) is None]
                ordered = sorted(
                    present,
                    key=lambda run: sort_value(run, field),
                    reverse=order == "desc",
                )
                return [str(run.id) for run in [*ordered, *missing]]

            with TestClient(app) as client:
                default = client.get("/api/runs")
                assert default.status_code == 200
                assert [run["id"] for run in default.json()["runs"]] == expected(
                    "created_at", "desc"
                )
                for field in get_args(RunSortField):
                    for order in ("asc", "desc"):
                        response = client.get(f"/api/runs?sort={field}&order={order}")
                        assert response.status_code == 200
                        assert [run["id"] for run in response.json()["runs"]] == expected(
                            field, order
                        ), f"{field} {order}"
    finally:
        engine.dispose()
