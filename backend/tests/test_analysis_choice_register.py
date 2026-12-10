"""Guard the analysis choice register against unsupported rules and unclassified inputs."""

import importlib
import os
import pkgutil
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal, get_args, get_origin, get_type_hints

import pytest
from pydantic import BaseModel, Field, ValidationError
from pydantic.fields import FieldInfo

import app.schemas
from app.core.analysis_choice_types import ChoiceEffect, ChoiceKind, ChoiceLevel
from app.core.analysis_choices import ANALYSIS_CHOICES, FACTS, _assemble_choices
from app.core.analysis_effects_choices import EFFECTS_CHOICES
from app.core.analysis_event_choices import EVENT_CHOICES
from app.schemas import choice_coverage
from app.schemas.analysis_choice_records import ChoiceRecord, GuaranteeOrigin
from app.schemas.analysis_choices import CHOICE_LABELS, AnalysisChoicesRead
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.response_templates import RESPONSE_AUTHORING
from app.schemas.study_effects_screening import EffectsScreeningEffect


def _model_branches(annotation, discriminator=None):
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if discriminator is None:
            yield annotation, None
        else:
            for value in get_args(annotation.model_fields[discriminator].annotation):
                yield annotation, value
    elif get_origin(annotation) is Annotated:
        inner, *metadata = get_args(annotation)
        tag = next(
            (
                item.discriminator
                for item in metadata
                if isinstance(item, FieldInfo) and item.discriminator
            ),
            discriminator,
        )
        yield from _model_branches(inner, tag)
    else:
        for inner in get_args(annotation):
            yield from _model_branches(inner, discriminator)


def _covered_models():
    for info in pkgutil.walk_packages(app.schemas.__path__, f"{app.schemas.__name__}."):
        module = importlib.import_module(info.name)
        for model in vars(module).values():
            if not isinstance(model, type) or model.__module__ != module.__name__:
                continue
            path = vars(model).get("__analysis_choice_path__")
            if path is not None:
                if "." in path:
                    parent, field_name = path.split(".", 1)
                    field = getattr(module, parent).model_fields[field_name]
                    assert any(
                        branch is model
                        for branch, _ in _model_branches(field.annotation, field.discriminator)
                    ), path
                yield model, path


def _leaf_fields(model, prefix):
    if not issubclass(model, BaseModel):
        annotations = get_type_hints(model, include_extras=True)
        for name in model._fields:
            annotation = annotations[name]
            metadata = get_args(annotation)[1:] if get_origin(annotation) is Annotated else ()
            yield f"{prefix}.{name}", metadata
        return

    for name, field in model.model_fields.items():
        path = f"{prefix}.{name}"
        branches = list(_model_branches(field.annotation, field.discriminator))
        if not branches:
            yield path, field.metadata
        for nested, tag in branches:
            if "__analysis_choice_path__" in vars(nested):
                continue
            branch = tag if tag is not None else nested.__name__
            branch_path = f"{path}[{branch}]" if tag is not None or len(branches) > 1 else path
            yield from _leaf_fields(nested, branch_path)


def _check_classifications(leaves, claimed_paths):
    marks = [
        (path, item.reason)
        for path, metadata in leaves.items()
        for item in metadata
        if isinstance(item, NotAChoice)
    ]
    assert not (empty := [path for path, reason in marks if not reason.strip()]), (
        "Empty exclusion reason",
        sorted(empty),
    )

    claims = Counter(claimed_paths)
    claims.update(path for path, _ in marks)
    assert not (unclassified := leaves.keys() - claims.keys()), (
        "Unclassified leaves",
        sorted(unclassified),
    )
    assert not (unknown := claims.keys() - leaves.keys()), ("Unknown leaves", sorted(unknown))
    assert not (duplicates := [path for path, count in claims.items() if count != 1]), (
        "Multiple classifications",
        sorted(duplicates),
    )


def _check_register_coverage():
    _check_classifications(
        dict(leaf for model, path in _covered_models() for leaf in _leaf_fields(model, path)),
        (path for entry in ANALYSIS_CHOICES.values() for path in entry.schema_paths),
    )


@pytest.mark.core
def test_each_choice_bearing_leaf_has_one_classification():
    _check_register_coverage()


@pytest.mark.parametrize(
    ("annotation", "claimed_paths", "error"),
    [
        (int, (), "Unclassified leaves"),
        (
            Annotated[int, NotAChoice("Reports a computed value.")],
            ("Example.value",),
            "Multiple classifications",
        ),
        (Annotated[int, NotAChoice(" ")], (), "Empty exclusion reason"),
    ],
)
def test_invalid_field_classifications_fail_the_guard(annotation, claimed_paths, error):
    class Example(BaseModel):
        value: annotation

    with pytest.raises(AssertionError, match=rf"{error}.*Example.value"):
        _check_classifications(dict(_leaf_fields(Example, "Example")), claimed_paths)


def test_a_new_opted_in_schema_is_checked(monkeypatch):
    @choice_bearing()
    class NewSpec(BaseModel):
        __module__ = choice_coverage.__name__
        setting: int

    monkeypatch.setattr(choice_coverage, "NewSpec", NewSpec, raising=False)
    with pytest.raises(AssertionError, match=r"Unclassified leaves.*NewSpec.setting"):
        _check_register_coverage()


def test_screening_effect_fields_are_checked_by_the_register_guard(monkeypatch):
    monkeypatch.setitem(
        EffectsScreeningEffect.model_fields, "new_threshold", FieldInfo.from_annotation(float)
    )

    with pytest.raises(
        AssertionError, match=r"Unclassified leaves.*EffectsScreeningFit\.effects\.new_threshold"
    ):
        _check_register_coverage()


def test_a_new_discriminator_only_variant_requires_classification():
    class Existing(BaseModel):
        method: Literal["existing"]

    class New(BaseModel):
        method: Literal["new"]

    class Spec(BaseModel):
        calculation: Annotated[Existing | New, Field(discriminator="method")]

    with pytest.raises(
        AssertionError, match=r"Unclassified leaves.*Spec.calculation\[new\].method"
    ):
        _check_classifications(
            dict(_leaf_fields(Spec, "Spec")), ("Spec.calculation[existing].method",)
        )


def test_assembling_domains_rejects_a_duplicate_choice():
    key, entry = next(iter(EVENT_CHOICES.items()))
    with pytest.raises(ValueError, match=f"Duplicate analysis choice: {key}"):
        _assemble_choices([*EFFECTS_CHOICES.items(), (key, entry)], EVENT_CHOICES.items())


def test_choice_records_reject_unknown_keys():
    with pytest.raises(ValidationError, match="Unknown analysis choice"):
        ChoiceRecord(
            key="unknown_choice",
            value=True,
            origin=GuaranteeOrigin(kind="guarantee"),
            non_default=False,
        )


def test_register_responses_reject_unknown_keys():
    with pytest.raises(ValidationError, match="Unknown analysis choice"):
        AnalysisChoicesRead(
            choices={
                "unknown_choice": {
                    "kind": "guarantee",
                    "label": "Example",
                    "settable_at": (),
                    "made_before_results": False,
                    "affects": (),
                }
            },
            facts=FACTS,
            labels=CHOICE_LABELS,
            response_authoring=RESPONSE_AUTHORING,
        )


@pytest.mark.core
def test_default_rules_use_only_facts_available_when_the_choice_is_made():
    for key, entry in ANALYSIS_CHOICES.items():
        if entry.rule is None:
            continue
        for fact in entry.rule.facts:
            assert fact in FACTS, (key, fact)
            if entry.made_before_results:
                assert FACTS[fact] != "observed", (key, fact)


def test_rule_and_guarantee_evidence_is_collectable():
    nodes = set()
    for key, entry in ANALYSIS_CHOICES.items():
        if entry.kind == "default":
            assert entry.rule is not None, key
        if entry.rule is not None:
            assert entry.kind != "guarantee" and entry.rule.test and entry.rule.reason.strip(), key
            assert entry.rule.version > 0 and entry.rule.id.strip(), key
            nodes.add(entry.rule.test)
        if entry.kind == "guarantee":
            assert entry.enforced_by, key
            nodes.update(entry.enforced_by)
        else:
            assert not entry.enforced_by, key

    assert all("::" in node for node in nodes)
    repo = Path(__file__).resolve().parents[2]
    frontend = {node for node in nodes if node.startswith("frontend/")}
    for node in frontend:
        path, title = node.split("::", 1)
        assert re.search(rf"\bit\(['\"]{re.escape(title)}['\"]", (repo / path).read_text()), node
    excluded_env = {
        "CORE_ONLY_TEST_PATHS",
        "PYTEST_ADDOPTS",
        "PYTEST_XDIST_WORKER",
        "TEST_DATABASE_URL",
        "TEST_MIGRATION_DATABASE_URL",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-qq",
            "-p",
            "no:cacheprovider",
            *sorted(nodes - frontend),
        ],
        cwd=Path(__file__).resolve().parents[1],
        env={key: value for key, value in os.environ.items() if key not in excluded_env},
        capture_output=True,
        check=False,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.core
def test_a_signed_in_reader_without_a_workspace_gets_the_complete_register(
    api_client, principal_factory
):
    client = api_client(principal=principal_factory(roles=[]))
    response = client.get("/api/analysis-choices")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["facts"] == FACTS
    assert body["choices"].keys() == ANALYSIS_CHOICES.keys()
    labels = body["labels"]
    for group, keys in (
        ("kinds", get_args(ChoiceKind)),
        ("levels", get_args(ChoiceLevel)),
        ("affects", get_args(ChoiceEffect)),
        ("facts", FACTS),
    ):
        assert set(labels[group]) == set(keys)
        assert all(label.strip() for label in labels[group].values())
    assert labels["levels"]["organisation"] == "Organization"
    assert labels["facts"]["observation_times"] == "Observation times"

    for key, entry in ANALYSIS_CHOICES.items():
        expected = {
            "kind": entry.kind,
            "label": entry.label,
            "settable_at": sorted(entry.settable_at),
            "made_before_results": bool(entry.settable_at) and "view" not in entry.settable_at,
            "affects": sorted(entry.affects),
        }
        if entry.rule is not None:
            expected["rule"] = {
                "id": entry.rule.id,
                "version": entry.rule.version,
                "reason": entry.rule.reason,
                "facts": list(entry.rule.facts),
            }
        assert body["choices"][key] == expected


def test_the_register_explains_how_effects_chooses_comparisons(api_client, principal_factory):
    client = api_client(principal=principal_factory(roles=[]))
    response = client.get("/api/analysis-choices")

    assert response.status_code == 200, response.text
    reason = response.json()["choices"]["effects_comparison_family"]["rule"]["reason"]
    assert "Dunnett for comparisons with the control" in reason
    assert "Tukey–Kramer best-against-runner-up" in reason
    assert "primary question" in reason and "comparison leads" in reason
    assert "Without a control or response limits" in reason
    assert "Hsu's comparisons with the best (MCB)" in reason
    assert "Tukey–Kramer for all pairs over every level" in reason
    assert "before limits apply" in reason
    assert "All other cases use Tukey–Kramer for all pairs" in reason
    assert "Block contrasts use pointwise intervals" in reason


def test_the_register_requires_sign_in(api_client, monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "jwt")
    client = api_client(lifespan=False)

    response = client.get("/api/analysis-choices")

    assert response.status_code == 401
