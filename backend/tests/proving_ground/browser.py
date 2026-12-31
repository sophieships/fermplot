"""Run each lab as the only member of an empty workspace."""

import json
import os
import shutil
import sys
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import select

from app.db.seeds.metrics import get_metrics
from app.db.test_processes import handle_shutdown, reap_detached_children
from tests import browser_journey
from tests.proving_ground.manifest import CEDEX
from tests.proving_ground.packages_io import deliveries, package, read_key
from tests.proving_ground.score import report

HERE = Path(__file__).resolve().parent


def brief(lab, folder, truth=None):
    catalog = lab.catalog(truth)
    targets = (
        [(a.vessel, a) for a in truth.answers]
        if truth is not None
        else [(v, t) for v in lab.names for t in lab.answers]
    )
    requested = []
    for vessel, target in targets:
        metric = catalog[target.metric]
        request = dict(
            vessel=vessel,
            metric=target.metric,
            unit=target.unit,
            label=metric.label,
            code=metric.code,
        )
        if target.time is not None and not (truth and truth.private_inputs):
            request["time"] = target.time
        if target.calculation:
            request["calculation"] = target.calculation
            if not (truth and truth.private_inputs):
                for job in lab.sample_jobs:
                    if job.metric == target.metric and job.window_h[1] == target.time:
                        request["method"] = job.method
                request["inputs"] = target.model_dump()["inputs"]
                for item in request["inputs"]:
                    if isinstance(item, dict):
                        source = catalog[item["metric"]]
                        item.update(code=source.code, label=source.label, unit=source.unit)
        requested.append(request)
    names = [name for name in lab.files if (folder / name).is_file()]
    vessels = {}
    for name in names:
        if truth and truth.questions:
            continue
        labels = (
            {
                p.vessel
                for f, points in truth.readings.items()
                if Path(f).name == name
                for p in points
            }
            if truth
            else set()
        )
        if len(labels) == 1:
            vessels[name] = next(iter(labels))
        elif lab.files[name].vessel:
            vessels[name] = lab.files[name].vessel
    return dict(
        story=lab.story,
        job=lab.job,
        files=[str(folder / name) for name in names],
        vessels=vessels,
        channels={name: metric.label for name, metric in lab.catalog().items() if metric.code},
        analytes={key: catalog[label].label for key, label in CEDEX.items() if label in catalog},
        requested=requested,
    )


def build_tasks(root, names, scratch, external):
    tasks, units, workspaces, trials = [], {}, {}, []
    seeded = {m["code"] for m in get_metrics()}
    for index, name in enumerate(names):
        outputs = deliveries(root / name)
        slug = os.environ["PROVING_WORKSPACE"] if external else f"lab-{index + 1}"
        for output in outputs:
            trial = str(output.relative_to(root))
            trials.append(trial)
            if (output / "error.txt").exists():
                continue
            try:
                lab = package(output)
                truth = read_key(output)
                folder = scratch / f"inputs-{len(trials)}"
                folder.mkdir()
                for file in (output / "files").iterdir():
                    if file.name not in lab.files:
                        raise ValueError(f"Unknown file {file.name}")
                    shutil.copyfile(file, folder / file.name)
                task = brief(lab, folder, truth)
                if not task["files"]:
                    raise ValueError("A delivery needs at least one input file")
                workspace = existing_workspace(slug) if external else None
                units.update(
                    {
                        m.code: m.unit
                        for m in lab.catalog(truth).values()
                        if m.unit and m.code in seeded
                    }
                )
            except Exception as exc:  # noqa: BLE001 - isolate malformed lab inputs
                (output / "error.txt").write_text(f"{type(exc).__name__}: {exc}")
                continue
            workspaces[trial] = slug
            tasks.append(
                dict(
                    email=os.environ["PROVING_EMAIL"] if external else f"{slug}@example.test",
                    workspace=workspace,
                    output=str(output),
                    brief=task,
                    checkpoint=slug if output != root / name else None,
                )
            )
    return tasks, units, workspaces, trials


def existing_workspace(slug):
    from app.db.database import SessionLocal
    from app.models.domain import Run, Workspace

    with SessionLocal() as db:
        workspace = db.scalars(select(Workspace).where(Workspace.slug == slug)).one()
        if db.scalar(select(Run.id).where(Run.workspace_id == workspace.id).limit(1)):
            raise ValueError("Choose an empty workspace for a lab trial")
        return str(workspace.id)


def run(root, names, driver, agent):
    external = bool(os.getenv("PROVING_URL") or os.getenv("PROVING_DATABASE_URL"))
    if external:
        if not all(
            os.getenv(key)
            for key in (
                "PROVING_URL",
                "PROVING_DATABASE_URL",
                "PROVING_EMAIL",
                "PROVING_PASSWORD",
                "PROVING_WORKSPACE",
            )
        ):
            raise ValueError(
                "Running installs need a URL, database URL, email, password and workspace"
            )
        if len(names) != 1:
            raise ValueError("Select one LAB for the empty workspace on the running install")
        os.environ["DATABASE_URL"] = os.environ["PROVING_DATABASE_URL"]
    elif not os.getenv("FERMPLOT_TEST_DATABASE_OWNER"):
        raise RuntimeError("Run with make proving-ground")
    with (
        handle_shutdown() as shutdown,
        TemporaryDirectory(prefix="fermplot-labs-") as temp,
        reap_detached_children(),
    ):
        scratch = Path(temp).resolve()
        tasks, units, workspaces, trials = build_tasks(root, names, scratch, external)
        config = HERE / "playwright.config.ts"
        instructions = scratch / "tasks.json"
        instructions.write_text(json.dumps(tasks))
        extra = dict(
            LAB_TASKS=str(instructions),
            LAB_DRIVER=driver.as_uri(),
            LAB_SCRATCH=str(scratch),
            LAB_PYTHON=sys.executable,
        )
        if agent:
            extra.update(
                LAB_AGENT=str(agent.resolve(strict=True)), LAB_DRIVER=(HERE / "agent.mjs").as_uri()
            )
        if not tasks:
            code = 1
        elif external:
            env = dict(
                os.environ,
                **extra,
                BACKEND_URL="",
                BROWSER_FRONTEND_ORIGIN=os.environ["PROVING_URL"],
                BROWSER_JOURNEY_PASSWORD=os.environ["PROVING_PASSWORD"],
            )
            code = browser_journey.playwright(shutdown, env, config)
        else:
            extra["RATE_LIMIT_LOGIN"] = f"{max(10, len(tasks))}/minute"
            seed = partial(
                browser_journey.seed_workspaces,
                workspaces=list(dict.fromkeys(workspaces.values())),
                units=units,
            )
            code = browser_journey.launch(shutdown, scratch, seed, config=config, extra=extra)
        if shutdown.signum is None:
            errors = report(root, trials, workspaces)
            if errors:
                return 1
        return shutdown.exit_status(code)
