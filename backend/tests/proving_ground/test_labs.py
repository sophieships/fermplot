import pytest
from pydantic import ValidationError

from tests.proving_ground.manifest import LABS, Lab, load


def test_unobservable_answer_is_rejected():
    recipe = load(LABS / "cho").model_dump()
    recipe["answers"][0]["unit"] = "mg/L"
    with pytest.raises(ValidationError, match="No source for Glucose"):
        Lab.model_validate(recipe)
