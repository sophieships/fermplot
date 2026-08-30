"""Contract tests for the shared model-docstring validator."""

from types import ModuleType

from scripts.validate_model_docstrings import find_docstring_errors, main


def _module_with(*classes: type) -> ModuleType:
    module = ModuleType("fake_models")
    for cls in classes:
        setattr(module, cls.__name__, cls)
    return module


def test_missing_and_short_docstrings_are_reported():
    class Missing:
        __tablename__ = "missing"

    class Short:
        """Too short."""

        __tablename__ = "short"

    class Fine:
        """A model docstring that is comfortably longer than the fifty-character floor."""

        __tablename__ = "fine"

    class NotMapped:
        pass

    errors = find_docstring_errors([_module_with(Missing, Short, Fine, NotMapped)])

    assert errors == [
        "Missing: Missing docstring",
        "Short: Docstring too short (10 chars, min 50)",
    ]


def test_repository_models_pass():
    assert main() == 0
