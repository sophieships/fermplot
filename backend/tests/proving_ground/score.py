"""Grade the stored canonical numbers separately from the run table's display precision."""

import json
from decimal import Decimal
from html import escape
from pathlib import Path

from pydantic import Field

from tests.proving_ground.generate import Truth
from tests.proving_ground.manifest import Model, Text, load


class Submission(Model):
    vessel: Text
    metric: Text
    value: Decimal
    unit: Text


class Table(Model):
    label: Text
    unit: Text
    value: Decimal | None


class Screen(Model):
    step: Text
    image: str = Field(pattern=r"^screen-[0-9]+\.png$")
    url: str
    text: str
    table: Table | None = None


class Attempt(Model):
    answers: list[Submission]
    questions: list[Text]
    friction: list[Text] = Field(default_factory=list)
    stuck: str | None
    screens: list[Screen]


def _unit(symbol):
    return symbol.removeprefix("°") if symbol in {"°C", "°F"} else symbol.replace("·", "*")


def _shown(screens, run, label, submitted, value):
    for screen in screens:
        table = screen.table
        if (
            screen.url != f"/runs/{run}"
            or not table
            or table.label != label
            or _unit(table.unit) != _unit(submitted.unit)
            or table.value != submitted.value
        ):
            continue
        number = Decimal(str(value))
        half_digit = Decimal("0.5").scaleb(number.adjusted() - 3) if number else 0
        if abs(table.value - number) <= half_digit:
            return True
    return False


def grade(truth, attempt, imports, catalog):
    remaining = {(a.vessel, a.metric): a for a in truth.answers}
    wrong, unverified = [], []
    for answer in attempt.answers:
        key = answer.vessel, answer.metric
        name = " ".join(key)
        target = remaining.pop(key, None)
        if not target or _unit(answer.unit) != target.unit:
            wrong.append(name)
            continue
        values = [
            (p, c.runs[p.vessel])
            for c in imports.values()
            for p in c.harvest
            if (p.vessel, p.metric) == key and p.value is not None
        ]
        if not values:
            unverified.append(name)
            continue
        for point, run in values:
            if point.unit != target.unit or abs(
                Decimal(str(point.value)) - Decimal(str(target.value))
            ) > Decimal(str(target.tolerance)):
                wrong.append(name)
                break
            if not _shown(attempt.screens, run, catalog[answer.metric].label, answer, point.value):
                wrong.append(name)
                break
    omitted = {(file, row) for file, check in imports.items() for row in check.unread}
    lost = sum(len(c.lost_samples) for c in imports.values())
    omissions = not lost and omitted == {(o.file, o.at) for o in truth.left_out}
    silent = [file for file, check in imports.items() if check.status == "silently wrong import"]
    blocked = [
        file for file in truth.readings if file not in imports or imports[file].status != "read"
    ]
    if silent:
        outcome = "silently wrong import"
    elif wrong:
        outcome = "wrong number"
    elif attempt.stuck or remaining or blocked or not omissions or unverified:
        outcome = "stuck"
    else:
        outcome = "finished"
    return dict(
        outcome=outcome,
        wrong=wrong,
        not_shown=[s.table.label for s in attempt.screens if s.table and s.table.value is None],
        missing=[" ".join(k) for k in remaining],
        unverified=unverified,
        omissions_match=omissions,
        lost_sample_ids=lost,
        silent=silent,
        blocked=blocked,
        question_count=len(attempt.questions),
    )


def _evidence(check):
    notes = list(check["problems"])
    for kind in ("missing", "unexpected"):
        if point := check["first_" + kind]:
            notes.append(
                f"{check[kind]} {kind}, first at row {point['row']} · "
                f"{point['metric']} {point['value']} {point['unit'] or ''}"
            )
    for reason, count in check["withheld"].items():
        notes.append(f"{count} withheld ({reason})")
    if check["lost_samples"]:
        notes.append(f"{len(check['lost_samples'])} lost sample IDs")
    if check["unread"]:
        notes.append("Unread " + ", ".join(check["unread"]))
    return "<br>".join(escape(note) for note in notes)


def _page(report):
    sections = []
    for name, score in report["labs"].items():
        heading = f"<h2>{escape(name)} · {score['outcome']}</h2>"
        if score["outcome"] == "runner error":
            sections.append(f"<section>{heading}<pre>{escape(score['message'])}</pre></section>")
            continue
        links = "".join(
            f'<a href="{escape(name)}/{screen["image"]}">{escape(screen["step"])}</a>'
            for screen in score["screens"]
        )
        rows = "".join(
            f"<tr><td>{escape(file)}</td><td>{escape(score['readers'].get(file, {}).get('status', '—'))}</td>"
            f"<td>{escape(check['status'])}<br>{_evidence(check)}</td>"
            f"<td>{check['read']} / {check['expected']}</td></tr>"
            for file, check in score["imports"].items()
        )
        answers = {
            (a["vessel"], a["metric"]): f"{a['value']} {a['unit']}" for a in score["answers"]
        }
        stored = {
            (p["vessel"], p["metric"]): f"{p['value']} {p['unit']}"
            for check in score["imports"].values()
            for p in check["harvest"]
        }
        values = "".join(
            f"<tr><td>{escape(a['vessel'])}</td><td>{escape(a['metric'])}</td>"
            f"<td>{escape(answers.get((a['vessel'], a['metric']), '—'))}</td>"
            f"<td>{escape(stored.get((a['vessel'], a['metric']), '—'))}</td>"
            f"<td>{a['value']} ± {a['tolerance']} {escape(a['unit'])}</td></tr>"
            for a in score["expected"]
        )
        omitted = ", ".join(
            f"{o['file']} at {o['at']} ({o['reason']})" for o in score["expected_left_out"]
        )
        sections.append(f"""
        <section>{heading}<p>{escape(score["job"])}</p><pre>{escape(score["stuck"] or "")}</pre>
        <p>{score["question_count"]} questions · {escape(", ".join(score["questions"]))}</p>
        <p>Not shown · {escape(", ".join(score["not_shown"])) or "None"}</p>
        <p>Friction · {escape(", ".join(score["friction"])) or "None"}</p>
        <table><tr><th>File</th><th>Reader</th><th>Browser import</th><th>Stored / expected</th></tr>
        {rows}</table><p>Expected omissions · {escape(omitted) or "None"}</p>
        <p>Omissions {"match" if score["omissions_match"] else "differ"} ·
        <a href="{escape(name)}/attempt.json">Attempt</a> ·
        <a href="{escape(name)}/imports.json">Reader details</a></p>
        <details><summary>Answers ({len(score["wrong"])} wrong, {len(score["missing"])} missing)</summary>
        <table><tr><th>Vessel</th><th>Metric</th><th>Reported</th><th>Stored</th><th>Expected</th></tr>
        {values}</table></details><nav>{links}</nav></section>""")
    return """<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Lab scoreboard</title><style>
    body{overflow-wrap:anywhere;max-width:60rem;margin:auto;padding:2rem;font:16px/1.5 system-ui;color:#162d38}
    table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:.4rem;
    border-bottom:1px solid #ccd7dd}th{background:#e9f1f0}
    nav a{display:block;margin:.4rem 0}nav{margin-top:1rem}a{color:#045c75}pre{white-space:pre-wrap}
    section{border-top:2px solid #23756c;margin:2rem 0}summary{cursor:pointer}
    </style><h1>Lab scoreboard</h1><a href="scoreboard.json">Download JSON</a>""" + (
        f"<p>{report['commit']} {'(dirty)' if report['dirty'] else ''}</p>" + "".join(sections)
    )


def _trial(folder, workspace):
    if (folder / "error.txt").exists():
        raise ValueError((folder / "error.txt").read_text())
    lab = load(folder)
    truth = Truth.model_validate_json((folder / "truth.json").read_bytes())
    path = folder / "attempt.json"
    if not path.exists():
        raise RuntimeError("Browser trial timed out or did not return a result")
    result = json.loads(path.read_text())
    if result.get("error"):
        raise RuntimeError(result["error"])
    attempt = Attempt.model_validate(result)
    from app.db.database import engine, scientific_read_session
    from tests.proving_ground.stored import Installation, stored

    with scientific_read_session(engine) as db:
        catalog = lab.catalog()
        installation = Installation(db, catalog)
        checks = stored(db, workspace, folder, truth, installation)
        truth = truth.model_copy(
            update={"answers": [installation.convert(a) for a in truth.answers]}
        )
    for check in checks.values():
        attempt.friction.extend(check.friction)
    return dict(
        **grade(truth, attempt, checks, catalog),
        **attempt.model_dump(mode="json"),
        job=lab.job,
        expected=[a.model_dump() for a in truth.answers],
        expected_left_out=[o.model_dump() for o in truth.left_out],
        readers=json.loads((folder / "imports.json").read_text()),
        imports={k: c.model_dump() for k, c in checks.items()},
    )


def report(root: Path, names: list[str], workspaces):
    scores = {}
    for name in names:
        try:
            scores[name] = _trial(root / name, workspaces.get(name))
        except Exception as exc:  # noqa: BLE001 - isolate invalid driver output and bad stored data
            scores[name] = dict(outcome="runner error", message=f"{type(exc).__name__}: {exc}")
        print(name, scores[name]["outcome"], scores[name].get("message", "")[:160])
    document = dict(**json.loads((root / "revision.json").read_text()), labs=scores)
    (root / "scoreboard.json").write_text(json.dumps(document, indent=2, allow_nan=False))
    (root / "scoreboard.html").write_text(_page(document))
    print(root / "scoreboard.html")
    return any(s["outcome"] == "runner error" for s in scores.values())
