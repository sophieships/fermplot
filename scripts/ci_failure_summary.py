"""Summarize pytest and Vitest JUnit failures and combine CI job reports."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import xml.etree.ElementTree as ET
from html import escape
from pathlib import Path


def _identity(case: ET.Element, frontend: bool) -> tuple[str, str]:
    name = case.attrib["name"]
    classname = case.get("classname", "")
    file = case.get("file", "")
    if frontend:
        if not file and classname != "vitest unhandled errors":
            file = classname
        return f"{file or classname}::{name}", file

    node_id = case.find("./properties/property[@name='ci_node_id']")
    if node_id is not None:
        return node_id.attrib["value"], file
    if file and not classname:
        return file, file
    if file:
        module = file.removesuffix(".py").replace("/", ".")
        classname = classname.removeprefix(module).removeprefix(".")
    return "::".join(filter(None, (file, *classname.split("."), name))), file


def _cases(path: Path | None, frontend: bool) -> dict[tuple[str, str], list[ET.Element]]:
    cases: dict[tuple[str, str], list[ET.Element]] = {}
    if path is not None and path.is_file() and path.stat().st_size:
        for case in ET.parse(path).iter("testcase"):
            cases.setdefault(_identity(case, frontend), []).append(case)
    return cases


def _problems(cases: list[ET.Element]) -> list[ET.Element]:
    return [child for case in cases for child in case if child.tag in {"failure", "error"}]


def _repro(job: str, node_id: str, file: str) -> str:
    if job.startswith("frontend"):
        command = "cd frontend && bun run test:run"
        return f"{command} {shlex.quote(file)}" if file else command
    if job.startswith("backend-integration-"):
        if not file:
            return "make ci-integration"
        # Make expands the variable before the recipe shell parses the pytest argument.
        target = shlex.quote(node_id).replace("$", "$$")
        assignment = shlex.quote(f"TEST_PATHS={target}")
        return f"make test-integration {assignment} CI_INTEGRATION_WORKERS=0"
    tooling = "tooling" if job == "tooling" else "not tooling"
    command = (
        "cd backend && env -u TEST_DATABASE_URL -u TEST_MIGRATION_DATABASE_URL "
        "UV_NO_SYNC=1 RATE_LIMIT_DATA=2/minute uv run pytest -n 0 "
        f"-m '{tooling} and not integration and not performance and not synth'"
    )
    return f"{command} {shlex.quote(node_id if file else 'tests')}"


def _worker_lost(path: Path) -> bool:
    """Return whether ``tests.ci_rerun`` recorded a lost worker, so the run may be incomplete."""
    if not path.is_file() or not path.stat().st_size:
        return False
    return ET.parse(path).find(".//testsuite/properties/property[@name='ci_worker_lost']") is not None


def _status(rerun: list[ET.Element], worker_lost: bool) -> str:
    if _problems(rerun):
        return "failed"
    if all(case.find("skipped") is not None for case in rerun):
        return "not rerun"
    return "worker lost" if worker_lost else "flaky"


def _report(job: str, initial: Path, rerun: Path | None) -> list[dict[str, str]]:
    frontend = job.startswith("frontend")
    retries = _cases(rerun, frontend)
    worker_lost = _worker_lost(initial)
    failures = []
    for key, cases in sorted(_cases(initial, frontend).items()):
        problems = _problems(cases)
        if not problems:
            continue
        node_id, file = key
        message = problems[0].get("message", "")
        failure = "\n".join(problem.text or problem.get("message", "") for problem in problems)
        failures.append(
            {
                "job": job,
                "node_id": node_id,
                "failure": "\n".join(failure.splitlines()[:20]),
                "message": next(iter((message or failure).splitlines()), ""),
                "status": _status(retries.get(key, []), worker_lost),
                "repro": _repro(job, node_id, file),
            }
        )
    return failures


def _markdown_cell(value: str) -> str:
    safe = escape(value).replace("|", "&#124;")
    return "<code>" + "<br>".join(safe.splitlines()) + "</code>"


def _write_markdown(failures: list[dict[str, str]], output: Path) -> None:
    with output.open("a", encoding="utf-8") as summary:
        summary.write("\n## CI test failures\n\n")
        if not failures:
            summary.write("No test failures were captured in JUnit reports for this attempt.\n")
            return
        summary.write("| Job | Test | Rerun | Error | Repro from repo root |\n")
        summary.write("| --- | --- | --- | --- | --- |\n")
        for failure in failures:
            cells = [
                _markdown_cell(failure[key])
                for key in ("job", "node_id", "status", "message", "repro")
            ]
            summary.write("| " + " | ".join(cells) + " |\n")


def main() -> None:
    """Write one job report or merge reports and append a Markdown summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    report = commands.add_parser("report")
    report.add_argument("job", help="backend, tooling, backend-integration-<shard>, or frontend-<shard>")
    report.add_argument("initial", type=Path)
    report.add_argument("output", type=Path)
    report.add_argument("--rerun", type=Path)
    report.add_argument(
        "--require-flaky", action="store_true",
        help="fail unless there is a failure, no worker was lost and the rerun passed every one",
    )
    merge = commands.add_parser("merge")
    merge.add_argument("output", type=Path)
    merge.add_argument("reports", type=Path, nargs="*")
    args = parser.parse_args()

    if args.command == "report":
        failures = _report(args.job, args.initial, args.rerun)
    else:
        failures = [
            failure
            for path in sorted(args.reports)
            for failure in json.loads(path.read_text(encoding="utf-8"))
        ]
        _write_markdown(failures, Path(os.environ["GITHUB_STEP_SUMMARY"]))
    with args.output.open("w", encoding="utf-8") as output:
        json.dump(failures, output, indent=2)
        output.write("\n")
    if args.command == "report" and args.require_flaky:
        raise SystemExit({failure["status"] for failure in failures} != {"flaky"})


if __name__ == "__main__":
    main()
