"""Grade review answers against a private key after the analyst has finished."""

import argparse
from math import isclose
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, TypeAdapter, model_validator

from scripts.analysis_scoring.errors import relative_error


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    contributors: set[str]
    exclusions: dict[str, str]
    basis: Literal["run", "independent_unit"]
    unit: str | None
    count: int = Field(ge=0)
    value: FiniteFloat | None = None
    refusal: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def check_outcome(self) -> Self:
        if (self.value is None) == (self.refusal is None):
            raise ValueError("Supply a value or a refusal reason")
        return self


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected: Answer
    window: Literal["supplied", "chosen", "none"]
    truth: FiniteFloat | None = None

    @model_validator(mode="after")
    def check_truth(self) -> Self:
        if self.truth == 0:
            raise ValueError("Provide nonzero truth or omit it for tasks without relative error.")
        return self


class Grade(BaseModel):
    window: str
    errors: list[str]
    truth_relative_error: float | None = None


def grade(reference: Reference, answer: Answer | None) -> Grade:
    """Separate agreement with fermPlot from recovery of a nonzero simulated value."""
    result = Grade(window=reference.window, errors=[])
    if answer is None:
        result.errors.append("missing")
        return result
    expected = reference.expected
    for field in ("contributors", "exclusions", "basis", "unit", "count", "refusal"):
        if getattr(answer, field) != getattr(expected, field):
            result.errors.append(field)
    if answer.value is not None and expected.value is not None:
        if not isclose(answer.value, expected.value, abs_tol=1e-12):
            result.errors.append("value")
        if reference.truth is not None and not {"unit", "basis"}.intersection(result.errors):
            result.truth_relative_error = relative_error(answer.value, reference.truth)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("key", type=Path)
    parser.add_argument("answers", type=Path)
    args = parser.parse_args()
    try:
        key = TypeAdapter(dict[str, Reference]).validate_json(args.key.read_bytes())
    except ValueError as error:
        parser.error(f"Invalid key {args.key}: {error}")
    answers = TypeAdapter(dict[str, Answer]).validate_json(args.answers.read_bytes())
    if not key or answers.keys() - key.keys():
        parser.error("Use a nonempty key and only task IDs from that key")
    grades = {task: grade(reference, answers.get(task)) for task, reference in key.items()}
    print(TypeAdapter(dict[str, Grade]).dump_json(grades, indent=2).decode())
    return int(any(item.errors for item in grades.values()))


if __name__ == "__main__":
    raise SystemExit(main())
