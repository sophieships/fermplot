"""End-to-end decisions and faults on the isolated PostgreSQL API fixture."""

import json
import sys
from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path
from time import perf_counter

from bridge import packet, replay


def check(name, files, expected):
    native, seconds = replay(files, directory)
    interpreted, slow = replay(files, directory, interpreted=True)
    if not native == interpreted == expected:
        raise AssertionError((name, expected, native, interpreted))
    print(f"{name}: {native}, native {seconds:.4f}s, interpreted {slow:.4f}s", flush=True)


def capture(name):
    return json.loads((directory / f"{name}.json").read_text())


def compare(name, api, expected):
    record = capture(name)
    tolerance = record["result"]["result"]["tolerance"]
    if tolerance["status"] != api:
        raise AssertionError((name, tolerance))
    start = perf_counter()
    files = packet(record)
    elapsed = perf_counter() - start
    print(f"{name} DF {record['trace']['df']} estimate {record['display']}, "
          f"API {api} {record['seconds']:.4f}s splits {tolerance['splits']}, "
          f"propose {elapsed:.4f}s leaves {files[2].count('leaf')}")
    check(name, files, expected)


def mutations():
    record = capture("center")
    raw, observed, certificate = packet(record)
    # Keep the fit, source and certificate fixed while changing one receipt field.
    for name, pos, value in [
        ("revision", 0, "old"), ("response", 1, "other"), ("side", 3, "lower"),
        ("planned unit", 26, "other"), ("planned level", 27, "7"),
        ("matrix intercept", 33, "2"), ("centered response", 43, "100"),
    ]:
        fields = observed.split()
        fields[pos] = value
        check(name, (raw, " ".join(fields), certificate), "reject")
    check("center not passing", (raw, observed.replace("pass pass", "violation pass"), certificate),
          "withheld mismatch")
    model = certificate[len(raw):].split()
    model[0] = "0"
    check("invalid inverse scale", (raw, observed, raw + " ".join(model)), "withheld reject")
    completed = deepcopy(record)
    completed["source"]["runs"][0]["status"] = "completed"
    check("completed home run", packet(completed), "verified")
    for name, key, value in [
        ("wrong scale", "scale", "log"), ("wrong confidence", "confidence", "0.9"),
        ("other convention", "convention", 1), ("wrong model", "model", "main_effects"),
    ]:
        altered = deepcopy(record)
        altered["source"][key] = value
        check(name, packet(altered), "reject")
    for name, key, value in [
        ("wrong DF", "df", 6), ("synthetic t", "critical", 1.0),
        ("two-sided t", "critical", 2.570581835636305),
    ]:
        altered = deepcopy(record)
        altered["trace"][key] = value
        check(name, packet(altered), "withheld mismatch" if key == "critical" else "reject")
    for name, key, value in [
        ("dropped unit", "sample_role", "blank"), ("unknown replication", "kind", "unspecified"),
        ("validation exclusion", "design_role", "validation"), ("archive", "status", "archived"),
    ]:
        altered = deepcopy(record)
        altered["source"]["runs"][0][key] = value
        if key != "kind":
            altered["source"]["runs"][0]["role"] = value
        check(name, packet(altered), "reject")
    changed = deepcopy(record)
    changed["trace"]["widths"]["A"] = "0.01"
    check("shrunk width and corresponding cover", packet(changed), "reject")
    changed = deepcopy(record)
    changed["trace"]["coding"]["B"][1] = "2"
    check("wrong coding", packet(changed), "reject")
    changed = deepcopy(record)
    changed["trace"]["applied"]["upper"] = 6
    check("weaker limit", packet(changed), "reject")
    changed = deepcopy(record)
    changed["unit"]["id"] = "other"
    check("changed response unit", packet(changed), "reject")
    changed = deepcopy(record)
    changed["display"] = "5.368 mg/L"
    try:
        packet(changed)
    except ValueError as error:
        if str(error) != "changed display unit":
            raise
    else:
        raise AssertionError("accepted a changed unit symbol")
    changed["display"] = "5.369 g/L"
    check("changed display", packet(changed), "withheld mismatch")
    changed = deepcopy(record)
    changed["result"]["result"]["center"]["estimate"] = 5.4
    check("altered API estimate", packet(changed), "withheld mismatch")
    changed = capture("tight")
    changed["result"]["result"]["tolerance"]["status"] = "pass"
    check("false API pass", packet(changed), "withheld uncleared")
    changed = capture("grouped")
    grouped = [r for r in changed["source"]["runs"] if r.get("group")]
    grouped[0]["levels"][0] = "0.65"
    check("inconsistent group", packet(changed), "reject")
    check("exhausted producer", packet(capture("subdivide"), budget=0), "withheld incomplete")

    three = capture("three")
    trace = three["trace"]
    for i, (_, _, values) in enumerate(trace["units"]):
        if len(values) == 3:
            exact = sum(map(Q, values)) / 3 - Q(trace["origin"])
            observed = trace["centered"][i]
            if Q(observed) == exact or observed != float(exact):
                raise AssertionError(("expected a correctly rounded, inexact group mean", observed, exact))
            trace["centered"][i] = exact
    check("exact three-run mean control", packet(three), "verified")

    # All downstream quantities agree with a translated experiment.
    changed = deepcopy(record)
    trace = changed["trace"]
    trace["origin"] = Q(trace["origin"]) + Q(1,8)
    for _, _, values in trace["units"]:
        values[0] = Q(values[0]) + Q(1,8)
    changed["result"]["result"]["center"]["estimate"] = 5.493
    changed["display"] = "5.493 g/L"
    check("shifted fit and proof against original observations", packet(changed), "reject")
    for run in changed["source"]["runs"]:
        if "value" in run:
            run["value"] += 0.125
    check("matching translated observations", packet(changed), "verified")


if __name__ == "__main__":
    directory = Path(sys.argv[1]).resolve()
    for case in ["center", "lower", "grouped", "edge", "boundary", "narrow", "subdivide"]:
        compare(case, "pass", "verified")
    for case in ["width", "tight", "low"]:
        compare(case, "violation", "withheld uncleared")
    compare("outside", "violation", "withheld outside")
    compare("slack", "pass", "withheld unsupported")
    compare("straddle", "budget_exhausted", "withheld unresolved")
    compare("validation", "budget_exhausted", "withheld mismatch")
    compare("three", "pass", "reject")
    mutations()
