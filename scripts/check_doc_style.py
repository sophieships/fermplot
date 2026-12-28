#!/usr/bin/env python3
"""Check relative Markdown file links and heading anchors across tracked documentation.

Usage: check_doc_style.py [--root DIR] [--staged | --prune] [FILE ...]

With FILE, checks those files. Without, checks every tracked or untracked Markdown file
except ``NOT_CHECKED`` and the files in ``EXEMPT``. A listed file that passes must leave
the exemption list. ``--staged`` checks staged Markdown files against the staged list.
``--prune`` removes each listed file that passes or is skipped. Exits 1 on any fault.
"""

from __future__ import annotations

import re
import subprocess
import sys
import unicodedata
from fnmatch import fnmatch
from pathlib import Path
from urllib.parse import unquote

REPO_ROOT = Path(__file__).resolve().parent.parent

EXEMPT = "scripts/doc-style-exempt.txt"
# Adopted legal text, generated references, and fixture docs.
NOT_CHECKED = (
    "CODE_OF_CONDUCT.md",
    "docs/contracts/mcp/*",
    "docs/contracts/fixtures/*",
)

FENCE = re.compile(r"^(`{3,}|~{3,})(.*)$")
MARKDOWN_LINK = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")


def _heading_slug(title: str) -> str:
    """Match github-slugger on CommonMark ATX heading text."""
    title = re.sub(r"[ \t]+#+[ \t]*$", "", title.strip())
    if re.fullmatch(r"#+", title):
        return ""
    spans: list[str] = []

    def _save_code_span(match: re.Match[str]) -> str:
        inner = match.group(2)
        if len(inner) >= 2 and inner[0] == " " and inner[-1] == " " and inner.strip(" "):
            inner = inner[1:-1]
        spans.append(inner)
        return f"\x00{len(spans) - 1}\x00"

    plain = CODE_SPAN.sub(_save_code_span, title)
    plain = re.sub(r"!?\[([^\]]*)\]\((?:[^()]|\([^()]*\))*\)", r"\1", plain)
    plain = re.sub(r"!?\[([^\]]*)\]\[[^\]]*\]", r"\1", plain)
    plain = re.sub(r"\\([!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~])", r"\1", plain)
    plain = re.sub(r"(?<!\w)(_{1,3})(?=\S)(.+?)(?<=\S)\1(?!\w)", r"\2", plain)
    plain = re.sub(r"(\*{1,3}|~~)(?=\S)(.+?)(?<=\S)\1", r"\2", plain)
    plain = re.sub(r"\x00(\d+)\x00", lambda match: spans[int(match.group(1))], plain)
    out: list[str] = []
    for ch in plain.strip().lower():
        if ch in ("-", "_"):
            out.append(ch)
        elif ch == " ":
            out.append("-")
        elif unicodedata.category(ch)[0] in ("L", "M", "N"):
            out.append(ch)
    return "".join(out)


def _markdown_anchors(text: str) -> set[str]:
    anchors: set[str] = set()
    occurrences: dict[str, int] = {}
    fence = ""
    for raw in text.splitlines():
        stripped = raw.strip()
        marker = FENCE.fullmatch(stripped)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2]:
                fence = ""
            continue
        if marker:
            fence = marker[1]
            continue
        if re.match(r"^#{1,6}\s+", stripped):
            base = _heading_slug(re.sub(r"^#{1,6}\s+", "", stripped))
            if not base:
                continue
            if base in occurrences:
                count = occurrences[base] + 1
                candidate = f"{base}-{count}"
                while candidate in occurrences:
                    count += 1
                    candidate = f"{base}-{count}"
                occurrences[base] = count
                occurrences[candidate] = 0
                anchors.add(candidate)
            else:
                occurrences[base] = 0
                anchors.add(base)
    return anchors


def _link_faults(
    root: Path,
    name: str,
    text: str,
    anchor_cache: dict[Path, set[str]],
) -> list[tuple[int, str]]:
    """Verify relative Markdown file links and ``#anchor`` fragments inside ``root`` (skipping files outside ``root``)."""
    source = (root / name).resolve()
    if not source.is_relative_to(root):
        return []
    faults: list[tuple[int, str]] = []
    fence = ""
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        marker = FENCE.fullmatch(stripped)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2]:
                fence = ""
            continue
        if marker:
            fence = marker[1]
            continue
        for match in MARKDOWN_LINK.finditer(CODE_SPAN.sub("CODE", raw)):
            target = match.group(1).strip().split()[0]
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            file_part, fragment = target.split("#", 1) if "#" in target else (target, None)
            dest = (source.parent / file_part).resolve() if file_part else source
            if not dest.exists():
                faults.append((number, f'broken relative link: "{target}"'))
                continue
            if fragment and dest.suffix == ".md":
                anchors = anchor_cache.get(dest)
                if anchors is None:
                    anchors = _markdown_anchors(_read(dest))
                    anchor_cache[dest] = anchors
                if fragment not in anchors and unquote(fragment) not in anchors:
                    faults.append((number, f'broken heading anchor: "{target}"'))
    return faults


def _git(root: Path, *args: str) -> str | None:
    result = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, check=False, text=True, encoding="utf-8"
    )
    return result.stdout if result.returncode == 0 else None


def is_checked(name: str) -> bool:
    """Return whether the link check reads the Markdown file at this repository path."""
    return name.endswith(".md") and not any(fnmatch(name, pattern) for pattern in NOT_CHECKED)


def _read_exempt(text: str | None) -> set[str]:
    return {line for line in (text or "").splitlines() if line and not line.startswith("#")}


def _report(documents: dict[str, str], exempt: set[str], *, root: Path) -> int:
    total = 0
    anchor_cache: dict[Path, set[str]] = {}
    for name, text in sorted(documents.items()):
        faults = sorted(_link_faults(root, name, text, anchor_cache))
        if name not in exempt:
            for line, message in faults:
                print(f"{name}:{line}: {message}")
            total += len(faults)
        elif not faults:
            print(f"{name}: passes, so it leaves {EXEMPT}; run `make doc-style-prune`")
            total += 1
    return total


def _prune(path: Path, documents: dict[str, str], exempt: set[str], *, root: Path) -> int:
    if not path.is_file():
        return 0
    anchor_cache: dict[Path, set[str]] = {}
    lines = _read(path).splitlines()
    kept = [
        line
        for line in lines
        if line not in exempt
        or (line in documents and _link_faults(root, line, documents[line], anchor_cache))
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
        name: _git(root, "show", f":{name}") or "" for name in names.split("\0") if is_checked(name)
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
    """Check the named files, the staged files or every checked file, and print broken links."""
    root = REPO_ROOT
    if argv[:1] == ["--root"]:
        root, argv = Path(argv[1]).resolve(), argv[2:]
    mode = argv.pop(0) if argv[:1] in (["--staged"], ["--prune"]) else None
    exempt_path = root / EXEMPT
    if argv:
        total = _report(_named(root, argv), set(), root=root)
    elif mode == "--staged":
        total = _report(_staged(root), _read_exempt(_git(root, "show", f":{EXEMPT}")), root=root)
    else:
        documents = _tree(root)
        if documents is None:
            print(f"check_doc_style: {root} is not a git work tree")
            return 1
        exempt = _read_exempt(_read(exempt_path) if exempt_path.is_file() else None)
        if mode == "--prune":
            return _prune(exempt_path, documents, exempt, root=root)
        total = _report(documents, exempt, root=root)
        for name in sorted(exempt - documents.keys()):
            print(f"{name}: {EXEMPT} lists it, but the check skips it; run `make doc-style-prune`")
            total += 1
    if total:
        print(f"{total} documentation check fault(s).")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
