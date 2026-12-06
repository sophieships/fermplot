"""Guard the analysis choice register against unsupported rules and unclassified inputs."""

import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal, get_args, get_origin

import pytest
from pydantic import BaseModel, Field
from pydantic.fields import FieldInfo

from app.core.analysis_choice_types import ChoiceEffect, ChoiceKind, ChoiceLevel
from app.core.analysis_choices import ANALYSIS_CHOICES, FACTS
from app.schemas.analysis_conventions import AnalysisConventionsV1
from app.schemas.analysis_plans import AnalysisPlanRead, AnalysisPlanV1
from app.schemas.artifacts import KpiSpec
from app.schemas.experiment_responses import ResponseBatch
from app.schemas.run_facts import RunEventUpdate, RunOperationModeUpdate
from app.schemas.run_summaries import RunSummaryColumnSelection
from app.schemas.runs import RunComparisonRequest, RunEventCreate
from app.schemas.scientific_queries import SeriesQuery
from app.schemas.scientific_specs import ScientificSpecV1
from app.schemas.study_effects import EffectsFit

NOT_CHOICES = {
    "AnalysisConventionsV1.schema_version": "Identifies the format of the conventions.",
    "AnalysisPlanV1.schema_version": "Identifies the format of the analysis plan.",
    "AnalysisPlanV1.primary_question": "Records the primary question before comparisons use it.",
    "EffectsFit.model_version": "Identifies the version of the fitted model.",
    "EffectsFit.scale": "Echoes the scale declared on the response.",
    "EffectsFit.factors": "Names the fitted factors in order.",
    "EffectsFit.cells.run": "Reports whether the cell has a fitted unit.",
    "EffectsFit.effects.resolved": "Reports the significance decision for this contrast.",
    "EffectsFit.outlier_test[tested].significance_level": "Echoes the fit's test level.",
    **{
        f"EffectsFit.{field}": "Reports a value or identifier from the fitted model."
        for field in (
            "residual_sd",
            "residual_df",
            "residual_sum_of_squares",
            "terms.factors",
            "terms.sum_of_squares",
            "terms.numerator_df",
            "terms.denominator_df",
            "terms.f_statistic",
            "terms.p_value",
            "terms.resolved",
            "omitted_interactions.factors",
            "omitted_interactions.aliases.levels",
            "omitted_interactions.aliases.with_factors",
            "omitted_interactions.aliases.with_levels",
            "omitted_interactions.aliases.correlation",
            "omitted_interactions.aliases.kind",
            "cells.levels",
            "cells.units",
            "cells.estimate",
            "cells.low",
            "cells.high",
            "margins.factor",
            "margins.level",
            "margins.estimate",
            "margins.low",
            "margins.high",
            "effects.factor",
            "effects.level",
            "effects.reference",
            "effects.estimate",
            "effects.low",
            "effects.high",
            "units.unit_id",
            "units.unit_name",
            "units.run_ids",
            "units.response",
            "units.value_count",
            "units.standardised_residual",
            "left_out.unit_id",
            "left_out.unit_name",
            "left_out.run_ids",
            "left_out.reason",
            "outlier_test[tested].kind",
            "outlier_test[tested].unit_id",
            "outlier_test[tested].unit_name",
            "outlier_test[tested].studentized_residual",
            "outlier_test[tested].df",
            "outlier_test[tested].p_value",
            "outlier_test[tested].adjusted_p_value",
            "outlier_test[tested].flagged",
            "outlier_test[unavailable].kind",
            "outlier_test[unavailable].reason",
        )
    },
    "RunEventCreate.event_ts_utc": "Records the event timestamp.",
    "RunEventCreate.event_ts_raw": "Preserves the source timestamp.",
    "RunEventCreate.time_source": "Identifies the source of the timestamp.",
    "RunEventCreate.timezone": "Records the time zone of the source timestamp.",
    "RunEventCreate.description": "Describes the event.",
    "RunEventCreate.metadata": "Preserves supplemental event metadata.",
    "ResponseBatch.responses[ResponseUpsert].id": "Identifies the response to edit.",
    "ResponseBatch.responses[ResponseUpsert].label": "Names the response.",
    "ResponseBatch.responses[ResponseUpsert].position": "Orders the response for display.",
    "ResponseBatch.responses[RetireDesignItem].id": "Identifies the response to retire.",
    "ResponseBatch.responses[RetireDesignItem].retire": "Requests a lifecycle action.",
    "ScientificSpecV1.schema_version": "Identifies the format of the specification.",
    "ScientificSpecV1.input.acquisition_selection[explicit_per_run:v1].bindings.run_id": (
        "Identifies the run for the acquisition binding."
    ),
    "ScientificSpecV1.selection.window[event].event[explicit_per_run:v1].bindings.run_id": (
        "Identifies the run for the event binding."
    ),
    "ScientificSpecV1.selection.window[phase].phase[explicit_per_run:v1].bindings.run_id": (
        "Identifies the run for the phase binding."
    ),
    "RunComparisonRequest.series_representation": "Identifies the series wire format.",
    "RunComparisonRequest.expected_revisions.run_id": "Identifies the run for the revision check.",
    "RunComparisonRequest.expected_revisions.expected_data_revision": "Checks run freshness.",
    "RunComparisonRequest.expected_catalog_fingerprint": "Checks catalog freshness.",
    "SeriesQuery.kind": "Selects the series read operation.",
    "SeriesQuery.series_representation": "Identifies the series wire format.",
    "KpiSpec.kind": "Identifies the artifact format.",
    "KpiSpec.schema_version": "Identifies the schema version.",
    "KpiSpec.title": "Names the artifact.",
    "KpiSpec.query.kind": "Identifies the input query format.",
    "KpiSpec.query.limit": "Sets the page size. A KPI requires the full selected cohort.",
    "KpiSpec.query.offset": "Pages the input. A KPI requires the full selected cohort.",
    "KpiSpec.query.sort_response_id": "Orders input rows without changing the KPI cohort.",
    "KpiSpec.query.direction": "Orders input rows without changing the KPI cohort.",
    **{
        f"KpiSpec.query.{field}": "KPI requests refuse matrix controls."
        for field in (
            "condition_kind",
            "factor_version_ids",
            "group_by",
            "sort[block].kind",
            "sort[block].direction",
            "sort[factor].kind",
            "sort[factor].direction",
            "sort[factor].factor_version_id",
            "sort[response].kind",
            "sort[response].direction",
            "sort[response].response_id",
            "sort[run_name].kind",
            "sort[run_name].direction",
            "sort[sample_role].kind",
            "sort[sample_role].direction",
            "value_filter[factor].kind",
            "value_filter[factor].factor_version_id",
            "value_filter[factor].operator",
            "value_filter[factor].value",
            "value_filter[response].kind",
            "value_filter[response].response_id",
            "value_filter[response].operator",
            "value_filter[response].value",
        )
    },
}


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


def _leaf_paths(model, prefix):
    if model is ScientificSpecV1:
        prefix = model.__name__
    for name, field in model.model_fields.items():
        path = f"{prefix}.{name}"
        branches = list(_model_branches(field.annotation, field.discriminator))
        if not branches:
            yield path
        for nested, tag in branches:
            if tag is not None or len(branches) > 1:
                yield from _leaf_paths(
                    nested, f"{path}[{tag if tag is not None else nested.__name__}]"
                )
            else:
                yield from _leaf_paths(nested, path)


@pytest.mark.core
def test_each_choice_bearing_leaf_has_one_classification():
    leaves = {
        leaf
        for model in (
            ScientificSpecV1,
            ResponseBatch,
            RunComparisonRequest,
            SeriesQuery,
            KpiSpec,
            AnalysisConventionsV1,
            AnalysisPlanV1,
            EffectsFit,
            RunEventCreate,
            RunEventUpdate,
            RunOperationModeUpdate,
        )
        for leaf in _leaf_paths(model, model.__name__)
    }
    leaves.update(
        path
        for path in _leaf_paths(AnalysisPlanRead, "AnalysisPlanRead")
        if path.startswith("AnalysisPlanRead.effects_model_suggestion.")
    )
    leaves.update(
        f"RunSummaryColumnSelection.{field}" for field in RunSummaryColumnSelection._fields
    )
    claims = Counter(path for entry in ANALYSIS_CHOICES.values() for path in entry.schema_paths)
    claims.update(NOT_CHOICES.keys())
    assert not (unclassified := leaves - claims.keys()), sorted(unclassified)
    assert not (unknown := claims.keys() - leaves), sorted(unknown)
    assert not (duplicates := [path for path, count in claims.items() if count != 1]), duplicates
    assert all(reason.strip() for reason in NOT_CHOICES.values())


def test_a_new_discriminator_only_variant_has_its_own_path():
    class Existing(BaseModel):
        method: Literal["existing"]

    class New(BaseModel):
        method: Literal["new"]

    class Spec(BaseModel):
        calculation: Annotated[Existing | New, Field(discriminator="method")]

    assert set(_leaf_paths(Spec, "Spec")) - {"Spec.calculation[existing].method"} == {
        "Spec.calculation[new].method"
    }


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


def test_the_register_requires_sign_in(api_client, monkeypatch):
    monkeypatch.setenv("AUTH_MODE", "api_key")
    client = api_client(lifespan=False)

    response = client.get("/api/analysis-choices")

    assert response.status_code == 401
