"""Numbered procedure-step tests for the technical writing check (scripts/check_doc_style.py)."""

from pathlib import Path

import pytest

from tests.test_doc_style_check import _repository, _run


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
