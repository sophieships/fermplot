"""Contract tests for the Markdown link and anchor check (scripts/check_doc_style.py)."""

import contextlib
import importlib.util
import io
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "check_doc_style.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


test_changed = _load("test_changed_doc_style", REPO_ROOT / "scripts" / "test_changed.py")
doc_style = _load("check_doc_style_under_test", SCRIPT)


@dataclass(frozen=True)
class _Result:
    returncode: int
    stdout: str
    stderr: str = ""


BROKEN = "See [missing](missing.md).\n"
CLEAN = "The system processes each batch on arrival.\n"
EXEMPT = "scripts/doc-style-exempt.txt"


def _repository(root: Path, files: dict[str, str], *, git: bool = False) -> Path:
    if git:
        subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def _run(root: Path, *args: str) -> _Result:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        if args or (root / ".git").exists():
            code = doc_style.main(["--root", str(root), *args])
        else:
            files = [
                str(path)
                for path in sorted(root.rglob("*.md"))
                if doc_style.is_checked(path.relative_to(root).as_posix())
            ]
            code = doc_style.main(["--root", str(root), *files]) if files else 0
    return _Result(code, stdout.getvalue(), stderr.getvalue())


@pytest.mark.parametrize(
    "guide",
    ["docs/architecture.md", "frontend/README.md", "docs/ops/new-runbook.md"],
)
def test_a_docs_only_change_with_a_broken_link_fails_the_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], guide: str
) -> None:
    _repository(tmp_path, {guide: BROKEN})

    def run_doc_lane(command, *, cwd, env):
        if "ci-doc-style" not in command:
            return 0
        result = _run(tmp_path)
        print(result.stdout, end="")
        return result.returncode

    monkeypatch.setattr(test_changed, "run", run_doc_lane)

    assert test_changed.gate([guide], dry_run=False) == 1
    assert f'{guide}:1: broken relative link: "missing.md"' in capsys.readouterr().out


def test_every_markdown_file_is_checked_except_excluded_categories(tmp_path: Path) -> None:
    _repository(
        tmp_path,
        {
            "docs/ops/new-runbook.md": BROKEN,
            "CODE_OF_CONDUCT.md": BROKEN,
            "docs/contracts/mcp/agent-guide.md": BROKEN,
            "docs/contracts/fixtures/value-fidelity/README.md": BROKEN,
        },
    )

    result = _run(tmp_path)

    assert result.returncode == 1
    assert any(line.startswith("docs/ops/new-runbook.md:1:") for line in result.stdout.splitlines())
    assert "CODE_OF_CONDUCT.md" not in result.stdout
    assert "docs/contracts/mcp/" not in result.stdout
    assert "docs/contracts/fixtures/" not in result.stdout


def test_relative_links_and_heading_anchors_are_verified(tmp_path: Path) -> None:
    _repository(
        tmp_path,
        {
            "docs/target.md": "# Target doc\n\n## Valid section\n\nText.\n",
            "docs/source.md": (
                "# Source\n\n"
                "See [good](target.md#valid-section), [missing](missing.md), "
                "and [bad anchor](target.md#no-such-heading).\n\n"
                "```markdown\n"
                "[ignored](does-not-exist.md#nope)\n"
                "```\n"
            ),
        },
    )

    result = _run(tmp_path)

    assert result.returncode == 1
    assert 'docs/source.md:3: broken relative link: "missing.md"' in result.stdout
    assert 'docs/source.md:3: broken heading anchor: "target.md#no-such-heading"' in result.stdout
    assert "valid-section" not in result.stdout
    assert "does-not-exist.md" not in result.stdout


@pytest.mark.parametrize(
    ("headings", "good_anchor", "bad_anchor"),
    [
        ("# A — B\n", "a--b", "a-b"),
        ("## Notes\n\n## Notes\n\n## Notes\n", "notes-2", "notes-3"),
        ("## See [the guide](other.md)\n", "see-the-guide", "see-the-guideother-md"),
        (
            "## Using `foo_bar` and _italic_\n",
            "using-foo_bar-and-italic",
            "using-foo_bar-and-_italic_",
        ),
        ("## Title ##\n", "title", "title-"),
        ("## Café résumé\n", "café-résumé", "cafe-resume"),
    ],
    ids=[
        "em-dash-between-spaces",
        "duplicate-heading",
        "link-in-heading",
        "inline-code-and-emphasis-in-heading",
        "closing-hashes",
        "non-ascii-letter",
    ],
)
def test_heading_anchors_match_github_slugger(
    tmp_path: Path, headings: str, good_anchor: str, bad_anchor: str
) -> None:
    _repository(
        tmp_path,
        {
            "docs/other.md": "# Other\n",
            "docs/target.md": headings,
            "docs/source.md": (
                f"See [ok](target.md#{good_anchor}) and [wrong](target.md#{bad_anchor}).\n"
            ),
        },
    )

    result = _run(tmp_path)

    assert result.returncode == 1
    assert result.stdout.splitlines()[:-1] == [
        f'docs/source.md:1: broken heading anchor: "target.md#{bad_anchor}"'
    ]


def test_links_inside_inline_code_spans_are_ignored(tmp_path: Path) -> None:
    _repository(
        tmp_path,
        {
            "docs/source.md": (
                "Write `[example](missing.md#nope)` or `` `[nested](also-missing.md)` `` in prose, "
                "not [`real`](still-missing.md).\n"
            )
        },
    )

    result = _run(tmp_path)

    assert result.returncode == 1
    assert result.stdout.splitlines()[:-1] == [
        'docs/source.md:1: broken relative link: "still-missing.md"'
    ]


def test_an_exempt_file_is_skipped_until_it_passes(tmp_path: Path) -> None:
    _repository(tmp_path, {"docs/old.md": BROKEN, EXEMPT: "docs/old.md\n"}, git=True)
    skipped = _run(tmp_path)
    (tmp_path / "docs/old.md").write_text(CLEAN)

    passing = _run(tmp_path)

    assert skipped.returncode == 0, skipped.stdout
    assert passing.returncode == 1
    assert f"docs/old.md: passes, so it leaves {EXEMPT}" in passing.stdout


def test_prune_removes_only_the_listed_files_that_pass_or_are_gone(tmp_path: Path) -> None:
    _repository(
        tmp_path,
        {
            "docs/old.md": BROKEN,
            "docs/fixed.md": CLEAN,
            EXEMPT: "# Header.\ndocs/fixed.md\ndocs/gone.md\ndocs/old.md\n",
        },
        git=True,
    )
    before = _run(tmp_path)

    _run(tmp_path, "--prune")

    assert before.returncode == 1
    assert (tmp_path / EXEMPT).read_text() == "# Header.\ndocs/old.md\n"
    assert _run(tmp_path).returncode == 0


def test_the_staged_check_reads_the_staged_text(tmp_path: Path) -> None:
    runbook = "docs/ops/runbook.md"
    _repository(tmp_path, {runbook: BROKEN}, git=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", runbook], check=True)
    (tmp_path / runbook).write_text(CLEAN)

    result = _run(tmp_path, "--staged")

    assert result.returncode == 1
    assert f'{runbook}:1: broken relative link: "missing.md"' in result.stdout


def test_a_named_file_outside_the_root_is_skipped(tmp_path: Path) -> None:
    notes = tmp_path / "notes.md"
    notes.write_text(BROKEN)
    root = _repository(tmp_path / "repo", {})

    result = _run(root, str(notes))

    assert result.returncode == 0, result.stdout + result.stderr
