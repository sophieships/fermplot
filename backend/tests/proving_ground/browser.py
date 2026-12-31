"""Run each lab as the only member of an empty workspace."""

import json
import os
import shutil
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import select

from app.db.test_processes import handle_shutdown, reap_detached_children
from tests import browser_journey
from tests.proving_ground.manifest import CEDEX, load
from tests.proving_ground.score import report

HERE = Path(__file__).resolve().parent


def brief(lab, folder):
    catalog = lab.catalog()
    return dict(
        story=lab.story,
        job=lab.job,
        files=[str(folder / file) for file in lab.files],
        analytes={key: catalog[label].label for key, label in CEDEX.items() if label in catalog},
        requested=[
            dict(
                vessel=f"V{i + 1:02}",
                metric=target.metric,
                unit=target.unit,
                label=catalog[target.metric].label,
                code=catalog[target.metric].code,
            )
            for i in range(lab.vessels)
            for target in lab.answers
        ],
    )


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
        tasks, units, workspaces = [], {}, {}
        for index, name in enumerate(names):
            output = root / name
            if (output / "error.txt").exists():
                continue
            lab = load(output)
            slug = os.environ["PROVING_WORKSPACE"] if external else f"lab-{index + 1}"
            workspaces[name] = slug
            folder = scratch / f"inputs-{index + 1}"
            folder.mkdir()
            for file in lab.files:
                shutil.copyfile(output / "files" / file, folder / file)
            units.update({m.code: m.unit for m in lab.catalog().values() if m.unit and m.code})
            tasks.append(
                dict(
                    email=os.environ["PROVING_EMAIL"] if external else f"{slug}@example.test",
                    workspace=existing_workspace(slug) if external else None,
                    output=str(output),
                    brief=brief(lab, folder),
                )
            )
        config = HERE / "playwright.config.ts"
        extra = dict(
            LAB_TASKS=json.dumps(tasks), LAB_DRIVER=driver.as_uri(), LAB_SCRATCH=str(scratch)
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
                browser_journey.seed_workspaces, workspaces=list(workspaces.values()), units=units
            )
            code = browser_journey.launch(shutdown, scratch, seed, config=config, extra=extra)
        if shutdown.signum is None:
            errors = report(root, names, workspaces)
            if errors:
                return 1
        return shutdown.exit_status(code)
