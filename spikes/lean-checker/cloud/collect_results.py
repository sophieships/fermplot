#!/usr/bin/env python3
"""Check returned result.json files against CLOUD.md and print one evidence table.

    python3 -I -B collect_results.py FOLDER          readable report
    python3 -I -B collect_results.py FOLDER --json   the same data as JSON

FOLDER holds the returned assignment folders (33-point-correction/result.json, ...),
directly or inside wrappers such as spikes/cloud-verification/. Extract zips first.
The script only lists folders and reads result.json. It writes nothing, runs nothing
from the results, and does not follow symlinks. Exit code 0 means the report was
produced, not that the evidence is good; 2 means FOLDER could not be used.
"""
import argparse
import hashlib
import json
import os
import re
import stat
import sys

PINNED = "2837f1d9ca714b1f879e0e366c5d89dc1abc00c9"
ASSIGNMENTS = {slug[:2]: slug for slug in """
01-sizing 02-split-plot 03-equivalence 04-canonical 05-mixed 06-screening 07-contrasts
08-outliers 09-roundtrip 10-ci-selection 11-grid-steps 12-model-terms 13-leverage-floor
14-optimality 15-confirmation 16-intervals 17-identifiability 18-rounding 19-allocations
20-prior 21-tie-rules 22-search-budget 23-coefficient-tests 24-versioning 25-press
26-multilimit 27-refinement 28-grid-regret 29-rank-update 30-affine-composition
31-interval-decision 32-recoding 33-point-correction 34-box-correction 35-fast-path
36-independent-support 37-block-support 38-repair-cost 39-coded-decimal 40-round-trip
41-pure-error 42-pure-oracle 43-weak-direction 44-confidence-budget 45-multiplicity
46-scale-invariance 47-sensitivity 48-calendar 49-formal-pure 50-formal-gram
51-formal-coding 52-formal-grid 53-formal-centering 54-formal-block 55-formal-nesting
56-formal-family 57-schema 58-counterexamples 59-reproducibility 60-translation-tests
61-policy-map 62-repair-challenge 63-combined-regression 64-release-evidence
""".split()}
STATUSES = ("verified", "discrepancy", "inconclusive", "blocked")
COUNTS = ("tested", "matched", "mismatched")
TEXTS = ("claim", "entrypoint", "review")
LISTS = ("commands", "artifacts", "assumptions", "limitations")
FIELDS = {"id", "base", "status", "controls", *COUNTS, *TEXTS, *LISTS}
# CLOUD.md defines only "pending". Any other wording is left for a person to read.
REVIEW_OK = {"accepted", "approved", "passed", "reproduced", "confirmed", "verified"}
COPY_SUFFIX = re.compile(r"(?:[ _-]?\(?\d{1,2}\)?| copy(?: \d+)?)?")
MACHINE_PATH = re.compile(r"/(?:Users|home|root|private)/|[A-Za-z]:\\")
SKIP_DIRS = {"node_modules", "__MACOSX", "__pycache__", "venv"}
MAX_BYTES, MAX_DEPTH, MAX_DIRS = 1 << 20, 8, 5000
MEANING = {
    "ACCEPTED": "verified, controls caught, pinned base, review recorded as passed",
    "REVIEW": "verified and consistent, but review is pending or needs reading",
    "OTHER-BASE": "verified, but not on the pinned revision",
    "NO-CONTROL": "verified, but no control was run",
    "INCONCLUSIVE": "ran cases without reaching a conclusion",
    "UNEXECUTED": "no primary case was executed (includes proof-only records)",
    "DISCREPANCY": "reports a disagreement; a finding to reproduce",
    "FAILED": "a control was not caught, so the check is not trustworthy",
    "BLOCKED": "the thread reports it could not finish",
    "CONFLICT": "copies of this assignment differ; choose one",
    "INVALID": "result.json breaks the CLOUD.md contract",
}


def clean(value, limit=100):
    """Make untrusted text safe to print on one terminal line."""
    text = "".join(c if c.isprintable() else "?" for c in str(value))
    return text if len(text) <= limit else text[: limit - 3] + "..."


def folder_id(name):
    if name in ASSIGNMENTS:
        return name
    slug = ASSIGNMENTS.get(name[:2])
    if slug and name.startswith(slug) and COPY_SUFFIX.fullmatch(name[len(slug):]):
        return name[:2]
    return None


def scan(root):
    """Find each assignment folder's own result.json.

    A result.json deeper inside an assignment folder is usually a test fixture
    (57 and 63 are asked to make them), so it is never counted.
    """
    found, folders, notes, zips = [], set(), [], []
    stack, visited = [(root, 0, None)], 0
    while stack:
        path, depth, owner = stack.pop()
        shown = clean(os.path.relpath(path, root))
        visited += 1
        if visited > MAX_DIRS:
            notes.append(f"SCAN INCOMPLETE: stopped after {MAX_DIRS} folders; missing list may be wrong")
            break
        own = folder_id(os.path.basename(path))
        if own and owner and own != owner:
            notes.append(f"not counted, inside assignment {owner}: {shown}")
            continue
        try:
            with os.scandir(path) as handle:
                entries = sorted(handle, key=lambda e: e.name)
        except OSError as error:
            notes.append(f"SCAN INCOMPLETE: cannot list {shown}: {error.strerror}")
            continue
        owner = own or owner
        if own:
            folders.add(own)
        result, children = False, []
        for entry in entries:
            if entry.name == "result.json":
                result = True
            elif entry.is_symlink():
                if folder_id(entry.name):
                    notes.append(f"symlink not followed: {clean(os.path.relpath(entry.path, root))}")
            elif entry.is_dir(follow_symlinks=False):
                if entry.name not in SKIP_DIRS and not entry.name.startswith("."):
                    children.append((entry.path, depth + 1, owner))
            elif entry.name.lower().endswith(".zip"):
                zips.append(clean(os.path.relpath(entry.path, root)))
        if result and own:
            found.append((own, path))
            continue
        if result:
            notes.append(f"not counted, not directly in an assignment folder: {shown}/result.json")
        if children and depth >= MAX_DEPTH:
            notes.append(f"SCAN INCOMPLETE: folders below {shown} are too deep")
        else:
            stack.extend(reversed(children))
    if zips:
        notes.append(f"zip files not opened ({len(zips)}): {clean(', '.join(zips), 300)}")
    return found, folders, notes


def unique_keys(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError(f"key {clean(key, 30)!r} appears twice")
        data[key] = value
    return data


def reject_constant(name):
    raise ValueError(f"{name} is not valid JSON")


def read_result(path):
    if os.path.islink(path):
        raise ValueError("it is a symlink, not followed")
    # O_NONBLOCK keeps a planted named pipe from hanging the open.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with open(path, "rb", opener=lambda name, _: os.open(name, flags)) as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError("it is not a regular file")
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError(f"it is larger than {MAX_BYTES} bytes")
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_keys,
                      parse_constant=reject_constant)
    if not isinstance(data, dict):
        raise ValueError("it is not a JSON object")
    return hashlib.sha256(raw).hexdigest(), data


def is_count(value):
    return type(value) is int and value >= 0


def artifact_problem(value, slug, folder):
    """Say why an artifact path is unusable, looking only inside its own folder."""
    if value.startswith(("/", "~")) or "\\" in value or re.match(r"[A-Za-z]:", value):
        return "is not a relative path"
    parts = [p for p in value.split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        return "leaves the assignment folder"
    if parts[:2] == ["spikes", "cloud-verification"]:
        parts = parts[2:]
        if parts[:1] != [slug]:
            return "leaves the assignment folder"
    if folder_id(parts[0]) and parts[0] != slug:
        return "leaves the assignment folder"
    if parts[0] == slug:
        parts = parts[1:]
    path, mode = folder, 0
    for part in parts:
        path = os.path.join(path, part)
        try:
            mode = os.lstat(path).st_mode
        except (OSError, ValueError):
            return "was not returned"
        if stat.S_ISLNK(mode):
            return "goes through a symlink, not followed"
    return None if stat.S_ISREG(mode) else "is not a file"


def strings_in(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, dict)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from strings_in(item)


def check(data, number, folder):
    """Return contract violations (errors) and points to read (notes)."""
    errors, notes = [], []
    absent = sorted(FIELDS - data.keys())
    if absent:
        errors.append("missing fields: " + ", ".join(absent))
    extra = sorted(data.keys() - FIELDS)
    if extra:
        notes.append("extra fields: " + clean(", ".join(extra)))
    if "id" in data and data["id"] != number:
        errors.append(f"id is {clean(repr(data['id']), 30)}, folder is {number!r}")
    base = data.get("base")
    if "base" in data and not (isinstance(base, str) and re.fullmatch(r"[0-9a-f]{40}", base)):
        errors.append(f"base is not a full Git SHA: {clean(repr(base), 50)}")
    status = data.get("status")
    if "status" in data and status not in STATUSES:
        errors.append(f"status is not allowed: {clean(repr(status), 40)}")
    for key in TEXTS:
        value = data.get(key)
        if key in data and not (isinstance(value, str) and value.strip()):
            errors.append(f"{key} must be non-empty text")
        elif key in data and re.fullmatch(r"<.*>", value.strip()):
            errors.append(f"{key} still holds the template placeholder")
    for key in LISTS:
        if key in data and not isinstance(data[key], list):
            errors.append(f"{key} must be a list")
    commands = data.get("commands")
    if isinstance(commands, list) and not all(isinstance(c, (str, dict)) and c for c in commands):
        errors.append("commands holds an empty or non-text entry")

    counts = [data.get(key) for key in COUNTS]
    for key, value in zip(COUNTS, counts):
        if key in data and not is_count(value):
            errors.append(f"{key} must be a whole number of 0 or more")
    if all(map(is_count, counts)):
        tested, matched, mismatched = counts
        if tested != matched + mismatched:
            errors.append(f"tested {tested} is not matched {matched} + mismatched {mismatched}")
        if tested and commands == []:
            errors.append("claims executed cases but lists no command")
        if status == "verified" and mismatched:
            errors.append(f"status is verified with {mismatched} mismatched")
        if status == "discrepancy" and tested and not mismatched:
            notes.append("status is discrepancy but nothing is counted as mismatched")
    controls = data.get("controls")
    if "controls" in data:
        pair = [controls.get(k) for k in ("run", "caught")] if isinstance(controls, dict) else [None]
        if not all(map(is_count, pair)):
            errors.append("controls needs whole numbers for run and caught")
        elif pair[1] > pair[0]:
            errors.append(f"controls caught {pair[1]} is more than run {pair[0]}")
        elif pair[0] and commands == []:
            errors.append("claims executed controls but lists no command")

    artifacts = data.get("artifacts")
    if artifacts == [] and status in ("verified", "discrepancy"):
        errors.append(f"status is {status} but no artifact is listed")
    for item in artifacts if isinstance(artifacts, list) else []:
        value = item.get("path") if isinstance(item, dict) else item
        if not isinstance(value, str) or not value.strip():
            errors.append("artifacts holds an entry without a path")
        elif "://" in value:
            notes.append(f"artifact is a link, not checked: {clean(value)}")
        else:
            problem = artifact_problem(value, ASSIGNMENTS[number], folder)
            if problem:
                errors.append(f"artifact {clean(value)!r} {problem}")
    if any(MACHINE_PATH.search(text) for text in strings_in(data)):
        notes.append("contains a machine path; remove it before sharing")
    return errors, notes


def review_state(value):
    word = value.strip().rstrip(".").casefold() if isinstance(value, str) else ""
    if word in REVIEW_OK:
        return "passed"
    return "pending" if not word or word.startswith("pending") else "read it"


def outcome(record):
    if record["errors"]:
        return "INVALID"
    if record["status"] == "blocked":
        return "BLOCKED"
    if record["caught"] < record["run"]:
        return "FAILED"
    if not record["tested"]:
        return "UNEXECUTED"
    if record["status"] != "verified":
        return record["status"].upper()
    if not record["run"]:
        return "NO-CONTROL"
    if record["base"] != PINNED:
        return "OTHER-BASE"
    return "ACCEPTED" if record["review"] == "passed" else "REVIEW"


def load(number, folder, root):
    record = {"id": number, "folder": clean(os.path.relpath(folder, root), 200), "digest": None,
              "status": None, "base": None, "review": None, "run": None, "caught": None,
              **dict.fromkeys(COUNTS), "errors": [], "notes": []}
    try:
        record["digest"], data = read_result(os.path.join(folder, "result.json"))
        record["errors"], record["notes"] = check(data, number, folder)
    except (OSError, ValueError, RecursionError) as error:
        reason = error.strerror if isinstance(error, OSError) else error
        record["errors"] = [f"cannot read result.json: {clean(reason)}"]
    else:
        if data.get("status") in STATUSES:
            record["status"] = data["status"]
        base = data.get("base")
        if isinstance(base, str) and re.fullmatch(r"[0-9a-f]{40}", base):
            record["base"] = base
        record.update({k: data[k] for k in COUNTS if is_count(data.get(k))})
        if isinstance(data.get("controls"), dict):
            record.update({k: data["controls"][k] for k in ("run", "caught")
                           if is_count(data["controls"].get(k))})
        record["review"] = review_state(data.get("review"))
        if record["review"] == "read it":
            record["notes"].append(f"review says: {clean(data['review'], 160)}")
    record["outcome"] = outcome(record)
    return record


def collect(root):
    found, folders, notes = scan(root)
    records = [load(number, folder, root) for number, folder in found]
    records.sort(key=lambda r: (r["id"], r["folder"]))
    by_id, results, duplicates, bases = {}, {}, {}, {}
    for record in records:
        by_id.setdefault(record["id"], []).append(record)
        if record["base"]:
            bases.setdefault(record["base"], set()).add(record["id"])
    for number, copies in by_id.items():
        same = copies[0]["digest"] and len({r["digest"] for r in copies}) == 1
        if len(copies) > 1:
            duplicates[number] = "identical" if same else "conflicting"
        best = min(copies, key=lambda r: len(r["errors"]))
        results[number] = best["outcome"] if len(copies) == 1 or same else "CONFLICT"

    def ids(test):
        return sorted({r["id"] for r in records if test(r)})

    return {
        "pinned_base": PINNED,
        "outcomes": results,
        "missing": sorted(ASSIGNMENTS.keys() - by_id.keys()),
        "folder_without_result": sorted(folders - by_id.keys()),
        "duplicates": duplicates,
        "unexecuted": ids(lambda r: r["tested"] == 0),
        "failed": ids(lambda r: r["mismatched"] or r["outcome"] in ("FAILED", "DISCREPANCY")
                      or (r["run"] or 0) > (r["caught"] or 0)),
        "no_control": ids(lambda r: r["run"] == 0),
        "review_pending": ids(lambda r: r["review"] == "pending"),
        "review_to_read": ids(lambda r: r["review"] == "read it"),
        "bases": {base: sorted(members) for base, members in sorted(bases.items())},
        "base_conflicts": sorted(n for n, copies in by_id.items()
                                 if len({r["base"] for r in copies if r["base"]}) > 1),
        "records": records,
        "scan_notes": notes,
    }


def render(report):
    def cell(value):
        return "?" if value is None else str(value)

    rows = [("ASSIGNMENT", "OUTCOME", "STATUS", "BASE", "TESTED", "MATCH", "MISMATCH",
             "CONTROLS", "REVIEW")]
    for r in report["records"]:
        shown = report["outcomes"][r["id"]]
        rows.append((ASSIGNMENTS[r["id"]], shown if shown == "CONFLICT" else r["outcome"],
                     cell(r["status"]), "pinned" if r["base"] == PINNED else cell(r["base"])[:10],
                     *(cell(r[k]) for k in COUNTS), f"{cell(r['caught'])}/{cell(r['run'])}",
                     cell(r["review"])))
    widths = [max(map(len, column)) for column in zip(*rows)]
    lines = ["  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in rows]
    lines += ["", f"{len(report['outcomes'])} of {len(ASSIGNMENTS)} assignments returned a "
              "result.json. CONTROLS is caught/run."]
    for name, meaning in MEANING.items():
        members = [n for n, value in sorted(report["outcomes"].items()) if value == name]
        if members:
            lines.append(f"  {name} ({len(members)}): {' '.join(members)}  [{meaning}]")

    lines += ["", "To check (an assignment can appear on several lines)"]
    for label, key in (("Missing", "missing"), ("Folder without result.json", "folder_without_result"),
                       ("Unexecuted", "unexecuted"), ("Failed or mismatched", "failed"),
                       ("No control run", "no_control"), ("Review pending", "review_pending"),
                       ("Review text to read", "review_to_read"),
                       ("Copies on different bases", "base_conflicts")):
        lines.append(f"  {label} ({len(report[key])}): {' '.join(report[key]) or 'none'}")
    copies = ", ".join(f"{n} {kind}" for n, kind in sorted(report["duplicates"].items()))
    lines.append(f"  Duplicates ({len(report['duplicates'])}): {copies or 'none'}")
    lines.append("  Bases: " + ("CONFLICTING" if len(report["bases"]) > 1 else "no conflict"))
    for base, members in report["bases"].items():
        lines.append(f"    {base}{' (pinned)' if base == PINNED else ''}: {' '.join(members)}")

    details = [(r, text) for r in report["records"]
               for text in [f"ERROR {e}" for e in r["errors"]] + [f"note  {n}" for n in r["notes"]]]
    if details:
        lines += ["", "Details"] + [f"  {r['id']} {r['folder']}: {text}" for r, text in details]
    if report["scan_notes"]:
        lines += ["", "Scan notes"] + [f"  {note}" for note in report["scan_notes"]]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", help="folder that holds the returned assignment folders")
    parser.add_argument("--json", action="store_true", help="print JSON instead of the table")
    args = parser.parse_args(argv)
    root = os.path.abspath(args.folder)
    if os.path.islink(root) or not os.path.isdir(root):
        print(f"error: not a real folder: {clean(args.folder, 200)}", file=sys.stderr)
        return 2
    report = collect(root)
    print(json.dumps(report, indent=2) if args.json else render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
