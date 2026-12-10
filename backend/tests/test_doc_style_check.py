"""Contract tests for the technical writing check (scripts/check_doc_style.py)."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "check_doc_style.py"
SPEC = importlib.util.spec_from_file_location(
    "test_changed_doc_style", REPO_ROOT / "scripts" / "test_changed.py"
)
assert SPEC is not None and SPEC.loader is not None
test_changed = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = test_changed
SPEC.loader.exec_module(test_changed)

ADR = """# ADR-0042: A run has one vessel

## Problem

Two vessels shared one run.

## Decision

- A run has one vessel.

Rule: `docs/contracts/run-data.md`, "Vessels".

## Rejected options

- **Two vessels.** The plots mixed their readings.

## What would show it wrong

- A scientist needs two vessels in one run.

## Cost to reverse

Low. One database revision removes the check.
"""


def _check(tmp_path: Path, name: str, text: str) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "docs" / "adr" / name
    path.parent.mkdir(parents=True)
    path.write_text(text)
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path), str(path)],
        capture_output=True,
        check=False,
        text=True,
    )


SLOP = "The system will leverage a robust pipeline.\n"
CLEAN = "The system processes each batch on arrival.\n"
EXEMPT = "scripts/doc-style-exempt.txt"


def _repository(root: Path, files: dict[str, str]) -> Path:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def _run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), *args],
        capture_output=True,
        check=False,
        text=True,
    )


def test_a_document_in_clear_technical_prose_passes(tmp_path: Path) -> None:
    result = _check(tmp_path, "0042-one-vessel.md", ADR)

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout == ""


def test_scientific_passive_and_standard_terms_pass(tmp_path: Path) -> None:
    text = (
        "Net formation is defined as inventory change plus outflow minus inflow.\n"
        "Censored observations are excluded from the arithmetic mean.\n"
        "Biological replicates, data points, and leverage are checked before report publication.\n"
    )
    _repository(tmp_path, {"docs/contracts/balance.md": text})

    result = _run(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("sentence", "fault"),
    [
        (
            (
                "A scientist records the pH, dissolved oxygen, temperature, feed rate, "
                "stirrer speed, gas flow, head pressure, foam level, broth mass, liquid "
                "density, optical density, offline glucose, offline acetate, and final "
                "titer of each bioreactor vessel during every fed-batch campaign run."
            ),
            "docs/adr/0042-one-vessel.md:5: 40 words in one sentence",
        ),
        ("The pipeline is leveraging robust streaming.", 'slop phrase: "leveraging"'),
        ("One organisation owns the tenant.", 'replaced term or spelling: "organisation"'),
        ("The audit ledger holds each change.", 'replaced term or spelling: "audit ledger"'),
        ("fermPlot will delete the reading.", 'future tense: "will"'),
        ("This supersedes D09 for all runs.", 'history or defensive filler: "supersedes D09"'),
        (
            "This is not a claim that values match.",
            'history or defensive filler: "This is not a claim that"',
        ),
        ("The value is stored in terms of grams.", 'vague phrase: "in terms of"'),
    ],
)
def test_each_kind_of_fault_fails_with_its_line(tmp_path: Path, sentence: str, fault: str) -> None:
    result = _check(
        tmp_path, "0042-one-vessel.md", ADR.replace("Two vessels shared one run.", sentence)
    )

    assert result.returncode == 1
    assert fault in result.stdout


def test_status_stamps_fail(tmp_path: Path) -> None:
    _repository(
        tmp_path, {"docs/contracts/rules.md": "# Rules\n\n**Status:** Locked on 2026-09-05\n"}
    )

    result = _run(tmp_path)

    assert result.returncode == 1
    assert "docs/contracts/rules.md:3: dated status or lock stamp" in result.stdout


@pytest.mark.parametrize("name", ["SECURITY.md", "docs/contracts/nested/rules.md"])
def test_rules_report_modal_verbs(tmp_path: Path, name: str) -> None:
    _repository(tmp_path, {name: "The reader should ask, may wait, might leave or could return.\n"})

    result = _run(tmp_path)

    assert result.returncode == 1
    assert result.stdout.splitlines()[:-1] == [
        f'{name}:1: modal verb: "{word}"' for word in ("could", "may", "might", "should")
    ]


def test_modals_are_allowed_in_other_docs_and_code_spans(tmp_path: Path) -> None:
    _repository(
        tmp_path,
        {
            "docs/guide.md": "A reader may wait.\n",
            "docs/contracts-draft/notes.md": "A reader might wait.\n",
            "docs/contracts/rules.md": "A reader can wait. A reader must set `may_wait`.\n",
        },
    )

    result = _run(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


def test_lowercase_modals_in_contract_tables_are_the_only_table_faults(tmp_path: Path) -> None:
    table = (
        "| Action | Notes |\n"
        "| --- | --- |\n"
        "| The pump may stop. | The reading could change. The check is skipped. |\n"
        "| May 2022 | The setting is `could`. |\n"
        "| `name` | Could be empty. |\n"
    )
    _repository(tmp_path, {"docs/contracts/rules.md": table, "docs/guide.md": table})

    result = _run(tmp_path)

    assert result.returncode == 1
    assert result.stdout.splitlines()[:-1] == [
        'docs/contracts/rules.md:3: modal verb: "could"',
        'docs/contracts/rules.md:3: modal verb: "may"',
        'docs/contracts/rules.md:5: modal verb: "Could"',
    ]


def test_front_matter_and_month_names_are_allowed_in_contracts(tmp_path: Path) -> None:
    _repository(
        tmp_path,
        {
            "docs/contracts/rules.md": "---\nsummary: The pump may stop.\n---\nRevision 1 (May 2022).\n"
        },
    )

    result = _run(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


def test_modal_in_first_paragraph_after_front_matter_keeps_its_line(tmp_path: Path) -> None:
    _repository(
        tmp_path,
        {"SECURITY.md": "---\nsummary: The pump may stop.\n...\nThe pump could stop.\n"},
    )

    result = _run(tmp_path)

    assert result.returncode == 1
    assert result.stdout.splitlines()[:-1] == ['SECURITY.md:4: modal verb: "could"']


@pytest.mark.parametrize(
    ("step", "fault"),
    [
        (
            (
                "1. Record the final head pressure, dissolved oxygen, and temperature in the "
                "worksheet for each sample withdrawn from the bioreactor vessel after the "
                "final reading of the run.\n"
            ),
            "27 words, limit 25",
        ),
        ("1. The sample stays cool.\n", 'start with a command verb, not "The"'),
        ("1. On alpha, you open the run.\n", 'start with a command verb, not "you"'),
        ("1. Opening the file.\n", 'start with a command verb, not "Opening"'),
        ("1. Recorded the result.\n", 'start with a command verb, not "Recorded"'),
        ("1. Open the file. Read the result.\n", "one sentence per step (found 2)"),
    ],
)
def test_numbered_steps_report_length_or_form(tmp_path: Path, step: str, fault: str) -> None:
    _repository(tmp_path, {"guide.md": f"# Procedure\n\n{step}"})

    result = _run(tmp_path)

    assert result.returncode == 1
    assert f"guide.md:3: procedure step: {fault}" in result.stdout


def test_numbered_clause_enumerations_are_not_procedure_steps(tmp_path: Path) -> None:
    text = (
        "The model includes these terms in order:\n\n"
        "1. the block term, when the experiment has more than one block;\n"
        "2. each main effect, coded linearly or categorically;\n"
        "3. each two-factor interaction.\n"
    )
    _repository(tmp_path, {"docs/contracts/effects.md": text})

    result = _run(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "step",
    [
        "Rehearse the procedure.",
        "Don't close the tab.",
        "In the dashboard, open the run.",
        "On alpha, run the deploy script.",
        "From the checkout root, run `make ci`.",
        "Delete the old record and test data.",
        "Open the file and read the result.",
        "Bring the sample.",
        "Feed the sample into the reader.",
        "Each morning, check the alarm inbox.",
        "Using the AWS console, open the bucket.",
        "Reseed the plate.",
    ],
)
def test_steps_accept_commands_and_object_lists(tmp_path: Path, step: str) -> None:
    _repository(tmp_path, {"guide.md": f"1. {step}\n"})

    result = _run(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


def test_short_imperative_steps_pass(tmp_path: Path) -> None:
    _repository(
        tmp_path,
        {
            "guide.md": (
                "1) Open the file.\n"
                "2) If the light is red, stop.\n"
                "3) Give the operator these readings:\n"
                "   - The volume and temperature.\n"
                "   - The time of the reading.\n"
                "4) Record the final pressure in the worksheet for each sample from the vessel\n"
                "   after the last reading of this trial.\n"
                "\n   ~~~text\n   1. The literal output starts here.\n   ~~~\n"
                "\n5) Verify that the output matches.\n"
            )
        },
    )

    result = _run(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("abbreviation", ["e.g.", "i.e.", "cf.", "vs."])
def test_abbreviation_before_a_code_span_does_not_split_a_sentence(
    tmp_path: Path, abbreviation: str
) -> None:
    _repository(
        tmp_path,
        {"guide.md": "The pump runs. " * 5 + f"Use the sample value, {abbreviation} `default`.\n"},
    )

    result = _run(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


def test_wrapped_line_with_a_year_continues_the_paragraph(tmp_path: Path) -> None:
    _repository(tmp_path, {"guide.md": "The pump ran in\n2026. The readings match.\n"})

    result = _run(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


def test_one_can_interrupt_a_paragraph_and_following_numbers_continue_the_list(
    tmp_path: Path,
) -> None:
    _repository(
        tmp_path, {"guide.md": "The procedure starts here.\n1. The pump runs.\n2. It stops.\n"}
    )

    result = _run(tmp_path)

    assert result.returncode == 1
    assert result.stdout.splitlines()[:-1] == [
        'guide.md:2: procedure step: start with a command verb, not "The"',
        'guide.md:3: procedure step: start with a command verb, not "It"',
    ]


def test_a_paragraph_with_seven_sentences_reports_its_line(tmp_path: Path) -> None:
    _repository(tmp_path, {"guide.md": "# Notes\n\n" + "The pump runs.\n" * 7})

    result = _run(tmp_path)

    assert result.returncode == 1
    assert "guide.md:3: paragraph length: 7 sentences, limit 6" in result.stdout


def test_blank_lines_separate_short_paragraphs(tmp_path: Path) -> None:
    _repository(tmp_path, {"guide.md": "The pump runs.\n" * 5 + "\n" + "The pump stops.\n" * 6})

    result = _run(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


def test_a_code_name_and_an_avoid_line_are_not_prose(tmp_path: Path) -> None:
    text = ADR.replace(
        "Two vessels shared one run.",
        "The column `audit_ledger_is_robust` holds it.\n_Avoid_: tenant",
    )

    assert _check(tmp_path, "0042-one-vessel.md", text).returncode == 0


def test_an_adr_without_a_required_section_fails(tmp_path: Path) -> None:
    text = ADR.replace("## Cost to reverse\n\nLow. One database revision removes the check.\n", "")

    result = _check(tmp_path, "0042-one-vessel.md", text)

    assert result.returncode == 1
    assert "docs/adr/0042-one-vessel.md:1: sections are" in result.stdout


def test_adr_rule_pointer_accepts_contract_or_code_path(tmp_path: Path) -> None:
    text = ADR.replace(
        'Rule: `docs/contracts/run-data.md`, "Vessels".',
        "Rule: `backend/app/core/run_status.py`.",
    )

    result = _check(tmp_path, "0042-one-vessel.md", text)

    assert result.returncode == 0, result.stdout + result.stderr


def test_a_contract_pointer_in_the_cost_section_fails(tmp_path: Path) -> None:
    pointer = 'Rule: `docs/contracts/run-data.md`, "Vessels".'
    text = ADR.replace(f"{pointer}\n\n", "") + f"\n{pointer}\n"

    result = _check(tmp_path, "0042-one-vessel.md", text)

    assert result.returncode == 1
    assert "docs/adr/0042-one-vessel.md:1: no 'Rule:" in result.stdout


def test_an_empty_adr_reports_a_missing_title(tmp_path: Path) -> None:
    result = _check(tmp_path, "0042-one-vessel.md", "")

    assert result.returncode == 1
    assert (
        "docs/adr/0042-one-vessel.md:1: title is not '# ADR-NNNN: <the decision as one sentence>'"
        in result.stdout
    )


def test_a_dated_heading_fails(tmp_path: Path) -> None:
    result = _check(
        tmp_path, "0042-one-vessel.md", ADR.replace("## Problem", "## Problem (2026-08-29)")
    )

    assert result.returncode == 1
    assert "docs/adr/0042-one-vessel.md:3: heading holds a date or says amendment" in result.stdout


@pytest.mark.parametrize(
    "guide",
    ["docs/agents/domain.md", "frontend/README.md", "docs/ops/new-runbook.md"],
)
def test_a_docs_only_change_with_a_style_fault_fails_the_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], guide: str
) -> None:
    _repository(tmp_path, {guide: SLOP})

    def run_doc_lane(command, *, cwd, env):
        if "ci-doc-style" not in command:
            return 0
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(tmp_path)],
            cwd=cwd,
            env=env,
            capture_output=True,
            check=False,
            text=True,
        )
        print(result.stdout, end="")
        return result.returncode

    monkeypatch.setattr(test_changed, "run", run_doc_lane)

    assert test_changed.gate([guide], dry_run=False) == 1
    assert f'{guide}:1: slop phrase: "robust"' in capsys.readouterr().out


def test_every_markdown_file_is_checked_except_excluded_categories(tmp_path: Path) -> None:
    _repository(
        tmp_path,
        {
            "docs/ops/new-runbook.md": SLOP,
            "CODE_OF_CONDUCT.md": SLOP,
            "docs/evidence/2026-01-01-load.md": SLOP,
            "docs/contracts/mcp/agent-guide.md": SLOP,
            "docs/contracts/fixtures/value-fidelity/README.md": SLOP,
        },
    )

    result = _run(tmp_path)

    assert result.returncode == 1
    assert any(line.startswith("docs/ops/new-runbook.md:1:") for line in result.stdout.splitlines())
    assert "CODE_OF_CONDUCT.md" not in result.stdout
    assert "docs/evidence/" not in result.stdout
    assert "docs/contracts/mcp/" not in result.stdout
    assert "docs/contracts/fixtures/" not in result.stdout


def test_fenced_code_and_statistical_terms_do_not_false_positive(tmp_path: Path) -> None:
    text = (
        "# Regression diagnostics\n\n"
        "The diagonal elements are the observation leverages. "
        "The leverage a setting has bounds extrapolation. "
        "Use heteroskedasticity-robust standard errors. "
        "This does not guarantee zero downtime.\n\n"
        "Status: queued or running.\n\n"
        "```yaml\n"
        "# 2026-12-01\n"
        "status: queued\n"
        "Date: 2026-01-02\n"
        "```\n"
    )
    _repository(tmp_path, {"docs/ops/diagnostics.md": text})

    result = _run(tmp_path)

    assert result.returncode == 0, result.stdout + result.stderr


def test_bold_and_list_stamps_and_long_lowercase_steps_fail(tmp_path: Path) -> None:
    text = (
        "# Runbook\n\n"
        "- **Status:** Locked on 2026-11-01\n\n"
        "**Amendment (2026-09-05).** Replaces the old rule.\n\n"
        "1. run the full suite across every workspace and wait for the entire database migration "
        "check to complete before opening any pull request on the active development branch.\n"
    )
    _repository(tmp_path, {"docs/ops/bad.md": text})

    result = _run(tmp_path)

    assert result.returncode == 1
    assert "docs/ops/bad.md:3: dated status or lock stamp" in result.stdout
    assert "docs/ops/bad.md:5: dated status or lock stamp" in result.stdout
    assert "docs/ops/bad.md:7: procedure step:" in result.stdout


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


def test_an_exempt_file_is_skipped_until_it_passes(tmp_path: Path) -> None:
    _repository(tmp_path, {"docs/old.md": SLOP, EXEMPT: "docs/old.md\n"})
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
            "docs/old.md": SLOP,
            "docs/fixed.md": CLEAN,
            EXEMPT: "# Header.\ndocs/fixed.md\ndocs/gone.md\ndocs/old.md\n",
        },
    )
    before = _run(tmp_path)

    _run(tmp_path, "--prune")

    assert before.returncode == 1
    assert (tmp_path / EXEMPT).read_text() == "# Header.\ndocs/old.md\n"
    assert _run(tmp_path).returncode == 0


def test_the_staged_check_reads_the_staged_text(tmp_path: Path) -> None:
    runbook = "docs/ops/runbook.md"
    _repository(tmp_path, {runbook: SLOP})
    subprocess.run(["git", "-C", str(tmp_path), "add", runbook], check=True)
    (tmp_path / runbook).write_text(CLEAN)

    result = _run(tmp_path, "--staged")

    assert result.returncode == 1
    assert f'{runbook}:1: slop phrase: "robust"' in result.stdout


def test_a_named_file_outside_the_root_is_checked(tmp_path: Path) -> None:
    notes = tmp_path / "notes.md"
    notes.write_text(SLOP)
    root = _repository(tmp_path / "repo", {})

    result = _run(root, str(notes))

    assert result.returncode == 1
    assert f"{notes.resolve()}:1: slop phrase" in result.stdout
