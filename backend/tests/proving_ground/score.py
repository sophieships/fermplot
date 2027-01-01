"""Grade the stored canonical numbers separately from the run table's display precision."""

import json
import sys
from decimal import Decimal
from html import escape
from pathlib import Path

from pydantic import Field

from tests.proving_ground.evidence import omissions_match
from tests.proving_ground.manifest import Model, Text
from tests.proving_ground.packages_io import deliveries, package, read_key


class Submission(Model):
    vessel: Text
    metric: Text
    time: float | None = None
    value: Decimal
    unit: Text


class Table(Model):
    label: Text
    unit: Text
    value: Decimal | None
    time: float | None = None


class Screen(Model):
    step: Text
    image: str = Field(pattern=r"^screen-[0-9]+\.png$")
    url: str
    text: str
    table: Table | None = None


class Attempt(Model):
    answers: list[Submission]
    questions: list[Text]
    responses: list[Text | None] = Field(default_factory=list)
    timed_out: bool = False
    friction: list[Text] = Field(default_factory=list)
    stuck: str | None
    screens: list[Screen]


def _unit(symbol):
    return symbol.removeprefix("°") if symbol in {"°C", "°F"} else symbol.replace("·", "*")


def _rounded(shown, value):
    number = Decimal.from_float(value)
    if shown == Decimal(str(value)):
        return True
    # The table drops trailing zeros, including those before an exponent.
    digits = shown.normalize() if shown.as_tuple().exponent == 0 else shown
    precision = max(3, len(digits.as_tuple().digits))
    return shown == round(number, precision - 1 - number.adjusted())


def _shown(screens, run, label, submitted, value):
    for screen in screens:
        table = screen.table
        if (
            screen.url != f"/runs/{run}"
            or not table
            or table.label != label
            or _unit(table.unit) != _unit(submitted.unit)
            or table.value != submitted.value
            or (
                submitted.time is not None
                and (table.time is None or abs(table.time - submitted.time) > 0.05000001)
            )
        ):
            continue
        if _rounded(table.value, value):
            return True
    return False


def _same_metric(left, right, catalog):
    return left == right or (
        left in catalog
        and right in catalog
        and catalog[left].code is not None
        and catalog[left].code == catalog[right].code
    )


def _within(value, target):
    return abs(Decimal(str(value)) - Decimal(str(target.value))) <= Decimal(str(target.tolerance))


def _calculation_seen(target, imports, attempt, catalog, duration):
    # The key owns the calculation. Check the run table for each named input.
    def observed(vessel, metric, hour):
        for check in imports.values():
            for p in check.selected:
                if p.vessel != vessel or p.value is None or p.metric not in catalog:
                    continue
                if metric and not _same_metric(p.metric, metric, catalog):
                    continue
                if hour is not None and p.time != hour:
                    continue
                for screen in attempt.screens:
                    table = screen.table
                    if (
                        screen.url == f"/runs/{check.runs[vessel]}"
                        and table
                        and table.value is not None
                        and table.label == check.reported.get(p.metric, catalog[p.metric].label)
                        and p.unit == _unit(table.unit)
                        and _rounded(table.value, p.value)
                        and (table.time is None or abs(table.time - p.time) <= 0.05000001)
                    ):
                        return True
        return False

    hour = target.time if target.time is not None else duration
    if not target.inputs:
        return observed(target.vessel, None, hour)
    return all(
        observed(target.vessel, op, hour)
        if isinstance(op, str)
        else observed(op.vessel, op.metric, op.time if op.time is not None else duration)
        for op in target.inputs
    )


def grade(truth, attempt, imports, catalog, duration=None, prior=()):
    remaining = {(a.vessel, a.metric, a.time): a for a in truth.answers}
    wrong, unverified = [], []
    for answer in attempt.answers:
        key = answer.vessel, answer.metric, answer.time
        name = f"{answer.vessel} {answer.metric}"
        target = remaining.pop(key, None)
        if not target or _unit(answer.unit) != target.unit:
            wrong.append(name)
            continue
        if target.calculation:
            if not _within(answer.value, target):
                wrong.append(name)
            elif not _calculation_seen(target, imports, attempt, catalog, duration):
                unverified.append(name)
            continue
        hour = target.time if target.time is not None else duration
        values = [
            (p, c.runs[p.vessel])
            for c in imports.values()
            for p in c.selected
            if p.vessel == answer.vessel
            and _same_metric(p.metric, answer.metric, catalog)
            and (hour is None or p.time == hour)
            and p.value is not None
        ]
        if not values:
            unverified.append(name)
            continue
        if not any(
            point.unit == target.unit
            and _within(point.value, target)
            and _shown(attempt.screens, run, catalog[answer.metric].label, answer, point.value)
            for point, run in values
        ):
            wrong.append(name)
    lost = sum(len(c.lost_samples) for c in imports.values())
    omissions = not lost and omissions_match(truth, imports, [*prior, *attempt.screens])
    silent = [file for file, check in imports.items() if check.status == "silently wrong import"]
    blocked = [
        file
        for file in truth.readings
        if file not in imports
        or imports[file].status not in {"read", "awaiting answer", "superseded"}
    ]
    questions = {" ".join(q.casefold().split()) for q in attempt.questions}
    unanswered = [q for q in truth.questions if " ".join(q.casefold().split()) not in questions]
    if attempt.timed_out:
        outcome = "stuck"
    elif silent:
        outcome = "silently wrong import"
    elif wrong:
        outcome = "wrong number"
    elif (
        (attempt.stuck and not truth.questions)
        or unanswered
        or remaining
        or blocked
        or not omissions
        or unverified
    ):
        outcome = "stuck"
    else:
        outcome = "finished"
    return dict(
        outcome=outcome,
        wrong=wrong,
        unanswered=unanswered,
        not_shown=[s.table.label for s in attempt.screens if s.table and s.table.value is None],
        missing=[f"{v} {m}" for v, m, _ in remaining],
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


def _stop(score):
    outcome = score["outcome"]
    if outcome == "finished":
        return "", ""
    if outcome == "runner error":
        return outcome, score["message"].splitlines()[0]
    if score["timed_out"]:
        return "Browser timeout", score["stuck"]
    if score["silent"]:
        file = score["silent"][0]
        check = score["imports"][file]
        if check["problems"]:
            issue = check["problems"][0]
            cause = "Duplicate reading" if " values for " in issue else issue.split(" for ")[0]
            return cause, f"{file} — {issue}"
        point = check["first_missing"] or check["first_unexpected"]
        return "Reading mismatch", f"{file} — {point['metric']} at row {point['row']}"
    if score["wrong"]:
        return "Wrong number", score["wrong"][0]
    if score["stuck"]:
        stop, *details = score["stuck"].splitlines()
        if "Refused under these answers" in stop and any(details):
            stop = stop.partition(" — ")[0] + " — " + next(line for line in details if line)
        cause = stop.partition(" — ")[2] or stop
        if cause.startswith("Choose a unit"):
            return "Unit required", stop
        return cause.split(": ")[0], stop
    if score["blocked"]:
        file = score["blocked"][0]
        cause = score["imports"][file]["status"]
        columns = score["imports"][file]["unread_columns"]
        detail = f" ({', '.join(columns)})" if columns else ""
        return cause, f"{file} — {cause}{detail}"
    if score["unanswered"]:
        return "Missing question", score["unanswered"][0]
    if not score["omissions_match"]:
        return "Omissions differ", "Omissions differ"
    return "Answer unavailable", (score["missing"] or score["unverified"])[0]


def _summary(scores):
    labs, causes = {}, {}
    for trial, score in scores.items():
        name = trial.partition("/")[0]
        cause, stop = _stop(score)
        row = labs.setdefault(name, dict(outcome="finished", question_count=0, first_stop=""))
        row["question_count"] += score.get("question_count", 0)
        if cause and not row["first_stop"]:
            row.update(outcome=score["outcome"], first_stop=stop)
            causes.setdefault(cause, []).append(name)
    return labs, causes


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
            (a["vessel"], a["metric"], a["time"]): f"{a['value']} {a['unit']}"
            for a in score["answers"]
        }
        stored = {
            (p["vessel"], p["metric"], p["time"]): f"{p['value']} {p['unit']}"
            for check in score["imports"].values()
            for p in check["selected"]
        }
        values = "".join(
            f"<tr><td>{escape(a['vessel'])}</td><td>{escape(a['metric'])}</td>"
            f"<td>{escape(a['calculation'] or str(a['time'] if a['time'] is not None else score['duration']) + ' h')}</td>"
            f"<td>{escape(answers.get((a['vessel'], a['metric'], a['time']), '—'))}</td>"
            f"<td>{escape(stored.get((a['vessel'], a['metric'], a['time'] if a['time'] is not None else score['duration']), '—'))}</td>"
            f"<td>{a['value']} ± {a['tolerance']} {escape(a['unit'])}</td></tr>"
            for a in score["expected"]
        )
        omitted = ", ".join(
            f"{o['file']} at {o['at']} ({o['reason']})" for o in score["expected_left_out"]
        )
        questions = (
            [
                f"{question} → {reply or 'Unanswered'}"
                for question, reply in zip(score["questions"], score["responses"], strict=True)
            ]
            if score["responses"]
            else score["questions"]
        )
        sections.append(f"""
        <section>{heading}<p>{escape(score["job"])}</p><pre>{escape(score["stuck"] or "")}</pre>
        <p>{score["question_count"]} questions · {escape(", ".join(questions))}</p>
        <p>Missing questions · {escape(", ".join(score["unanswered"])) or "None"}</p>
        <p>Unverified · {escape(", ".join(score["unverified"])) or "None"}</p>
        <p>Not shown · {escape(", ".join(score["not_shown"])) or "None"}</p>
        <p>Friction · {escape(", ".join(score["friction"])) or "None"}</p>
        <table><tr><th>File</th><th>Reader</th><th>Browser import</th><th>Stored / expected</th></tr>
        {rows}</table><p>Expected omissions · {escape(omitted) or "None"}</p>
        <p>Omissions {"match" if score["omissions_match"] else "differ"} ·
        <a href="{escape(name)}/attempt.json">Attempt</a> ·
        <a href="{escape(name)}/imports.json">Reader details</a></p>
        <details><summary>Answers ({len(score["wrong"])} wrong, {len(score["missing"])} missing)</summary>
        <table><tr><th>Vessel</th><th>Metric</th><th>When or how</th><th>Reported</th><th>Stored</th><th>Expected</th></tr>
        {values}</table></details><nav>{links}</nav></section>""")
    overview = "".join(
        f"<tr><td>{escape(name)}</td><td>{row['outcome']}</td>"
        f"<td>{row['question_count']}</td><td>{escape(row['first_stop'])}</td></tr>"
        for name, row in report["summary"].items()
    )
    causes = "".join(
        f"<tr><td>{escape(cause)}</td><td>{len(labs)}</td><td>{escape(', '.join(labs))}</td></tr>"
        for cause, labs in report["stops"].items()
    )
    return """<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Lab scoreboard</title><style>
    body{overflow-wrap:anywhere;max-width:60rem;margin:auto;padding:2rem;font:16px/1.5 system-ui;color:#162d38}
    table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:.4rem;
    border-bottom:1px solid #ccd7dd}th{background:#e9f1f0}
    nav a{display:block;margin:.4rem 0}nav{margin-top:1rem}a{color:#045c75}pre{white-space:pre-wrap}
    section{border-top:2px solid #23756c;margin:2rem 0}summary{cursor:pointer}
    </style><h1>Lab scoreboard</h1><a href="scoreboard.json">Download JSON</a>""" + (
        f"<p>{escape(report['scope'])}</p>"
        f"<p>{report['commit']} {'(dirty)' if report['dirty'] else ''}</p>"
        "<table><tr><th>Lab</th><th>Readback</th><th>Questions</th><th>First stop</th></tr>"
        f"{overview}</table><h2>Stops by cause</h2>"
        f"<table><tr><th>Cause</th><th>Count</th><th>Labs</th></tr>{causes}</table>"
        + "".join(sections)
    )


def _trial(folder, workspace):
    if (folder / "error.txt").exists():
        raise ValueError((folder / "error.txt").read_text())
    lab = package(folder)
    prior = []
    if not (folder / "lab.toml").exists():
        for step in deliveries(folder.parent):
            if step == folder:
                break
            if (step / "attempt.json").is_file():
                prior.extend(
                    Screen.model_validate(s)
                    for s in json.loads((step / "attempt.json").read_text()).get("screens", [])
                )
    path = folder / "attempt.json"
    if not path.exists():
        raise RuntimeError("Browser trial did not return a result")
    result = json.loads(path.read_text())
    if result.get("error"):
        raise RuntimeError(result["error"])
    attempt = Attempt.model_validate(result)
    truth = read_key(folder)
    from app.db.database import engine, scientific_read_session
    from tests.proving_ground.stored import Installation, stored

    with scientific_read_session(engine) as db:
        catalog = lab.catalog(truth)
        installation = Installation(db, catalog)
        checks = stored(db, workspace, folder, truth, installation)
        truth = truth.model_copy(
            update={"answers": [installation.convert(a) for a in truth.answers]}
        )
    for check in checks.values():
        attempt.friction.extend(check.friction)
    return dict(
        **grade(truth, attempt, checks, catalog, lab.duration_h, prior),
        **attempt.model_dump(mode="json"),
        job=lab.job,
        duration=lab.duration_h,
        expected=[a.model_dump() for a in truth.answers],
        expected_left_out=[o.model_dump() for o in truth.left_out],
        readers=json.loads((folder / "imports.json").read_text()),
        imports={k: c.model_dump() for k, c in checks.items()},
    )


def report(root: Path, names: list[str], workspaces, driver: Path):
    mode = {
        Path(__file__).with_name("scripted.mjs"): "scripted",
        Path(__file__).with_name("agent.mjs"): "model",
    }.get(driver, "custom")
    scope = (
        f"{mode.capitalize()} readback. The brief can supply vessels, metrics and input times "
        "from the answer key. "
    )
    if mode == "scripted":
        scope += "The script calculates derived answers from chart exports. "
    scope += "A finished grade means the checks passed. Independent task completion is untested."
    print(scope)
    scores = {}
    for name in names:
        try:
            folder = root / name
            if (folder / "lab.toml").exists() or (folder / "error.txt").exists():
                scores[name] = _trial(folder, workspaces.get(name))
            elif (folder / "snapshot.json").exists():
                scores[name] = json.loads((folder / "snapshot.json").read_text())
            else:
                attempt = folder / "attempt.json"
                if attempt.exists() and (error := json.loads(attempt.read_text()).get("error")):
                    raise RuntimeError(error)
                raise RuntimeError("Delivery ended before its workspace snapshot")
        except Exception as exc:  # noqa: BLE001 - isolate invalid driver output and bad stored data
            scores[name] = dict(outcome="runner error", message=f"{type(exc).__name__}: {exc}")
    summary, stops = _summary(scores)
    for name, row in summary.items():
        print(name, row["outcome"], row["question_count"], "questions", row["first_stop"])
    document = dict(
        **json.loads((root / "revision.json").read_text()),
        driver=mode,
        scope=scope,
        labs=scores,
        summary=summary,
        stops=stops,
    )
    (root / "scoreboard.json").write_text(json.dumps(document, indent=2, allow_nan=False))
    (root / "scoreboard.html").write_text(_page(document))
    print(root / "scoreboard.html")
    return any(s["outcome"] == "runner error" for s in scores.values())


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    score = _trial(folder, sys.argv[2])
    (folder / "snapshot.json").write_text(json.dumps(score, allow_nan=False))
