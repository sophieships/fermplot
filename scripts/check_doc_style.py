#!/usr/bin/env python3
"""Check the documents written in plain technical English (docs/README.md).

Usage: check_doc_style.py [--root DIR] [--staged | --prune] [FILE ...]

With FILE, it checks those files. Without, it checks every Markdown file that git tracks
or would add, except ``NOT_CHECKED`` and the files that ``EXEMPT`` lists. A listed file
that passes must leave the list. ``--staged`` checks the staged Markdown files against
the staged list. ``--prune`` removes each listed file that passes or that the check
skips. It prints one line per fault and exits 1 when it finds one.
"""

from __future__ import annotations

import re
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parent.parent

EXEMPT = "scripts/doc-style-exempt.txt"
# Adopted text and dated records: neither is rewritten.
NOT_CHECKED = ("CODE_OF_CONDUCT.md", "docs/evidence/*", "docs/performance/*")

MAX_SENTENCE_WORDS = 25
MAX_STEP_WORDS = 20
MAX_PARAGRAPH_SENTENCES = 6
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
VAGUE_PHRASES = (
    r"which is its own|in its own right|as such|in terms of|with respect to|and/or|etc\."
)
FUTURE = r"will|shall|going to"
MODALS = re.compile(r"\b(?:[Ss]hould|may|[Mm]ight|[Cc]ould)(?:n['’]t)?(?!\w)")

LIST_MARKER = re.compile(r"^(?:[-+*]|(?P<number>[0-9]{1,9})[.)])[ \t]+")
FENCE = re.compile(r"^(`{3,}|~{3,})(.*)$")
FRONT_MATTER = re.compile(
    r"\A---[ \t]*\n.*?^(?:---|\.\.\.)[ \t]*(?=\n|$)", re.DOTALL | re.MULTILINE
)
STEP_INTRO = re.compile(
    r"^(?:after|at|before|during|each|every|for|from|given|if|in|once|on|to|under|unless|until|"
    r"using|when|while|with|without)\s+[^,]+,\s*",
    re.IGNORECASE,
)
STEP_SUBJECTS = set(
    "a all an each every he i it she that the these they this those there we you".split()
)
STEP_SUFFIX_EXCEPTIONS = set(
    (
        "bleed breed bring cling embed exceed feed fling heed need ping proceed reseed ring seed "
        "shed shred sing sled sling speed spring sting string succeed swing wed weed wing wring"
    ).split()
)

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

SENTENCE_END = re.compile(
    r"(?<!\b(?i:e\.g\.|i\.e\.))(?<!\b(?i:cf\.|vs\.))"
    r"(?<=[.?!])[\"')\]]*\s+(?=[A-Z`\"(\[*_]|fermPlot)"
)
WORD = re.compile(r"[A-Za-z0-9][\w'’/%°.-]*")
_SECTION_TITLE = r'"[^"\s](?:[^"]*[^"\s])?"'
_CONTRACT_REFERENCE = rf"`(?:[\w-]+/)+[\w.-]+\.md`, {_SECTION_TITLE}(?: and {_SECTION_TITLE})?"
ADR_RULE = re.compile(rf"Rule: {_CONTRACT_REFERENCE}(?:,? and {_CONTRACT_REFERENCE})?\.")


def _blocks(text: str, *, include_tables: bool = False) -> list[tuple[int, str, int | None]]:
    """Return each block's line, text and enclosing numbered item's line, if any."""
    blocks: list[tuple[int, str, int | None]] = []
    current: list[str] = []
    items: list[tuple[int, int | None]] = []
    start = 0
    step = None
    fence = ""

    def close() -> None:
        if current:
            blocks.append((start, " ".join(current), step))
            current.clear()

    def end_items(indent: int) -> None:
        while items and indent < items[-1][0]:
            items.pop()

    if front_matter := FRONT_MATTER.match(text):
        first_line = front_matter[0].count("\n") + 1
    else:
        first_line = 0
    for number, line in enumerate(text.splitlines()[first_line:], first_line + 1):
        expanded = line.expandtabs(4)
        stripped = expanded.strip()
        indent = len(expanded) - len(expanded.lstrip())
        marker = FENCE.fullmatch(stripped)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2]:
                fence = ""
            continue
        if marker:
            close()
            end_items(indent)
            fence = marker[1]
            continue
        is_term = re.fullmatch(r"\*\*[^*]+\*\*:", stripped)
        if not stripped:
            close()
            continue
        if is_term or stripped.startswith(("#", "|", "<!--", "_Avoid_")):
            close()
            end_items(indent)
            if include_tables and stripped.startswith("|"):
                blocks.append((number, stripped, None))
            continue
        item = LIST_MARKER.match(stripped)
        if current and item and item["number"] and int(item["number"]) != 1:
            if not items or indent >= items[-1][0]:
                item = None
        if item:
            close()
            end_items(indent)
            items.append((indent + item.end(), number if item["number"] else None))
        if not current:
            if not item:
                end_items(indent)
            start = number
            step = items[-1][1] if items else None
        current.append(stripped)
    close()
    return blocks


def _plain(block: str) -> str:
    """Remove markup, code names and citations, which are not prose."""
    block = re.sub(r"`[^`]*`", "CODE", block)
    block = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", block)
    block = re.sub(r"\((?:CODE|ADR-\d+|same evidence)[^()]*\)", "", block)
    block = LIST_MARKER.sub("", block)
    block = re.sub(r"^(?:Rule|Reason): .*$", "", block)
    return re.sub(r"[*_]{1,2}", "", block)


def _step_faults(sentences: list[str]) -> list[str]:
    """Return faults for one numbered item."""
    faults = []
    count = sum(len(WORD.findall(sentence)) for sentence in sentences)
    if count > MAX_STEP_WORDS:
        faults.append(f"procedure step: {count} words, limit {MAX_STEP_WORDS}")
    if len(sentences) > 1:
        faults.append(f"procedure step: one sentence per step (found {len(sentences)})")
    if sentences and (first := WORD.search(STEP_INTRO.sub("", sentences[0], count=1))):
        word = first[0].rstrip(".")
        lower = word.lower()
        if lower in STEP_SUBJECTS or (
            lower.endswith(("ing", "ed")) and lower not in STEP_SUFFIX_EXCEPTIONS
        ):
            faults.append(f'procedure step: start with a command verb, not "{word}"')
    return faults


def _prose_faults(text: str, *, check_modals: bool) -> list[tuple[int, str]]:
    faults: list[tuple[int, str]] = []
    steps: dict[int, list[str]] = {}
    rules = [
        ("working word", WORKING_WORDS),
        ("replaced term or spelling", REPLACED_TERMS),
        ("vague phrase", VAGUE_PHRASES),
        ("future tense", FUTURE),
    ]
    for line, block, step in _blocks(text, include_tables=check_modals):
        plain = _plain(block)
        if check_modals:
            for match in MODALS.finditer(plain):
                faults.append((line, f'modal verb: "{match.group(0)}"'))
        if block.startswith("|"):
            continue
        sentences = [
            sentence.strip() for sentence in SENTENCE_END.split(plain) if WORD.search(sentence)
        ]
        if len(sentences) > MAX_PARAGRAPH_SENTENCES:
            faults.append(
                (
                    line,
                    f"paragraph length: {len(sentences)} sentences, limit {MAX_PARAGRAPH_SENTENCES}",
                )
            )
        if step is not None:
            steps.setdefault(step, []).extend(sentences)
        for sentence in sentences:
            words = WORD.findall(sentence)
            if len(words) > MAX_SENTENCE_WORDS:
                faults.append((line, f"{len(words)} words in one sentence: {sentence[:70]}..."))
            for match in PASSIVE.finditer(sentence):
                if match.group(0).split()[-1].lower() not in STATE_WORDS:
                    faults.append((line, f'passive, name the actor: "{match.group(0)}"'))
        for label, pattern in rules:
            for match in re.finditer(rf"\b(?:{pattern})(?!\w)", plain, re.IGNORECASE):
                faults.append((line, f'{label}: "{match.group(0)}"'))
    for line, sentences in steps.items():
        faults.extend((line, message) for message in _step_faults(sentences))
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
    if decision is None or not any(
        ADR_RULE.fullmatch(block) for _, block, _ in _blocks(decision[1])[1:]
    ):
        faults.append((1, "no 'Rule: <contract>, \"<section>\".' line after the decision"))
    for number, line in enumerate(lines, 1):
        if re.match(r"\**(?:Status|Date)\**:", line):
            faults.append((number, "status or date line"))
    count = len(text.split())
    if count > MAX_ADR_WORDS:
        faults.append((1, f"{count} words, limit {MAX_ADR_WORDS}"))
    return faults


def check(name: str, text: str) -> list[tuple[int, str]]:
    """Return the faults of one document as (line, message)."""
    path = PurePosixPath(name)
    check_modals = path == PurePosixPath("SECURITY.md") or path.is_relative_to("docs/contracts")
    faults = _prose_faults(text, check_modals=check_modals)
    if re.fullmatch(r"\d{4}-.*\.md", path.name) and path.parent.name == "adr":
        faults += _adr_faults(text)
    return sorted(faults)


def _git(root: Path, *args: str) -> str | None:
    result = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, check=False, text=True, encoding="utf-8"
    )
    return result.stdout if result.returncode == 0 else None


def is_checked(name: str) -> bool:
    """Return whether the style check reads the Markdown file at this repository path."""
    return name.endswith(".md") and not any(fnmatch(name, pattern) for pattern in NOT_CHECKED)


def _read_exempt(text: str | None) -> set[str]:
    return {line for line in (text or "").splitlines() if line and not line.startswith("#")}


def _report(documents: dict[str, str], exempt: set[str]) -> int:
    total = 0
    for name, text in sorted(documents.items()):
        faults = check(name, text)
        if name not in exempt:
            for line, message in faults:
                print(f"{name}:{line}: {message}")
            total += len(faults)
        elif not faults:
            print(f"{name}: passes, so it leaves {EXEMPT}; run `make doc-style-prune`")
            total += 1
    return total


def _prune(path: Path, documents: dict[str, str], exempt: set[str]) -> int:
    if not path.is_file():
        return 0
    lines = _read(path).splitlines()
    kept = [
        line
        for line in lines
        if line not in exempt or (line in documents and check(line, documents[line]))
    ]
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    print(f"{EXEMPT}: removed {len(lines) - len(kept)} files")
    return 0


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _named(root: Path, args: list[str]) -> dict[str, str]:
    documents = {}
    for arg in args:
        path = Path(arg).resolve()
        name = path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)
        documents[name] = _read(path)
    return documents


def _staged(root: Path) -> dict[str, str]:
    names = _git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z") or ""
    return {
        name: _git(root, "show", f":{name}") or ""
        for name in names.split("\0")
        if is_checked(name)
    }


def _tree(root: Path) -> dict[str, str] | None:
    names = _git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "*.md")
    if names is None:
        return None
    return {
        name: _read(root / name)
        for name in names.split("\0")
        if is_checked(name) and (root / name).is_file()
    }


def main(argv: list[str]) -> int:
    """Check the named files, the staged files or every checked file, and print the faults."""
    root = REPO_ROOT
    if argv[:1] == ["--root"]:
        root, argv = Path(argv[1]).resolve(), argv[2:]
    mode = argv.pop(0) if argv[:1] in (["--staged"], ["--prune"]) else None
    exempt_path = root / EXEMPT
    if argv:
        total = _report(_named(root, argv), set())
    elif mode == "--staged":
        total = _report(_staged(root), _read_exempt(_git(root, "show", f":{EXEMPT}")))
    else:
        documents = _tree(root)
        if documents is None:
            print(f"check_doc_style: {root} is not a git work tree")
            return 1
        exempt = _read_exempt(_read(exempt_path) if exempt_path.is_file() else None)
        if mode == "--prune":
            return _prune(exempt_path, documents, exempt)
        total = _report(documents, exempt)
        for name in sorted(exempt - documents.keys()):
            print(f"{name}: {EXEMPT} lists it, but the check skips it; run `make doc-style-prune`")
            total += 1
    if total:
        print(f"{total} faults. The rules are in docs/README.md, 'How to write a document'.")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
