#!/usr/bin/env python3
"""Check the documents written in plain technical English (docs/README.md).

Usage: check_doc_style.py [--root DIR] [FILE ...]. With no file it checks every file
that ``CHECKED`` matches. It prints one line per fault and exits 1 when it finds one.
Add a contract to ``CHECKED`` in the pull request that converts it.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

CHECKED = (
    "GLOSSARY.md",
    "SECURITY.md",
    "docs/README.md",
    "docs/adr/*.md",
    "docs/agents/domain.md",
    "docs/agents/write-path.md",
    "docs/architecture.md",
    "docs/contracts/analysis-choices.md",
    "docs/contracts/ingestion-worker.md",
    "docs/contracts/measurement-rw.md",
    "docs/contracts/metric-identity.md",
    "docs/contracts/run-data.md",
    "docs/contracts/scientific-response-jobs.md",
    "docs/glossary/*.md",
    "docs/ops/releases.md",
    "docs/run-bundle-pandas.md",
    "frontend/README.md",
)

MAX_SENTENCE_WORDS = 25
MAX_ADR_WORDS = 700
ADR_HEADINGS = [
    "Problem",
    "Decision",
    "Rejected options",
    "What would show it wrong",
    "Cost to reverse",
]

WORKING_WORDS = (
    r"fenc(?:e|es|ed|ing)|spine|slic(?:e|es|ed)|sweeps?|swept|restamp\w*|stamp(?:s|ed)?|"
    r"ledger|curator|publication|mint(?:s|ed)?|bump(?:s|ed)?|land(?:s|ed)|buys?|"
    r"leverag\w+|robust|seamless\w*|under the hood|source of truth|first-class"
)
REPLACED_TERMS = (
    r"audit ledger|audit log|biological replicate|data point|tenant|supersed\w+|"
    r"organisation|behaviour|colour|normalis\w+|labell\w+|modell\w+|centre|grey"
)
VAGUE_PHRASES = r"which is its own|in its own right|as such|in terms of|with respect to|and/or|etc\."
FUTURE = r"will|shall|going to"

_PARTICIPLES = (
    r"\w{2,}ed|built|chosen|done|drawn|fed|found|given|held|kept|known|led|left|lost|made|meant|"
    r"paid|read|run|seen|sent|set|shown|taken|told|wed|written"
)
PASSIVE = re.compile(
    rf"\b(?:is|are|was|were|be|been|being)\s+(?:not\s+|then\s+|\w+ly\s+)?(?:{_PARTICIPLES})\b(?![-‐‑]\w)",
    re.IGNORECASE,
)
# A participle that describes a state has no actor to name.
STATE_WORDS = {"closed", "allowed", "required", "fixed", "limited", "signed", "based", "needed"}

SENTENCE_END = re.compile(r"(?<=[.?!])[\"')\]]*\s+(?=[A-Z`\"(\[*_]|fermPlot)")
WORD = re.compile(r"[A-Za-z0-9][\w'’/%°.-]*")
_SECTION_TITLE = r'"[^"\s](?:[^"]*[^"\s])?"'
_CONTRACT_REFERENCE = rf"`(?:[\w-]+/)+[\w.-]+\.md`, {_SECTION_TITLE}(?: and {_SECTION_TITLE})?"
ADR_RULE = re.compile(rf"Rule: {_CONTRACT_REFERENCE}(?:,? and {_CONTRACT_REFERENCE})?\.")


def _blocks(text: str) -> list[tuple[int, str]]:
    """Return (line number, prose) for each paragraph and each list item."""
    blocks: list[tuple[int, str]] = []
    current: list[str] = []
    start = 0
    in_code = False

    def close() -> None:
        if current:
            blocks.append((start, " ".join(current)))
            current.clear()

    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            close()
            continue
        is_term = re.fullmatch(r"\*\*[^*]+\*\*:", stripped)
        if in_code or not stripped or is_term or stripped.startswith(("#", "|", "<!--", "_Avoid_")):
            close()
            continue
        if re.match(r"(?:[-*]|\d+\.)\s", stripped):
            close()
        if not current:
            start = number
        current.append(stripped)
    close()
    return blocks


def _plain(block: str) -> str:
    """Remove markup, code names and citations, which are not prose."""
    block = re.sub(r"`[^`]*`", "CODE", block)
    block = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", block)
    block = re.sub(r"\((?:CODE|ADR-\d+|same evidence)[^()]*\)", "", block)
    block = re.sub(r"^(?:[-*]|\d+\.)\s+", "", block)
    block = re.sub(r"^(?:Rule|Reason): .*$", "", block)
    return re.sub(r"[*_]{1,2}", "", block)


def _prose_faults(text: str) -> list[tuple[int, str]]:
    faults: list[tuple[int, str]] = []
    for line, block in _blocks(text):
        plain = _plain(block)
        for sentence in SENTENCE_END.split(plain):
            words = WORD.findall(sentence)
            if len(words) > MAX_SENTENCE_WORDS:
                faults.append((line, f"{len(words)} words in one sentence: {sentence[:70]}..."))
            for match in PASSIVE.finditer(sentence):
                if match.group(0).split()[-1].lower() not in STATE_WORDS:
                    faults.append((line, f'passive, name the actor: "{match.group(0)}"'))
        for label, pattern in (
            ("working word", WORKING_WORDS),
            ("replaced term or spelling", REPLACED_TERMS),
            ("vague phrase", VAGUE_PHRASES),
            ("future tense", FUTURE),
        ):
            for match in re.finditer(rf"\b(?:{pattern})(?!\w)", plain, re.IGNORECASE):
                faults.append((line, f'{label}: "{match.group(0)}"'))
    for number, line in enumerate(text.splitlines(), 1):
        if line.startswith("#") and re.search(r"20\d\d-\d\d-\d\d|amendment", line, re.IGNORECASE):
            faults.append((number, "heading holds a date or says amendment"))
    return faults


def _adr_faults(text: str) -> list[tuple[int, str]]:
    faults: list[tuple[int, str]] = []
    lines = text.splitlines()
    if not lines or not re.match(r"# ADR-\d{4}: \S", lines[0]):
        faults.append((1, "title is not '# ADR-NNNN: <the decision as one sentence>'"))
    headings = [line[3:] for line in lines if line.startswith("## ")]
    if headings != ADR_HEADINGS:
        faults.append((1, f"sections are {headings}, expected {ADR_HEADINGS}"))
    decision = re.search(r"^## Decision\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    if decision is None or not any(ADR_RULE.fullmatch(block) for _, block in _blocks(decision[1])[1:]):
        faults.append((1, "no 'Rule: <contract>, \"<section>\".' line after the decision"))
    for number, line in enumerate(lines, 1):
        if re.match(r"\**(?:Status|Date)\**:", line):
            faults.append((number, "status or date line"))
    count = len(text.split())
    if count > MAX_ADR_WORDS:
        faults.append((1, f"{count} words, limit {MAX_ADR_WORDS}"))
    return faults


def check(path: Path) -> list[tuple[int, str]]:
    """Return the faults of one document as (line, message)."""
    text = path.read_text(encoding="utf-8")
    faults = _prose_faults(text)
    if re.fullmatch(r"\d{4}-.*\.md", path.name) and path.parent.name == "adr":
        faults += _adr_faults(text)
    return sorted(faults)


def main(argv: list[str]) -> int:
    """Check the named files, or every checked file, and print the faults."""
    root = REPO_ROOT
    if argv[:1] == ["--root"]:
        root, argv = Path(argv[1]).resolve(), argv[2:]
    paths = [Path(arg).resolve() for arg in argv]
    if not paths:
        paths = sorted(path for pattern in CHECKED for path in root.glob(pattern))
    total = 0
    for path in paths:
        for line, message in check(path):
            print(f"{path.relative_to(root)}:{line}: {message}")
            total += 1
    if total:
        print(f"{total} faults. The rules are in docs/README.md, 'How to write a document'.")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
