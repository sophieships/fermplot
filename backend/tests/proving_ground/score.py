"""Compare submitted results with simulator truth and the stored imports."""

import json
from collections import Counter
from decimal import Decimal
from html import escape
from pathlib import Path

from pydantic import Field

from tests.proving_ground.generate import Truth
from tests.proving_ground.imports import Check
from tests.proving_ground.manifest import Model, Omission, Text, load


class Submission(Model):
    vessel: Text
    metric: Text
    value: float
    unit: Text


class Screen(Model):
    step: Text
    image: str = Field(pattern=r"^screen-[0-9]+\.png$")
    url: str
    text: str


class Attempt(Model):
    answers: list[Submission]
    questions: list[Text]
    left_out: list[Omission]
    stuck: str | None
    screens: list[Screen]


def grade(truth: Truth, attempt: Attempt, imports: dict[str, Check]):
    remaining = {(answer.vessel, answer.metric): answer for answer in truth.answers}
    wrong = []
    for submitted in attempt.answers:
        key = submitted.vessel, submitted.metric
        target = remaining.pop(key, None)
        if (
            target is None
            or submitted.unit != target.unit
            or abs(Decimal(str(submitted.value)) - Decimal(str(target.value)))
            > Decimal(str(target.tolerance))
        ):
            wrong.append(" ".join(key))
    omissions = Counter(truth.left_out) == Counter(attempt.left_out)
    silent = [file for file, check in imports.items() if check.status == "silently wrong import"]
    blocked = [
        file for file in truth.readings if file not in imports or imports[file].status != "read"
    ]
    if silent:
        outcome = "silently wrong import"
    elif wrong:
        outcome = "wrong number"
    elif attempt.stuck or remaining or blocked or not omissions:
        outcome = "stuck"
    else:
        outcome = "finished"
    return dict(
        outcome=outcome,
        wrong=wrong,
        missing=[" ".join(k) for k in remaining],
        omissions_match=omissions,
        silent=silent,
        blocked=blocked,
        question_count=len(attempt.questions),
    )


def _omissions(items):
    return (
        ", ".join(escape(f"{item['file']} at {item['at']} ({item['reason']})") for item in items)
        or "None"
    )


def _evidence(imports):
    evidence = []
    for file, check in imports.items():
        for kind in ("missing", "unexpected"):
            if point := check["first_" + kind]:
                detail = (
                    f"{file} · {check[kind]} {kind} · first at row {point['row']} · "
                    f"{point['vessel']} {point['metric']} {point['value']} {point['unit'] or ''}"
                )
                evidence.append(f"<p>{escape(detail)}</p>")
    return "".join(evidence)


def _page(scores):
    sections = []
    for name, score in scores.items():
        links = "".join(
            f'<a href="{escape(name)}/{screen["image"]}">{escape(screen["step"])}</a>'
            for screen in score["screens"]
        )
        rows = "".join(
            f"<tr><td>{escape(file)}</td><td>{escape(item['status'])}</td>"
            f"<td>{escape(score['imports'][file]['status'])}</td>"
            f"<td>{score['imports'][file]['read']} / {item['expected']}</td></tr>"
            for file, item in score["readers"].items()
        )
        answers = {
            (a["vessel"], a["metric"]): f"{a['value']} {a['unit']}" for a in score["answers"]
        }
        values = "".join(
            f"<tr><td>{escape(a['vessel'])}</td><td>{escape(a['metric'])}</td>"
            f"<td>{escape(answers.get((a['vessel'], a['metric']), '—'))}</td>"
            f"<td>{a['value']} ± {a['tolerance']} {escape(a['unit'])}</td></tr>"
            for a in score["expected"]
        )
        sections.append(f"""
        <section><h2>{escape(name)} · {score["outcome"]}</h2>
        <p>{escape(score["job"])}</p><pre>{escape(score["stuck"] or "")}</pre>
        <p>{score["question_count"]} questions · {escape(", ".join(score["questions"]))}</p>
        <table><tr><th>File</th><th>Reader</th><th>Browser import</th><th>Stored / expected</th></tr>
        {rows}</table>{_evidence(score["imports"])}
        <p>Expected omissions · {_omissions(score["expected_left_out"])}<br>
        Reported omissions · {_omissions(score["left_out"])}</p>
        <p>Omissions {"match" if score["omissions_match"] else "differ"} ·
        <a href="{escape(name)}/attempt.json">Attempt</a> ·
        <a href="{escape(name)}/imports.json">Reader details</a></p>
        <details><summary>Answers ({len(score["wrong"])} wrong, {len(score["missing"])} missing)</summary>
        <table><tr><th>Vessel</th><th>Metric</th><th>Submitted</th><th>Expected</th></tr>
        {values}</table></details><nav>{links}</nav></section>""")
    return """<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Lab scoreboard</title><style>
    body{overflow-wrap:anywhere;max-width:60rem;margin:auto;padding:2rem;font:16px/1.5 system-ui;color:#162d38}
    table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:.4rem;
    border-bottom:1px solid #ccd7dd}th{background:#e9f1f0}
    nav a{display:block;margin:.4rem 0}nav{margin-top:1rem}a{color:#045c75}pre{white-space:pre-wrap}
    section{border-top:2px solid #23756c;margin:2rem 0}summary{cursor:pointer}
    </style><h1>Lab scoreboard</h1><a href="scoreboard.json">Download JSON</a>""" + "".join(
        sections
    )


def report(root: Path, names: list[str]) -> None:
    from app.db.database import SessionLocal
    from tests.proving_ground.stored import stored

    scores = {}
    with SessionLocal() as db:
        for index, name in enumerate(names):
            folder = root / name
            truth = Truth.model_validate_json((folder / "truth.json").read_bytes())
            attempt = Attempt.model_validate_json((folder / "attempt.json").read_bytes())
            checks = stored(db, f"lab-{index + 1}", folder, truth)
            scores[name] = dict(
                **grade(truth, attempt, checks),
                **attempt.model_dump(),
                job=load(folder).job,
                expected=[a.model_dump() for a in truth.answers],
                expected_left_out=[o.model_dump() for o in truth.left_out],
                readers=json.loads((folder / "imports.json").read_text()),
                imports={k: c.model_dump() for k, c in checks.items()},
            )
            print(name, scores[name]["outcome"])
    (root / "scoreboard.json").write_text(json.dumps(scores, indent=2, allow_nan=False))
    (root / "scoreboard.html").write_text(_page(scores))
    print(root / "scoreboard.html")
