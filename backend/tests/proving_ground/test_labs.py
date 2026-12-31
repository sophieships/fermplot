import pytest
from pydantic import ValidationError

from tests.proving_ground.manifest import LABS, Lab, load


def test_unobservable_answer_is_rejected():
    recipe = load(LABS / "cho").model_dump()
    recipe["answers"][0]["unit"] = "mg/L"
    with pytest.raises(ValidationError, match="No source for Glucose"):
        Lab.model_validate(recipe)


@pytest.mark.synth
def test_replaying_the_lab_reproduces_every_file_and_the_key(tmp_path):
    from tests.proving_ground.generate import generate

    a, b = tmp_path / "a", tmp_path / "b"
    truth = generate(LABS / "ecoli", a)
    generate(LABS / "ecoli", b)
    assert {p.relative_to(a): p.read_bytes() for p in a.rglob("*") if p.is_file()} == {
        p.relative_to(b): p.read_bytes() for p in b.rglob("*") if p.is_file()
    }
    assert truth.answers[0].value == pytest.approx(1.719887)
    assert truth.readings["Sugar panel.csv"][6].row == 6


def test_evidence_flags_a_second_copy_even_when_the_value_is_right(tmp_path):
    from tests.proving_ground.generate import Point
    from tests.proving_ground.imports import inspect_file

    path = tmp_path / "sensor.csv"
    path.write_text("Time (h),Temperature (C)\n0,21\n1,22\n1,22\n")
    expected = [
        Point(
            row=i + 2, column=2, vessel="V01", metric="Temperature", unit="C", time=i, value=21 + i
        )
        for i in range(2)
    ]
    result = inspect_file(path, expected)
    assert result.status == "silently wrong import"
    assert result.unexpected == 1
    assert result.first_unexpected is not None
    assert result.first_unexpected.row == 4
