"""Replay trusted captures and adversarial inputs against both Lean runners."""

import sys
from copy import deepcopy
from fractions import Fraction as Q
from math import fsum, inf, nextafter
from pathlib import Path
from time import perf_counter

from bridge import inputs, load_record, observed, packet, replay
from check_quantiles import table
from produce import propose


def check(name, files, expected):
    native, seconds = replay(files, directory)
    interpreted, slow = replay(files, directory, interpreted=True)
    if not native == interpreted == expected:
        raise AssertionError((name, expected, native, interpreted))
    print(f"{name}: {native}, native {seconds:.4f}s, interpreted {slow:.4f}s", flush=True)


def capture(name):
    return load_record(directory / f"{name}.json", (directory / f"{name}.sha256").read_text())


def compare(name, api, expected):
    record = capture(name)
    tolerance = record["result"]["result"]["tolerance"]
    if tolerance["status"] != api:
        raise AssertionError((name, tolerance))
    start = perf_counter()
    files = packet(record)
    elapsed = perf_counter() - start
    df = record["effects"]["responses"][0]["fit"]["residual_df"]
    print(f"{name} DF {df} estimate {record['display']}, "
          f"API {api} {record['seconds']:.4f}s splits {tolerance['splits']}, "
          f"propose {elapsed:.4f}s leaves {files[2].count('leaf') + files[2].count('sos ')}")
    check(name, files, expected)


def refused(name, reason, action):
    try:
        action()
    except ValueError as error:
        if str(error) != reason:
            raise
        print(f"{name}: {reason}")
        return
    raise AssertionError(name)


def bindings():
    refused("substitute capture", "capture digest mismatch",
            lambda: load_record(directory/"width.json", (directory/"center.sha256").read_text()))
    record = capture("center")
    for name, path, value, reason in [
        ("limit", ("source","limit"), 6.0, "stale equipment binding"),
        ("spec", ("source","spec"), "other", "stale equipment binding"),
        ("context", ("effects","context_revision"), "0", "wrong study or revision"),
        ("active response", ("result","response_id"), "other", "wrong study or revision"),
        ("symbol", ("display",), "5.368 mg/L", "changed display unit"),
        ("stale API", ("result",), capture("lower")["result"], "stale equipment binding"),
        ("another experiment", ("effects",), capture("edges")["effects"], "wrong study or revision"),
        ("block", ("result","execution_block"), "B1", "unsupported fit"),
        ("subset", ("effects","model_factor_ids"), ["A"], "unsupported fit"),
        ("refusal", ("effects","responses",0,"refusal"), {"reason":"undeclared_replicates"}, "unsupported fit"),
        ("withheld", ("effects","responses",0,"withheld"), "censored_response", "unsupported fit"),
        ("stale runs", ("effects","responses",0,"not_current"), [{"run_id":"stale"}], "unsupported fit"),
    ]:
        changed = deepcopy(record)
        parent = changed
        for key in path[:-1]:
            parent = parent[key]
        parent[path[-1]] = value
        refused(name, reason, lambda r=changed: packet(r))


def mutations():
    record = capture("center")
    raw, receipt, cert = packet(record)
    check("changed support policy",tuple(s.replace("exact-training-maximum","slack") for s in (raw,receipt,cert)),
          "reject")
    changed = deepcopy(record)
    changed["source"]["factors"][0][2] = "mM"
    check("dimensional factor",packet(changed),"reject")
    for name, pos, value in [("revision",0,"old"),("response",1,"other"),("unit",2,"other"),
                             ("DF",3,"6"),("factor",4,"other"),("physical setting",5,"2"),
                             ("coding",7,"2"),("planned unit",19,"other"),("level",20,"7"),
                             ("member",24,"other")]:
        fields = receipt.split()
        fields[pos] = value
        check(name, (raw," ".join(fields),cert), "reject")
    for name, key, value in [
        ("wrong confidence","confidence","0.9"),("other convention","convention",1),
    ]:
        changed = deepcopy(record)
        changed["source"][key] = value
        if key == "convention":
            changed["effects"]["responses"][0]["convention_version"] = value
        check(name, packet(changed), "reject")
    for name, key, value in [
        ("blank","sample_role","blank"), ("unknown replication","kind","unspecified"),
        ("validation exclusion","design_role","validation"), ("archive","status","archived"),
    ]:
        changed = deepcopy(record)
        run = changed["source"]["runs"][0]
        run[key] = value
        if key != "kind":
            run["role"] = value
        check(name, packet(changed), "reject")
    for status in ("completed", "running"):
        changed = deepcopy(record)
        changed["source"]["runs"][0]["status"] = status
        check(status + " run", packet(changed), "verified")
    changed = deepcopy(record)
    changed["display"] = "5.369 g/L"
    check("wrong display",packet(changed),"withheld mismatch")
    changed = deepcopy(record)
    changed["result"]["result"]["center"]["estimate"] = 5.4
    check("wrong estimate",packet(changed),"withheld mismatch")
    changed = capture("tight")
    changed["result"]["result"]["tolerance"].update(status="pass",counterexample=None)
    check("false pass",packet(changed),"withheld uncleared")
    changed = capture("grouped")
    next(r for r in changed["source"]["runs"] if r.get("group"))["levels"][0] = "0.65"
    check("inconsistent group",packet(changed),"reject")
    empty = capture("grouped")
    next(r for r in empty["source"]["runs"] if r.get("group"))["group"] = ""
    refused("empty replicate group", "missing replicate group", lambda: packet(empty))
    changed = capture("three")
    fit = changed["effects"]["responses"][0]["fit"]
    group, = [u for u in fit["units"] if u["value_count"] == 3]
    exact = sum(Q(r["value"]) for r in changed["source"]["runs"] if r.get("group"))/3
    if Q(group["response"]) == exact or group["response"] != float(exact):
        raise AssertionError("expected a correctly rounded inexact public mean")
    group["response"] = nextafter(group["response"], inf)
    check("neighboring group mean",packet(changed),"withheld mismatch")
    changed = capture("rounded-sum")
    group, = [u for u in changed["effects"]["responses"][0]["fit"]["units"] if u["value_count"] == 3]
    values = [r["value"] for r in changed["source"]["runs"] if r.get("group")]
    direct = float(sum(map(Q, values))/3)
    if group["response"] != fsum(values)/3 or group["response"] == direct:
        raise AssertionError("expected different one-step and two-step means")
    group["response"] = direct
    check("incorrect single rounding", packet(changed), "withheld mismatch")
    changed = capture("thirds-offset")
    point = next(p for p in changed["effects"]["responses"][0]["fit"]["design_points"]
                 if p["coded"][0] == float(Q(1,3)))
    point["coded"][0] = nextafter(point["coded"][0], inf)
    check("neighboring one third",packet(changed),"withheld mismatch")

    changed = deepcopy(record)
    for unit in changed["effects"]["responses"][0]["fit"]["units"]:
        unit["response"] += 0.125
    changed["result"]["result"]["center"]["estimate"] = 5.493
    changed["display"] = "5.493 g/L"
    for run in changed["source"]["runs"]:
        if "value" in run:
            run["value"] += 0.125
    _, shifted, new_cert = packet(changed)
    check("shifted fit and proof against original results",
          (raw, shifted.replace(shifted.split()[0],receipt.split()[0]),raw+new_cert.split("\n",1)[1]),
          "withheld reject")
    check("matching translation", packet(changed), "verified")


def fallback_faults():
    record = capture("edges-shift")
    raw, receipt, cert = packet(record)
    for name,key,field,value in [
        ("failed center","center","status","violation"),
        ("unresolved API","tolerance","status","unresolved"),
        ("explicit failure","tolerance","status","violation"),
        ("short budget","tolerance","splits",127),
        ("counterexample","tolerance","counterexample",record["result"]["result"]["center"]),
    ]:
        changed = deepcopy(record)
        changed["result"]["result"][key][field] = value
        check(name,packet(changed),"withheld mismatch")
    model = cert.split("cover ", 1)[0]
    check("alternate split",(raw,receipt,model + "cover split A 0 leaf leaf"),"fallback")
    check("algebraic support without splits",packet(record,budget=0),"fallback")
    record = capture("saddle-wide")
    raw, receipt, cert = packet(record)
    check("missing child",(raw,receipt,cert.rsplit(" ",1)[0]),"reject")
    check("producer exhausted",packet(record,budget=0),"withheld incomplete")
    _, rows, box = observed(record, inputs(record)[0])
    small = [(mid-Q(1,1000), mid+Q(1,1000)) for lo,hi in box for mid in [(lo+hi)/2]]
    s = record["source"]
    proof = propose(rows,small,s["side"],Q(s["limit"]),table()[len(rows)-10])
    check("smaller box proof",(raw,receipt,raw + proof),"withheld incomplete")
    changed = deepcopy(record)
    next(iter(changed["request"]["setting"].values()))["half_width"] = "0.001"
    refused("edited width", "request differs from sent settings", lambda: packet(changed))
    for name in ("display", "center", "splits"):
        changed = capture("validation")
        outcome = changed["result"]["result"]
        if name == "display":
            changed["display"] = "4.000 g/L"
        elif name == "center":
            outcome["center"]["status"] = "violation"
        else:
            outcome["tolerance"]["splits"] = 3
        check("grouped mismatch in "+name,packet(changed),"withheld mismatch")
    changed = capture("maximum")
    changed["result"]["result"]["tolerance"].update(status="budget_exhausted",splits=128)
    check("zero width exhaustion",packet(changed),"withheld mismatch")


if __name__ == "__main__":
    directory = Path(sys.argv[1]).resolve()
    table()
    for case in ["center","lower","edge","boundary","close","narrow","subdivide","maximum","cube"]:
        compare(case,"pass","verified")
    for case in ["width","tight","low"]:
        compare(case,"violation","withheld uncleared")
    for case in ["outside","cube-wide"]:
        compare(case,"violation","withheld outside")
    for case in ["grouped","three","rounded-sum"]:
        compare(case,"pass","calculation_only grouped")
    compare("zero-limit","pass","verified")
    compare("large-limit","pass","verified")
    compare("double-round","pass","withheld mismatch")
    compare("skew","budget_exhausted","fallback")
    for case in ["curved","saddle","saddle-wide"]:
        compare(case,"budget_exhausted","fallback")
    compare("curved-low","budget_exhausted","withheld uncleared")
    compare("saddle-low","violation","withheld uncleared")
    compare("slack","pass","withheld unsupported")
    compare("straddle","budget_exhausted","withheld uncleared")
    compare("validation","budget_exhausted","withheld grouped")
    for case in ["independent", "shift"]:
        compare(case,"budget_exhausted","fallback (training leverage 1)")
    for case in ["edges","thirds","corners"]:
        note = " (training leverage 1)" if case == "corners" else ""
        compare(case,"budget_exhausted","fallback"+note)
        compare(case+"-shift","budget_exhausted","fallback"+note)
        compare(case+"-offset","pass","verified"+note)
        compare(case+"-wide","violation","withheld outside")
    for case in ["axial", "axial-shift", "axial-wide"]:
        compare(case, "budget_exhausted", "fallback")
    compare("axial-offset", "pass", "verified")
    raw, receipt, cert = packet(capture("axial-offset"))
    fields = receipt.split()
    for i in (7, 12, 17):
        fields[i] = "42/25"
    check("axial range substituted for factorial range", (raw, " ".join(fields), cert), "reject")
    bindings()
    mutations()
    fallback_faults()
