"""Convention and experiment data for analysis plan and Effects API tests."""

import shutil
from dataclasses import dataclass, replace
from itertools import product
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.engines import create_utc_engine
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import MeasurementChannel, MeasurementType, Run
from app.services.measurement_channels import write_generation_channels
from app.services.pilot_catalogue_plans import register_pilot_plan
from tests import database_snapshots
from tests.delegated_fixtures import VIEWER, VIEWER_USER_ID, _seed_member
from tests.response_fixtures import _etag, _put_responses, _versions, response_job_loop
from tests.retained_execution_fixtures import (
    RESTORED_SCALAR,
    attach_retained_source,
    build_scalar_fixture,
    restored_scalar,
    retained_run,
    scalar_environment,
)
from tests.scientific_read_fixtures import unpack_channel_points
from tests.test_study_effects_reference import _fixture


def insert_convention_version_three(engine):
    with engine.begin() as connection:
        connection.exec_driver_sql("""
            INSERT INTO analysis_convention_versions (version, document, document_digest, reason, actor_name)
            SELECT 3, document, document_digest, 'Reviewed again', 'Reviewer'
            FROM analysis_convention_versions WHERE version = 2
        """)


def add_other_response(study, experiment, *, primary, method=None):
    spec = _versions(study.client, study.experiment_id)["Peak"]["active_spec"]["spec"]
    if method is not None:
        spec["calculation"]["method"] = method
    saved = _put_responses(
        study.client,
        experiment,
        {
            "responses": [
                {
                    "label": "Other response",
                    "position": 1 if primary else 2,
                    "is_primary": primary,
                    "spec": spec,
                }
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    return _versions(study.client, experiment)["Other response"]["id"]


def set_retained_peak(db, run_id, value, *, hours=1):
    channels = db.scalars(
        select(MeasurementChannel)
        .where(MeasurementChannel.run_id == run_id)
        .order_by(MeasurementChannel.chunk_no)
    ).all()
    assert channels
    job_id = channels[0].ingestion_job_id
    points = unpack_channel_points(channels)
    updated = [
        replace(point, value_numeric=float(value)) if point.time_hours == hours else point
        for point in points
    ]
    assert any(point.time_hours == hours for point in points)
    db.execute(
        delete(MeasurementChannel)
        .where(MeasurementChannel.run_id == run_id)
        .execution_options(synchronize_session=False)
    )
    write_generation_channels(db, job_id, updated)
    db.flush()


def set_retained_quality(db, run_id, quality: str, *, hours=None):
    channels = db.scalars(
        select(MeasurementChannel)
        .where(MeasurementChannel.run_id == run_id)
        .order_by(MeasurementChannel.chunk_no)
    ).all()
    assert channels
    job_id = channels[0].ingestion_job_id
    points = unpack_channel_points(channels)
    updated = [
        replace(point, quality=quality) if hours is None or point.time_hours == hours else point
        for point in points
    ]
    db.execute(
        delete(MeasurementChannel)
        .where(MeasurementChannel.run_id == run_id)
        .execution_options(synchronize_session=False)
    )
    write_generation_channels(db, job_id, updated)
    db.flush()


def refresh_effects_reference(study, name):
    refresh_effects_values(study, [unit["response"] for unit in _fixture(name)["inputs"]["units"]])


def refresh_effects_values(study, values):
    with Session(study.engine) as db:
        for run_id, value in zip(study.run_ids, values, strict=True):
            set_retained_peak(db, run_id, value)
        db.commit()
    study.refresh(study.run_ids)


@dataclass(frozen=True)
class StudyCase:
    """A study design and the results it already holds when a test receives it.

    ``values`` names a reference data set, or lists one peak per run, and makes the Peak
    results current over it. ``"seeded"`` keeps the readings every run starts with.
    ``other`` also defines ``Other response`` and makes its results current.
    """

    variant: str = "raw"
    objective: str = "descriptive"
    values: str | tuple[float, ...] | None = None
    other: bool = False


# About 20 MB each, and enough for every study the Effects files share: rebuilding one can
# cost 15 response jobs.
_KEPT_STUDIES = 40


def _study_case(param) -> StudyCase:
    if isinstance(param, StudyCase):
        return param
    return StudyCase(*param) if isinstance(param, tuple) else StudyCase(param)


def _study_source(request):
    """Start a test that uses ``study`` from a snapshot of its case.

    This runs before the test's own database fixtures, so nothing they write can reach the
    snapshot, and the first test starts from the same restored copy as the last.
    """
    if getattr(request.module, "study", None) is not study or "study" not in request.fixturenames:
        return None
    params = request.node.callspec.params if hasattr(request.node, "callspec") else {}
    if "scalar_fixture" in params:
        return None
    snapshot = _prepared_study(request, _study_case(params.get("study", "raw")))
    request.node.stash[RESTORED_SCALAR] = snapshot
    return snapshot.database


database_snapshots.DATABASE_SOURCES.append(_study_source)


def _prepared_study(request, case):
    """Return the snapshot of ``case``, building the ones it extends that are missing."""
    missing = []
    parent = None
    step = case
    while step is not None:
        parent = database_snapshots.find(("study", step))
        if parent is not None:
            break
        missing.append(step)
        step = _extended_case(step)
    if not missing:
        return parent

    database = request.getfixturevalue("guarded_database")
    request.getfixturevalue("reset_guarded_database")(parent.database if parent else None)
    make_directory = request.getfixturevalue("tmp_path_factory").mktemp
    root = make_directory("study")
    engine = create_utc_engine(database.database_url)
    with pytest.MonkeyPatch.context() as patch:
        scalar_environment(patch)
        fixture = (
            restored_scalar(parent, engine, root) if parent else build_scalar_fixture(engine, root)
        )
        client = request.getfixturevalue("api_client")(principal=fixture.actor, lifespan=False)
        api = _restored_study(parent, fixture, client) if parent else None
        for step in reversed(missing):
            if api is None:
                api = _build_study(fixture, client, step.variant, step.objective)
            else:
                _extend_study(api, step)
            if step.values is None and step != case:
                continue  # Rebuilding a study without results costs little more than a copy.
            engine.dispose()
            parent = database_snapshots.take(
                ("study", step),
                working=database,
                files=shutil.copytree(root, make_directory("snapshot"), dirs_exist_ok=True),
                state=SimpleNamespace(
                    scalar=fixture,
                    experiment_id=api.experiment_id,
                    run_ids=tuple(api.run_ids),
                    reference_id=api.reference_id,
                ),
                limit=_KEPT_STUDIES,
            )
    return parent


def _extended_case(case):
    """Return the case ``case`` adds one step to, or None for a study without results.

    A result does not depend on the objective, so every objective shares one computation.
    """
    if case.other:
        return replace(case, other=False)
    if case.values is None:
        return None
    if case.objective != "descriptive":
        return replace(case, objective="descriptive")
    return replace(case, values=None)


def _extend_study(api, case):
    if case.other:
        add_other_response(api, api.experiment_id, primary=False)
        api.refresh(api.run_ids, "Other response")
    elif case.objective != "descriptive":
        peak = _versions(api.client, api.experiment_id)["Peak"]["id"]
        api.write("PUT", "/responses", {"responses": [{"id": peak, "objective": case.objective}]})
    elif case.values == "seeded":
        api.refresh(api.run_ids)
    elif isinstance(case.values, str):
        refresh_effects_reference(api, case.values)
    else:
        refresh_effects_values(api, case.values)


def _restored_study(snapshot, fixture, client):
    api = study_api(fixture, client, snapshot.state.experiment_id)
    api.run_ids = list(snapshot.state.run_ids)
    api.reference_id = snapshot.state.reference_id
    return api


@pytest.fixture
def study(scalar_fixture, api_client, request):
    """Return the study named by the parameter: a variant, or the fields of a ``StudyCase``."""
    client = api_client(principal=scalar_fixture.actor)
    snapshot = request.node.stash.get(RESTORED_SCALAR, None)
    if snapshot is not None:
        return _restored_study(snapshot, scalar_fixture, client)
    case = _study_case(getattr(request, "param", "raw"))
    assert case.values is None and not case.other, "results come only from a snapshot"
    return _build_study(scalar_fixture, client, case.variant, case.objective)


def _build_study(fixture, client, variant, objective):
    factorial = variant in ("factorial", "screening", "mixed", "unexecuted-cell")
    saturated = variant in ("lenth", "lenth-log", "lenth-lost")
    quadratic = variant in ("quadratic", "quadratic-saturated")
    reference_name = {
        "box-behnken": "F",
        "central-composite": "E",
        "central-composite-repeated-axial": "E",
        "blocked-composite": "E2",
        "c12": "C12",
    }.get(variant)
    reference_design = _fixture(reference_name)["inputs"] if reference_name else None
    categorical = {"Feed": {"2": "low:light", "10": "high:light"}} if variant == "mixed" else {}
    comparison_levels = {
        "blocked-categorical": 12,
        "wide-categorical": 40,
        "numeric-nine": 9,
        "numeric-near-budget": 57,
        "blocked-budget": 60,
    }.get(variant)
    names = (
        [item["name"] for item in reference_design["factors"]]
        if reference_design
        else list("ABCDEFG")
        if saturated
        else (["Dose", "Feed"] if factorial or variant == "grid" else ["Dose"])
    )
    absent = 3 if variant == "unexecuted-cell" else None
    blocks = None
    if reference_design:
        settings = [row["levels"] for row in reference_design["units"]]
        if variant == "blocked-composite":
            blocks = [row["block"] for row in reference_design["units"]]
        if variant in ("central-composite", "central-composite-repeated-axial"):
            absent = 4
            if variant == "central-composite-repeated-axial":
                settings.append(settings[absent])
        midpoint = ["1.95", "0.35"] if len(names) == 2 else ["1.95", "0.35", "3.75"]
        centers = {i for i, row in enumerate(settings) if row == midpoint}
    elif saturated:
        settings = [
            ["2" if (index & column).bit_count() % 2 else "1" for column in range(1, 8)]
            for index in range(8)
        ]
        absent = 0 if variant == "lenth-lost" else None
        centers = set()
    elif variant == "replicate-review":
        settings = [["A"], ["A"], ["A"], ["B"], ["B"]]
        categorical = {"Dose": {"A": "A", "B": "B"}}
        centers = set()
    elif variant == "categorical-factorial":
        names = ["Dose", "Feed"]
        settings = list(product(("A", "B"), repeat=2)) * 2
        categorical = {name: {"A": "A", "B": "B"} for name in names}
        centers = set()
    elif variant == "grid":
        settings = list(product(("1", "2", "3"), repeat=2))
        centers = {4}
    elif comparison_levels is not None:
        categories = variant in ("blocked-categorical", "wide-categorical", "blocked-budget")
        levels = [
            f"Level {index:02}" if categories else str(index**2)
            for index in range(comparison_levels)
        ]
        replicates = {"blocked-categorical": 4, "numeric-near-budget": 1, "blocked-budget": 1}.get(
            variant, 2
        )
        settings = [[level] for level in levels for _ in range(replicates)]
        if categories:
            categorical = {"Dose": {level: level for level in levels}}
        if variant == "blocked-budget":
            settings.extend([[levels[1]], [levels[0]]])
            blocks = [f"B{i % 2 + 1}" for i in range(len(settings))]
        elif variant == "blocked-categorical":
            blocks = [
                "B1" if position < 1 + 2 * (level % 2) else "B2"
                for level in range(comparison_levels)
                for position in range(replicates)
            ]
            absent = 4
        centers = set()
    elif variant == "replicated-quadratic":
        settings = [[level] for level in ("-1", "0", "1") for _ in range(2)]
        centers = {2, 3}
    elif quadratic:
        settings = [[value] for value in ("2", "10", "6", "2")]
        if variant == "quadratic-saturated":
            settings.pop()
        centers = {2}
    else:
        settings = [
            ["10" if i & bit else "2" for bit in ((2, 1) if factorial else (2,))]
            for i in range(8 if variant == "factorial" else 4)
        ]
        centers = set()
    bound = [i for i in range(len(settings)) if i != absent]
    created = client.post(
        "/api/experiments",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Dose study", "experiment_type": "optimization"},
    )
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(fixture.engine) as db:
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
        db.get_one(Run, fixture.run_id).experiment_id = experiment_id
        flasks = [
            retained_run(db, metric, name=f"Flask {index}", experiment_id=experiment_id)
            for index in range(len(bound) - 1)
        ]
        for flask in flasks:
            attach_retained_source(db, flask, fixture.root, quota=False)
        reference = Run(workspace_id=DEVELOPMENT_SANDBOX_ID, name="Reference", status="completed")
        db.add(reference)
        register_pilot_plan(db, plan=fixture.plan, operator="test-effects", activate=True)
        _seed_member(
            db,
            user_id=VIEWER_USER_ID,
            email=VIEWER,
            name="Viewer",
            role="viewer",
            password="unused",
        )
        db.commit()
        run_ids = [fixture.run_id, *(flask.id for flask in flasks)]
        reference_id = reference.id

    api = study_api(fixture, client, experiment_id)
    api.run_ids = run_ids
    api.reference_id = reference_id
    api.write(
        "POST",
        "/runs",
        {
            "bindings": [
                {
                    "run_id": str(run_id),
                    "unit": {
                        "position": index + 1,
                        "sample_role": "treatment",
                        "design_role": "center_point" if index in centers else "factorial",
                        "replicate_kind": "independent",
                        **({"block_label": blocks[index]} if blocks is not None else {}),
                    },
                }
                for index, run_id in zip(bound, run_ids, strict=True)
            ]
        },
    )
    if absent is not None:
        api.write(
            "PUT",
            "/design-units",
            {
                "units": [
                    {
                        "position": absent + 1,
                        "sample_role": "treatment",
                        "design_role": "factorial",
                        "replicate_kind": "independent",
                        **({"block_label": blocks[absent]} if blocks is not None else {}),
                    }
                ]
            },
        )
    api.write(
        "PUT",
        "/factors",
        {
            "factors": [
                {
                    "name": name,
                    "position": position,
                    **(
                        {"kind": "categorical", "levels": list(categorical[name].values())}
                        if name in categorical
                        else {"kind": "numeric", "dimensionless": True}
                    ),
                }
                for position, name in enumerate(names, start=1)
            ]
        },
    )
    factors = client.get(api.root + "/factors").json()["factors"]
    api.write(
        "PUT",
        "/conditions",
        {
            "assignments": [
                {
                    "unit_id": unit["id"],
                    "factor_id": factor["id"],
                    "kind": "planned",
                    **(
                        {"value_categorical": categorical[factor["name"]][level]}
                        if factor["name"] in categorical
                        else {"value_numeric": level}
                    ),
                }
                for unit in client.get(
                    api.root + "/design-units", params={"limit": len(settings)}
                ).json()["units"]
                for factor, level in zip(factors, settings[unit["position"] - 1], strict=True)
            ]
        },
    )
    api.write(
        "POST",
        "/reference-runs",
        {"run_id": str(reference_id), "label": "Reference", "position": 1},
    )
    scale = "log" if variant in ("log", "lenth-log") else "raw"
    define_peak(api, fixture, objective, scale)
    return api


def define_peak(api, fixture, objective, scale):
    spec = fixture.spec.model_dump(mode="json")
    spec["calculation"]["method"] = "max:v1"
    defined = _put_responses(
        api.client,
        api.experiment_id,
        {
            "responses": [
                {
                    "label": "Peak",
                    "position": 1,
                    "is_primary": True,
                    "objective": objective,
                    "spec": spec,
                    "analysis_scale": scale,
                },
            ]
        },
    )
    assert defined.status_code == 200, defined.text


def study_api(fixture, client, experiment_id):
    root = f"/api/experiments/{experiment_id}"

    def write(method, path, body, status=200):
        payload = body
        if isinstance(body, dict) and "change_reason" not in body:
            if method == "PUT" and path == "/analysis-plan":
                payload = {**body, "change_reason": "protocol_update"}
            elif (
                method == "POST"
                and path == "/transitions"
                and body.get("action") in {"archive", "restore", "reopen"}
            ):
                payload = {**body, "change_reason": "cleanup"}
            elif (
                method == "PUT"
                and path == "/responses"
                and any(
                    isinstance(item, dict) and item.get("id") is not None
                    for item in body.get("responses", ())
                )
            ):
                payload = {**body, "change_reason": "correction"}
        answered = client.request(
            method,
            root + path,
            json=payload,
            headers={
                "Idempotency-Key": str(uuid4()),
                "If-Match": _etag(client, experiment_id),
            },
        )
        assert answered.status_code == status, answered.text

    def queue_refresh(runs, label="Peak"):
        version_id = _versions(client, experiment_id)[label]["active_spec"]["id"]
        write(
            "POST",
            "/responses/refresh",
            {
                "run_ids": [str(run) for run in runs],
                "spec_version_ids": [version_id],
                "retry_failed": False,
            },
            status=202,
        )

    def refresh(runs, label="Peak"):
        queue_refresh(runs, label)
        loop = response_job_loop(fixture.engine, fixture.root)
        assert [loop.run_once() for _ in range(len(runs) + 1)] == [True] * len(runs) + [False]

    def effects():
        answered = client.get(root + "/effects")
        assert answered.status_code == 200, answered.text
        (entry,) = answered.json()["responses"]
        return entry

    return SimpleNamespace(
        client=client,
        engine=fixture.engine,
        experiment_id=experiment_id,
        root=root,
        write=write,
        queue_refresh=queue_refresh,
        refresh=refresh,
        effects=effects,
    )


@pytest.fixture
def enable_effects_artifacts(monkeypatch):
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "true")


def effects_artifact_spec(study, **overrides):
    return {
        "kind": "effects:v1",
        "title": "Peak effects",
        "experiment_id": str(study.experiment_id),
        "response_id": study.effects()["response_id"],
        **overrides,
    }
