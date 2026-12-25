"""Translate the trusted database projection and the separately observed API call."""

import hashlib
import json
import subprocess
import sys
from decimal import Decimal
from fractions import Fraction as Q
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from check_quantiles import table
from produce import propose

HERE = Path(__file__).resolve().parent


def _tokens(items):
    return " ".join(map(str, items)) + "\n"


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def load_record(path, expected):
    blob = path.read_bytes()
    _check(hashlib.sha256(blob).hexdigest() == expected, "capture digest mismatch")
    record = json.loads(blob)
    _check(_digest(record) == expected, "noncanonical capture")
    return record


def inputs(record):
    s, req = record["source"], record["request"]
    _check(record["schema"] == "equipment-v3" and record["snapshot"], "missing snapshot")
    _check(_digest(req) == record["sent_digest"], "request differs from sent settings")
    revision = _digest(record)
    _check(req["response_id"] == s["response"] and set(req) == {"setting", "inputs_digest", "response_id"},
           "expected a single setting for the active response")
    _check(set(req["setting"]) == {f[0] for f in s["factors"]}, "setting factor mismatch")
    raw = ["experiment-v2", "exact-training-maximum", revision, s["response"], s["unit"], s["convention"], Q(s["confidence"]),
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
                _check(run["group"] and run["group"].strip(), "missing replicate group")
                raw.append(run["group"].encode().hex())
            raw.extend(map(Q,run["levels"]))
            raw.append(Q(run["value"]))
    return revision, _tokens(raw)


def _digest(data):
    text = json.dumps(data, sort_keys=True, separators=(",",":"), allow_nan=False, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _binding(record):
    s, info, req, answer = (record[k] for k in ("source", "effects", "request", "result"))
    response, = info["responses"]
    rid = s["response"]
    _check(info["experiment_id"] == s["id"] and info["active_responses"] == 1
           and all(info[k] == s[k] for k in ("context_revision", "record_revision"))
           and response["analysis_plan_revision"] == s["revision"]
           and response["convention_version"] == s["convention"]
           and response["response_id"] == answer["response_id"] == rid, "wrong study or revision")
    fit, binding = response["fit"], info["equipment"][rid]
    _check(response["outcome"] == "fitted" and response["refusal"] is None
           and response["withheld"] is None and response["not_current"] == []
           and fit is not None and binding["objective"] == s["objective"]
           and not binding["block_required"] and answer["execution_block"] is None
           and set(answer["limited_responses"]) == {rid}
           and fit["scale"] == response["scale"] == s["scale"] and fit["model"] == s["model"]
           and fit["model_version"] == info["model_version"] == 38 and fit["test_level"] == 0.05
           and not (fit["left_out"] or info.get("model_factor_ids") or info.get("interaction_factor_ids")),
           "unsupported fit")
    # Public equipment bindings use the pre-search digest of each participating fit.
    # The artifact profile collapses signed zeros and writes positive exponents as integers.
    limit = s["limit"]
    if limit == 0:
        limit = 0.0
    elif "e+" in repr(limit):
        limit = int(Decimal(repr(limit)))
    expected = _digest({"experiment":s["id"], "response":rid,
                        "inputs":{rid:response["inputs_digest"]}, "specs":{rid:s["spec"]},
                        "limits":[{"response_id":rid, s["side"]:limit}]})
    _check(expected == binding["inputs_digest"] == req["inputs_digest"] == answer["inputs_digest"],
           "stale equipment binding")
    return response


def observed(record, revision):
    s, info, answer = record["source"], record["effects"], record["result"]["result"]
    response = _binding(record)
    fit, unit = response["fit"], response["output_unit"]
    actual, tolerance = answer["center"], answer["tolerance"]
    names = [name for _,name,_ in s["factors"]]
    axes = info["factor_ids"]
    _check(names == fit["factors"] and set(names) == set(axes) == set(actual["natural"]) == set(actual["coded"])
           and axes == {name:key for key,name,_ in s["factors"]}, "wrong factor identities")
    data = [revision, response["response_id"], unit["id"], fit["residual_df"]]
    box, coding = [], []
    for name in names:
        c = fit["factor_coding"][name]
        _check(c["kind"] == "numeric" and c["unit"] is None and fit["numeric_factor_units"][name] is None,
               "expected dimensionless numeric factors")
        mid, span = Q(c["center"]), Q(c["half_range"])
        coding.append((mid, span))
        x = Q(actual["natural"][name])
        width = Q(record["request"]["setting"][axes[name]]["half_width"])
        data.extend((axes[name], x, mid, span, Q(actual["coded"][name])))
        box.append(((x-width-mid)/span, (x+width-mid)/span))
    values = {run["id"]: Q(run["value"]) for run in s["runs"] if "value" in run}
    rows = []
    for u, point in zip(fit["units"], fit["design_points"], strict=True):
        _check(u["unit_id"] == point["unit_id"] and not point["block"] and not point.get("whole_plot_label")
               and u["value_count"] == len(u["run_ids"]), "inconsistent design point")
        levels = list(map(Q,point["levels"]))
        members = u["run_ids"]
        data.extend((u["unit_id"], *levels, len(members), *members, *map(Q,point["coded"]), Q(u["response"])))
        coords = [(v-mid)/span for v,(mid,span) in zip(levels,coding,strict=True)]
        rows.append((*coords, sum(values[i] for i in members)/len(members)))
    label, sep, suffix = record["display"].partition(" ")
    _check(sep and suffix == s["symbol"] == unit["symbol"], "changed display unit")
    estimate = actual["estimate"]
    _check(estimate is not None and estimate > 0, "no positive displayed estimate")
    q = Q(10) ** (Decimal(label).adjusted()-3)
    clear = actual["reason"] is None and actual["response_id"] is None and tolerance["counterexample"] is None
    data.extend((actual["status"], tolerance["status"], tolerance["splits"], int(clear),
                 Q(estimate), Q(label), q))
    return _tokens(data), rows, box


def packet(record, budget=128):
    revision, raw = inputs(record)
    receipt, rows, box = observed(record, revision)
    s = record["source"]
    df = len(rows) - 10
    _check(df in table(), f"no Student t interval for {df} residual degrees of freedom")
    proof = propose(rows,box,s["side"],Q(s["limit"]),table()[df],budget)
    return raw, receipt, raw + proof


def exit_code(label):
    if label.startswith("withheld "):
        return 2
    return {"verified":0, "reject":1, "calculation_only grouped":3, "fallback":4,
            "verified (training leverage 1)":5, "fallback (training leverage 1)":6}.get(label)


def replay(files, directory, *, interpreted=False):
    paths = [directory / name for name in ("raw","observed","certificate")]
    for path, text in zip(paths, files, strict=True):
        path.write_text(text)
    command = ["lean","--run","Live.lean"] if interpreted else [".build/live"]
    start = perf_counter()
    result = subprocess.run([*command,*paths],cwd=HERE,check=False,capture_output=True,text=True)
    elapsed = perf_counter() - start
    label = result.stdout.strip()
    _check(result.returncode == exit_code(label),
           f"checker exited {result.returncode} with {label!r}: {result.stderr.strip()}")
    return label, elapsed


if __name__ == "__main__":
    filename, pinned_digest = sys.argv[1:]
    with TemporaryDirectory() as temp:
        record = load_record(Path(filename), pinned_digest)
        label, _ = replay(packet(record), Path(temp))
    print(label)
    raise SystemExit(exit_code(label))
