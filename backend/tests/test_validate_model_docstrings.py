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


def test_domain_aggregate_exposes_every_partition_model():
    import inspect
    from importlib import import_module

    from app.models import domain
    from app.models.base import Base

    partition_models = set()
    for name in (
        "core",
        "analysis",
        "experiment_conditions",
        "experiments",
        "runs",
        "responses",
        "response_definitions",
        "response_spec_metrics",
        "retained",
        "retained_balance",
        "artifacts",
        "boards",
        "delegation",
        "reports",
        "channels",
        "metrics",
        "clock_alignment",
        "run_calibrations",
        "run_gas",
        "run_opening_amounts",
        "run_events",
        "run_solutions",
        "run_volumes",
        "staged_sources",
        "corpus",
        "source_profiles",
        "source_profile_scan",
        "source_file_splits",
        "source_file_batches",
        "command_receipts",
        "jobs",
        "preparation",
        "curation_replay",
        "organisms",
        "species",
        "vessels",
    ):
        module = import_module(f"app.models.{name}")
        for model_name, model in inspect.getmembers(module, inspect.isclass):
            if model.__module__ != module.__name__ or not hasattr(model, "__tablename__"):
                continue
            assert getattr(domain, model_name) is model
            assert model.metadata is Base.metadata
            assert model.__mapper__.registry is Base.registry
            partition_models.add(model)
    assert partition_models == {
        model
        for _, model in inspect.getmembers(domain, inspect.isclass)
        if hasattr(model, "__tablename__")
    }
