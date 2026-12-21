"""Translate the trusted database projection and the separately observed API call."""

import hashlib
import json
import subprocess
from decimal import Decimal
from fractions import Fraction as Q
from pathlib import Path
from time import perf_counter

from produce import propose

HERE = Path(__file__).resolve().parent


def _tokens(items):
    return " ".join(map(str, items)) + "\n"


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def inputs(record):
    s, req = record["source"], record["request"]
    revision = hashlib.sha256(json.dumps([s, req], sort_keys=True).encode()).hexdigest()
    _check(req["response_id"] == s["response"] and set(req) == {"setting", "inputs_digest", "response_id"},
           "expected a single setting for the active response")
    _check(set(req["setting"]) == {f[0] for f in s["factors"]}, "setting factor mismatch")
    raw = ["experiment-v1", revision, s["response"], s["unit"], s["convention"], Q(s["confidence"]),
           s["model"], s["scale"], s["method"], "one-new", s["side"], Q(s["limit"])]
    for identity, _, unit in s["factors"]:
        x = req["setting"][identity]
        raw.extend((identity, unit, Q(x["value"]), Q(x["half_width"])))
    raw.append(len(s["runs"]))
    for run in s["runs"]:
        role = run["role"]
        raw.extend((run["id"],"reference" if role == "reference" else "home"))
        if role != "reference":
            raw.extend((run["status"],run["sample_role"],run["design_role"]))
        if role in {"treatment","control"}:
            raw.extend((run["unit"],run["kind"]))
            if run["kind"] == "grouped":
                raw.append(run["group"].encode().hex())
            raw.extend(map(Q,run["levels"]))
            raw.append(Q(run["value"]))
    return revision, _tokens(raw)


def observed(record, revision):
    req, answer, trace = record["request"], record["result"], record["trace"]
    actual = answer["result"]["center"]
    axes = record["factors"]
    limit = trace["applied"]
    response = answer["response_id"]
    _check(answer["inputs_digest"] == req["inputs_digest"] and answer["execution_block"] is None
           and response == limit["response_id"] and set(answer["limited_responses"]) == {response},
           "stale result, execution block or other active limits")
    _check((limit.get("upper") is None) != (limit.get("lower") is None), "expected one limit")
    side = "upper" if limit.get("lower") is None else "lower"
    data = [revision,response,record["unit"]["id"],side,Q(limit[side]),trace["df"],Q(trace["critical"])]
    box = []
    for name in trace["coding"]:
        mid, span = map(Q, trace["coding"][name])
        x, width = Q(trace["values"][name]), Q(trace["widths"][name])
        _check(Q(actual["natural"][name]) == x, "changed physical center")
        _check(float((x-mid)/span) == actual["coded"][name], "changed coded center")
        data.extend((axes[name], "1", x, width, mid, span))
        box.append(((x-width-mid)/span, (x+width-mid)/span))
    data.append(Q(trace["origin"]))
    rows = []
    for (identity, levels, values), row, y in zip(trace["units"], trace["matrix"], trace["centered"], strict=True):
        data.extend((identity, *(Q(levels[n]) for n in trace["coding"]), len(values)))
        for run, value in zip(trace["members"][identity], values, strict=True):
            data.extend((run,Q(value)))
        data.extend(map(Q,row))
        data.append(Q(y))
        rows.append((*map(Q,row[1:4]),Q(y)+Q(trace["origin"])))
    symbol = record["source"]["symbol"]
    label, sep, suffix = record["display"].partition(" ")
    _check(sep and suffix == symbol == record["unit"]["symbol"], "changed display unit")
    estimate = actual["estimate"]
    _check(estimate is not None and estimate > 0, "no positive displayed estimate")
    q = Q(10) ** (Decimal.from_float(estimate).adjusted()-3)
    data.extend((actual["status"],answer["result"]["tolerance"]["status"],Q(estimate),Q(label),q))
    return _tokens(data), rows, box


def packet(record, budget=128):
    revision, raw = inputs(record)
    receipt, rows, box = observed(record,revision)
    trace = record["trace"]
    # This hint is not authoritative. Lean chooses the interval from the number of units.
    k = int(Q(trace["critical"])*10**12)
    bracket = (Q(k,10**12),Q(k+1,10**12))
    side = "upper" if trace["applied"].get("lower") is None else "lower"
    proof = propose(rows,box,side,Q(trace["applied"][side]),bracket,budget)
    return raw, receipt, raw + proof


def replay(files, directory, *, interpreted=False):
    paths = [directory / name for name in ("raw","observed","certificate")]
    for path, text in zip(paths, files, strict=True):
        path.write_text(text)
    command = ["lean","--run","Live.lean"] if interpreted else [".build/live"]
    start = perf_counter()
    result = subprocess.run([*command,*paths],cwd=HERE,check=False,capture_output=True,text=True)
    elapsed = perf_counter() - start
    label = result.stdout.strip()
    expected = 0 if label == "verified" else 1 if label == "reject" else 2
    _check(result.returncode == expected and (expected != 2 or label.startswith("withheld ")), result.stderr)
    return label, elapsed
