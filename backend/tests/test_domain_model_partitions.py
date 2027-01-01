"""Completeness guard ensuring app.models.domain exposes every model partition."""

import inspect
from importlib import import_module

from app.models import domain
from app.models.base import Base

_PARTITION_MODULES = (
    "core",
    "oidc",
    "analysis",
    "experiment_conditions",
    "experiments",
    "runs",
    "reference_sets",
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
    "notes",
    "run_opening_amounts",
    "run_quantities",
    "run_events",
    "run_solutions",
    "run_volumes",
    "sample_imports",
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
)


def test_domain_aggregate_exposes_every_partition_model():
    partition_models = set()
    for name in _PARTITION_MODULES:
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
