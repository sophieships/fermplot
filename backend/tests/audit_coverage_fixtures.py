from pathlib import Path

from coverage import CoverageData


def write_coverage(path: Path, root: Path, contexts: dict[str, dict[str, list]]) -> None:
    data = CoverageData(basename=str(path))
    for context, arcs_by_file in contexts.items():
        data.set_context(context)
        data.add_arcs({str(root / name): arcs for name, arcs in arcs_by_file.items()})
    data.write()


def write_junit(path: Path, cases: list[tuple[str, str, float, str]]) -> None:
    rows = []
    for classname, name, seconds, outcome in cases:
        child = {
            "passed": "",
            "failed": '<failure message="boom"/>',
            "error": '<error message="boom"/>',
            "skipped": '<skipped message="later"/>',
        }[outcome]
        rows.append(
            f'<testcase classname="{classname}" name="{name}" time="{seconds}">{child}</testcase>'
        )
    path.write_text(
        f'<?xml version="1.0"?><testsuites><testsuite>{"".join(rows)}</testsuite></testsuites>'
    )
