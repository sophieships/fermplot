"""Print the endpoint-equivalent read statements with placeholders, never values.

The performance records name four representative query shapes and report an
`EXPLAIN` plan for each. Re-running those plans used to require reconstructing the
SQL by hand, which is how a record ends up with a `SELECT ...` ellipsis nobody can
execute. This helper compiles each shape from the same code the request path builds
it with, so the statement an operator explains is the statement the product issues.

Nothing here opens a connection: the statements are compiled against the PostgreSQL
dialect with `literal_binds=False`, so every bound value stays a placeholder. The
printed listing therefore carries no workspace identifier, no run identifier, and no
bound number, and is safe to paste into a performance record.
"""

from __future__ import annotations

import argparse
import os
import re
import textwrap
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

# `app.db.database` builds its engine at import time and refuses to import without a
# DSN. `create_engine` is lazy, so a placeholder connects to nothing: this module
# never opens a session, and the address below is never dialled.
PLACEHOLDER_DSN = "postgresql+psycopg://compile-only@127.0.0.1:1/compile-only"
os.environ.setdefault("DATABASE_URL", PLACEHOLDER_DSN)

from app.api.endpoints.runs import (  # noqa: E402  (needs the DSN above at import time)
    DEFAULT_RUN_SORT,
    DEFAULT_RUN_SORT_ORDER,
    RunDiscoveryFilters,
    _apply_run_discovery_filters,
    _run_sort_criteria,
    _run_summary_columns,
)
from app.core.authorization import scope_workspace_query  # noqa: E402
from app.models.domain import Run  # noqa: E402
from app.schemas.auth import Principal, WorkspaceAccess  # noqa: E402
from app.services.ingestion_pipeline import job_raw_measurements_query  # noqa: E402
from app.services.retained_measurements import (  # noqa: E402
    _domain_filters,
    _run_data_statement,
)

#: Compilation targets, in the order the baseline record tabulates their plans.
SHAPES = ("dense-run", "comparison", "run-list", "raw-job-read")
#: The comparison record and the checked-in preview corpus both use twelve runs.
DEFAULT_COMPARISON_RUNS = 12
#: `GET /api/runs/{run_id}/data` and `ComparisonRequest.max_points_per_series`.
DEFAULT_MAX_POINTS = 1000
#: `GET /api/runs` pagination defaults.
DEFAULT_LIMIT = 50
DEFAULT_OFFSET = 0

_DIALECT = postgresql.dialect()
_PLACEHOLDER = re.compile(r"%\((?P<name>\w+)\)s")

# Stand-in identifiers. They are bound, never rendered, so they cannot reach the
# output; they are still deliberately shaped like real UUIDs so that the redaction
# test fails loudly if a future change starts inlining bound values.
_STAND_IN_PRINCIPAL_ID = UUID(int=0x1)
_STAND_IN_WORKSPACE_ID = UUID(int=0x2)
_STAND_IN_JOB_ID = UUID(int=0x3)
_STAND_IN_RUN_ID_BASE = 0x100


def _ordered(names) -> tuple[str, ...]:
    """Sort bind names so `run_id_1_2` precedes `run_id_1_10`.

    The suffixes SQLAlchemy appends are ordinals, and an operator reading twelve
    prompts in a row needs them in the order the run ids were given, not in the
    order a string sort produces.
    """
    return tuple(
        sorted(names, key=lambda name: [
            int(part) if part.isdigit() else part
            for part in re.split(r"(\d+)", name)
        ])
    )


@dataclass(frozen=True)
class CompiledStatement:
    """One representative statement, its provenance, and its bind parameter names."""

    shape: str
    request: str
    built_by: tuple[str, ...]
    notes: tuple[str, ...]
    sql: str
    parameters: Mapping[str, Any]

    @property
    def identifier_parameters(self) -> tuple[str, ...]:
        """Bind names carrying a private workspace, run, or job identifier."""
        return _ordered(
            name for name, value in self.parameters.items() if isinstance(value, UUID)
        )

    @property
    def value_parameters(self) -> tuple[str, ...]:
        """Bind names carrying a non-identifier request or product constant."""
        identifiers = set(self.identifier_parameters)
        return _ordered(name for name in self.parameters if name not in identifiers)


@contextmanager
def _workspace_enforced() -> Iterator[None]:
    """Compile the deployed statement shape, whatever this shell has configured.

    The workspace predicate is part of every deployed read (`.env.example`,
    `docker-compose.dev.yml` and `docker-compose.prod.yml` all set enforcement on),
    so a statement compiled without it would not be the statement being explained.
    The variable is restored afterwards because product modules read it per call.
    """
    previous = os.environ.get("WORKSPACE_ENFORCEMENT_ENABLED")
    os.environ["WORKSPACE_ENFORCEMENT_ENABLED"] = "true"
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("WORKSPACE_ENFORCEMENT_ENABLED", None)
        else:
            os.environ["WORKSPACE_ENFORCEMENT_ENABLED"] = previous


def _stand_in_actor() -> Principal:
    """A principal whose only job is to carry one active workspace into the filters."""
    return Principal(
        id=_STAND_IN_PRINCIPAL_ID,
        display_name="statement-compiler",
        principal_type="user",
        roles=["viewer"],
        active_workspace=WorkspaceAccess(
            id=_STAND_IN_WORKSPACE_ID,
            slug="statement-compiler",
            name="statement-compiler",
            role="viewer",
        ),
    )


def _stand_in_run_ids(count: int) -> list[UUID]:
    return [UUID(int=_STAND_IN_RUN_ID_BASE + index) for index in range(count)]


def _compile(statement) -> tuple[str, Mapping[str, Any]]:
    """Render one statement for PostgreSQL with every bound value left as a placeholder.

    `render_postcompile` expands the `IN (...)` list into one placeholder per member
    rather than SQLAlchemy's internal `__[POSTCOMPILE_...]` marker, so the printed
    text is the text the driver sends and stays executable once the placeholders are
    substituted. It expands the list's *arity*, not its values.
    """
    compiled = statement.compile(
        dialect=_DIALECT,
        compile_kwargs={"literal_binds": False, "render_postcompile": True},
    )
    return str(compiled).strip(), dict(compiled.params)


def _run_data_shape(shape: str, request: str, *, run_count: int, max_points: int):
    with _workspace_enforced():
        filters = _domain_filters(
            Session(),
            _stand_in_actor(),
            run_ids=_stand_in_run_ids(run_count),
            metric_codes=None,
            qualities=None,
            start_hours=None,
            end_hours=None,
            phase_type=None,
        )
        sql, parameters = _compile(_run_data_statement(filters, max_points))
    return CompiledStatement(
        shape=shape,
        request=request,
        built_by=(
            "app.services.retained_measurements._domain_filters",
            "app.services.retained_measurements._run_data_statement",
        ),
        notes=(
            "no metric, quality, time-window or phase filter, matching the recorded"
            " requests; the run-id placeholder count is the compiled request's arity",
            "the retained rows and the per-series aggregates arrive as one statement"
            " over the `filtered_measurements` CTE (#613)",
        ),
        sql=sql,
        parameters=parameters,
    )


def dense_run_statement(*, max_points: int = DEFAULT_MAX_POINTS) -> CompiledStatement:
    """The single-run selection behind `GET /api/runs/{run_id}/data`."""
    return _run_data_shape(
        "dense-run",
        "GET /api/runs/{run_id}/data?max_points=<M>",
        run_count=1,
        max_points=max_points,
    )


def comparison_statement(
    *,
    run_count: int = DEFAULT_COMPARISON_RUNS,
    max_points: int = DEFAULT_MAX_POINTS,
) -> CompiledStatement:
    """The multi-run selection behind `POST /api/runs/compare`."""
    return _run_data_shape(
        "comparison",
        "POST /api/runs/compare (run_ids: <N>, max_points_per_series: <M>)",
        run_count=run_count,
        max_points=max_points,
    )


def run_list_statement(
    *,
    limit: int = DEFAULT_LIMIT,
    offset: int = DEFAULT_OFFSET,
    sort: str = DEFAULT_RUN_SORT,
    order: str = DEFAULT_RUN_SORT_ORDER,
) -> CompiledStatement:
    """The summary page behind `GET /api/runs`, ordered and paginated as served."""
    filters = RunDiscoveryFilters(
        statuses=(),
        experiment_id=None,
        search=None,
        program=None,
        site=None,
        organism=None,
        product=None,
        model_key=None,
        operation_mode=None,
        anomaly_profile=None,
        campaign=None,
        seed=None,
        scale_l_min=None,
        scale_l_max=None,
        tags=(),
    )
    with _workspace_enforced():
        query = _apply_run_discovery_filters(
            scope_workspace_query(
                Session().query(*_run_summary_columns()),
                Run.workspace_id,
                _stand_in_actor(),
            ),
            filters,
        )
        sql, parameters = _compile(
            query.order_by(*_run_sort_criteria(sort, order)).offset(offset).limit(limit).statement
        )
    return CompiledStatement(
        shape="run-list",
        request="GET /api/runs?limit=<L>&offset=<O>",
        built_by=(
            "app.api.endpoints.runs._run_summary_columns",
            "app.api.endpoints.runs._apply_run_discovery_filters",
            "app.api.endpoints.runs._run_sort_criteria",
        ),
        notes=(
            f"compiled with no discovery filter and the default sort ({sort} {order}),"
            " matching the recorded request",
            "the endpoint also issues `count(*)` over the same filtered query for the"
            " `total` field, and a grouped measurement scan only for the page's runs"
            " that carry no absolute span",
        ),
        sql=sql,
        parameters=parameters,
    )


def raw_job_read_statement() -> CompiledStatement:
    """The normalize step's read of one ingestion job's parsed raw rows."""
    sql, parameters = _compile(
        job_raw_measurements_query(Session(), _STAND_IN_JOB_ID).statement
    )
    return CompiledStatement(
        shape="raw-job-read",
        request="ingestion normalize step (POST /api/uploads/{upload_id}/ingest)",
        built_by=("app.services.ingestion_pipeline.job_raw_measurements_query",),
        notes=(
            "one job's raw rows, expected to be served by `idx_raw_job_id`",
            "raw rows are job-scoped, so this read carries no workspace predicate",
        ),
        sql=sql,
        parameters=parameters,
    )


def compile_shape(shape: str, options: argparse.Namespace) -> CompiledStatement:
    """Compile one named shape with the caller's request knobs."""
    if shape == "dense-run":
        return dense_run_statement(max_points=options.max_points)
    if shape == "comparison":
        return comparison_statement(
            run_count=options.run_count,
            max_points=options.max_points,
        )
    if shape == "run-list":
        return run_list_statement(
            limit=options.limit,
            offset=options.offset,
            sort=options.sort,
            order=options.order,
        )
    if shape == "raw-job-read":
        return raw_job_read_statement()
    raise ValueError(f"unknown shape: {shape}")


def compile_shapes(shapes: Sequence[str], options: argparse.Namespace):
    """Compile several shapes in the order the baseline record tabulates them."""
    return tuple(compile_shape(shape, options) for shape in shapes)


def _wrapped(label: str, values: Sequence[str]) -> list[str]:
    """Comment-prefixed, wrapped list of bind names for the listing header."""
    joined = ", ".join(values) if values else "(none)"
    return [
        f"--   {line}"
        for line in textwrap.wrap(f"{label}: {joined}", width=92, subsequent_indent="  ")
    ]


def render_listing(statement: CompiledStatement) -> str:
    """Render one shape as redacted evidence: provenance, bind names, and the SQL."""
    rule = "-- " + "-" * 74
    lines = [
        rule,
        f"-- shape:   {statement.shape}",
        f"-- request: {statement.request}",
        "-- built by:",
        *(f"--   {source}" for source in statement.built_by),
    ]
    for note in statement.notes:
        lines.append(f"-- note: {note}")
    lines.append("-- bind parameters (placeholders only; no value is printed):")
    lines.extend(
        _wrapped("private identifiers, supply interactively", statement.identifier_parameters)
    )
    lines.extend(_wrapped("request and product constants", statement.value_parameters))
    lines.append(rule)
    lines.append(f"{statement.sql};")
    return "\n".join(lines)


#: Bind values psql can substitute unquoted, keeping the operand's SQL type.
_NUMERIC_TYPES = (int, float, Decimal)


def _is_numeric(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, _NUMERIC_TYPES)


def _psql_reference(name: str, value: Any) -> str:
    """A psql variable reference that preserves the bind's type when substituted."""
    return f":{name}" if _is_numeric(value) else f":'{name}'"


def _psql_set(name: str, value: Any) -> str:
    r"""One `\set` line. Everything non-numeric is quoted, so spaces survive."""
    if _is_numeric(value):
        return f"\\set {name} {value}"
    if isinstance(value, bool):
        return f"\\set {name} {str(value).lower()}"
    escaped = str(value).replace("\\", "\\\\").replace("'", "\\'")
    return f"\\set {name} '{escaped}'"


def _psql_prompt(name: str) -> str:
    return f"\\prompt 'identifier for {name}: ' {name}"


def _psql_sql(statement: CompiledStatement) -> str:
    return _PLACEHOLDER.sub(
        lambda match: _psql_reference(
            match.group("name"), statement.parameters[match.group("name")]
        ),
        statement.sql,
    )


EXPLAIN_PREFIX = "EXPLAIN (ANALYZE, BUFFERS, WAL, SETTINGS, FORMAT JSON)"


def render_script(statement: CompiledStatement, *, wrap: str) -> str:
    r"""Render one shape as a runnable psql script.

    Private identifiers are `\prompt`ed for, so they are supplied at the keyboard and
    never written to the script, the shell history, or any saved evidence. The
    remaining binds are the caller's own request knobs and the product's constants;
    they are set in the script because a plan captured with different ones would not
    be the plan the record describes. The script is operator input, not evidence:
    a record gets the default listing and the captured plans, never this script.
    """
    body = _psql_sql(statement)
    lines = [
        f"-- {statement.shape}: {statement.request}",
        "-- Generated by scripts/performance/compile_statements.py. Runnable psql input,",
        "-- not evidence: it carries the request constants this plan was compiled for.",
        "-- Identifiers are prompted for and are never written to this file.",
        "",
        *(_psql_prompt(name) for name in statement.identifier_parameters),
        *(
            _psql_set(name, statement.parameters[name])
            for name in statement.value_parameters
        ),
        "",
    ]
    if wrap == "copy":
        copy_statement = f"COPY (\n{body}\n) TO STDOUT;"
        lines.append("-- Output-boundary check: the server converts and streams every row,")
        lines.append("-- and the client discards it. Time this script externally.")
        lines.append(copy_statement)
    else:
        lines.append("-- First execution, then an immediate repeat in the same session.")
        lines.append(f"{EXPLAIN_PREFIX}\n{body};")
        lines.append("")
        lines.append(f"{EXPLAIN_PREFIX}\n{body};")
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--shape",
        choices=(*SHAPES, "all"),
        default="all",
        help="which representative statement to print (default: all)",
    )
    parser.add_argument(
        "--script",
        choices=("explain", "copy"),
        help=(
            "emit a runnable psql script for one shape instead of the redacted"
            " listing: 'explain' captures a first and a repeat plan, 'copy' streams"
            " the selection to a discarded client sink"
        ),
    )
    parser.add_argument("--max-points", type=int, default=DEFAULT_MAX_POINTS)
    parser.add_argument("--run-count", type=int, default=DEFAULT_COMPARISON_RUNS)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--offset", type=int, default=DEFAULT_OFFSET)
    parser.add_argument("--sort", default=DEFAULT_RUN_SORT)
    parser.add_argument("--order", choices=("asc", "desc"), default=DEFAULT_RUN_SORT_ORDER)
    options = parser.parse_args(argv)
    if options.script and options.shape == "all":
        parser.error("--script needs a single --shape")
    if options.max_points < 2:
        parser.error("--max-points must be at least 2")
    if options.run_count < 1:
        parser.error("--run-count must be at least 1")
    return options


def main(argv: Sequence[str] | None = None) -> int:
    """Print the representative statements, or one runnable psql script."""
    options = _parse_args(argv)
    shapes = SHAPES if options.shape == "all" else (options.shape,)
    statements = compile_shapes(shapes, options)
    if options.script:
        print(render_script(statements[0], wrap=options.script))
        return 0
    print("\n\n".join(render_listing(statement) for statement in statements))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
