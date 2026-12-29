"""Review a whole experiment locally and hand interpretation back to native previews."""

import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.portable.fermplot.cli import main
from app.portable.fermplot.draft import Draft, EffectsCitation, MeanCitation
from app.portable.fermplot.study import Study
from app.schemas.artifacts import ArtifactPreviewRequest, KpiSpec
from app.schemas.experiment_export import ExperimentExportSource, ExperimentMatrixExport
from app.schemas.prepared_study import PreparedSelection
from app.schemas.study_effects import EffectsFit
from app.services.artifact_response_evidence import kpi_treatments
from app.services.effects.retained.prepared_design import ActiveFactor
from app.services.effects.retained.read import study_effects
from app.services.prepared_study import page_matrix, project_matrix
from tests.prepared_study_fixtures import EFFECTS_PLAN
from tests.prepared_study_fixtures import prepared_studies as prepared_studies


@pytest.fixture
def export(prepared_studies):
    response = prepared_studies.response("Reading")
    factor = ActiveFactor(uuid4(), "Condition", 1)
    version = uuid4()

    def make(kind="grouped", stale=False):
        rows = []
        for i, value in enumerate([11.8, 12.2, 3.0, 8.0, 8.2]):
            row = prepared_studies.run(
                {response.id: value},
                {factor.id: "A" if i < 3 else "B"},
                replicate_kind=kind if i < 2 else "independent",
                replicate_group="G" if i < 2 and kind == "grouped" else None,
                freshness="stale" if stale and i == 2 else "current",
            )
            condition = row.unit.conditions[0].model_copy(update={"factor_version_id": version})
            unit = row.unit.model_copy(update={"conditions": [condition], "position": i + 1})
            rows.append(row.model_copy(update={"unit": unit}))
        matrix = prepared_studies.study(
            [response], rows, selection=PreparedSelection(condition_kind="planned")
        )
        return ExperimentMatrixExport(
            source=ExperimentExportSource(
                kind="current",
                experiment_id=matrix.experiment_id,
                record_revision=matrix.record_revision,
                context_revision=matrix.context_revision,
            ),
            matrix=project_matrix(matrix),
        )

    return make, response, factor


@pytest.mark.parametrize(
    "kind, stale, mean, estimate",
    [
        ("grouped", False, 9.0, 7.5),
        ("independent", False, 9.0, 9.0),
        ("unspecified", False, 9.0, "undeclared_replicates"),
        ("grouped", True, 12.0, "responses_not_current"),
    ],
)
def test_run_means_and_effects_answer_different_questions(
    prepared_studies, export, kind, stale, mean, estimate, tmp_path
):
    make, response, factor = export
    snapshot = make(kind, stale)
    study = Study.model_validate_json(snapshot.model_dump_json())
    rows = study.observations(response.id)
    assert [r.exclusion for r in rows if r.value is None] == (["stale"] if stale else [])
    draft = study.compare(
        response.id,
        question="Why did the order change?",
        narrative=[
            "A by independent unit",
            EffectsCitation(request="effects", field="estimate", levels=["A"]),
        ],
    )
    path = tmp_path / "review.json"
    draft.write(path)
    requests = Draft.read(path).requests
    spec = ArtifactPreviewRequest.model_validate(requests["means"]).spec
    assert isinstance(spec, KpiSpec)
    matrix = snapshot.matrix
    treatments = kpi_treatments(matrix, response, spec)
    assert {t.levels[0].level: t.value for t in treatments} == {"A": mean, "B": 8.1}
    read, _, _ = study_effects(matrix, [factor], prepared_studies.raw(matrix), EFFECTS_PLAN)
    (effects,) = read.responses
    if isinstance(effects.fit, EffectsFit):
        cells = {c.levels[0]: c for c in effects.fit.cells}
        assert cells["A"].estimate == pytest.approx(estimate)
        assert cells["B"].estimate == pytest.approx(8.1)
        assert cells["A"].units == (2 if kind == "grouped" else 3)
        assert cells["A"].low is not None and cells["A"].high is not None
        assert cells["A"].low < 8.1 < cells["A"].high
    elif effects.refusal:
        assert effects.refusal.reason == estimate
    else:
        assert effects.withheld == estimate


def test_draft_keeps_planned_factor_version_and_replicate_declarations(export, tmp_path):
    make, response, _ = export
    snapshot = make()
    path = tmp_path / "draft.json"
    study = Study.model_validate_json(snapshot.model_dump_json())
    draft = study.compare(response.id, question="Which runs share a preparation?")
    draft.write(path)
    selection = Draft.read(path).selection
    assert draft.selection == selection
    assert selection.factor_version_ids == [snapshot.matrix.factor_columns[0].factor_version_id]
    positions = {row.id: row.unit.position for row in snapshot.matrix.rows if row.unit}
    assert {
        positions[pin.run_id]: (pin.declaration.kind, pin.declaration.group)
        for pin in selection.runs
        if pin.declaration
    } == {
        1: ("grouped", "G"),
        2: ("grouped", "G"),
        3: ("independent", None),
        4: ("independent", None),
        5: ("independent", None),
    }


def test_citing_a_default_export_explains_how_to_include_planned_columns(export):
    make, response, _ = export
    snapshot = make()
    matrix = project_matrix(snapshot.matrix.model_copy(update={"selection": PreparedSelection()}))
    data = snapshot.model_copy(update={"matrix": matrix}).model_dump_json()
    study = Study.model_validate_json(data)
    draft = study.compare(response.id, question="A or B?", narrative=["Compare both means."])
    assert not draft.selection.factor_version_ids
    citation = MeanCitation(request="means", field="value", levels=["A"])
    with pytest.raises(ValueError, match="condition_kind=planned"):
        study.compare(response.id, question="A or B?", narrative=[citation])


def test_comparison_uses_all_planned_columns_in_export_order(export, tmp_path, monkeypatch, capsys):
    make, response, _ = export
    snapshot = make()
    conditions = snapshot.matrix.rows[-1].unit.conditions
    first = conditions[0]
    other = first.model_copy(update={"factor_id": uuid4(), "factor_version_id": uuid4()})
    conditions.append(other)
    path = tmp_path / "matrix.json"

    def project(versions):
        selection = PreparedSelection(condition_kind="planned", factor_version_ids=versions)
        matrix = project_matrix(snapshot.matrix.model_copy(update={"selection": selection}))
        path.write_text(snapshot.model_copy(update={"matrix": matrix}).model_dump_json())
        return Study.read(path)

    subset = project([first.factor_version_id])
    assert len(subset.observations(response.id)) == 5
    with pytest.raises(ValueError, match="all planned factor columns"):
        subset.compare(response.id, question="A or B?")

    versions = [other.factor_version_id, first.factor_version_id]
    full = project(versions)
    monkeypatch.setattr("sys.argv", ["fp", "inspect", str(path)])
    main()
    columns = json.loads(capsys.readouterr().out)["factor_columns"]
    assert [(column["factor_id"], column["factor_version_id"]) for column in columns] == [
        (str(other.factor_id), str(other.factor_version_id)),
        (str(first.factor_id), str(first.factor_version_id)),
    ]
    citation = MeanCitation(request="means", field="value", levels=["B", "B"])
    draft = full.compare(response.id, question="Which treatment?", narrative=[citation])
    assert draft.selection.factor_version_ids == versions
    full.matrix.selection.factor_version_ids.reverse()
    with pytest.raises(ValueError, match="column order"):
        full.compare(response.id, question="Which treatment?", narrative=[citation])


@pytest.mark.parametrize("design", [[["2"]], [["A", "2"]], [["A"], ["B"]]])
def test_numeric_mixed_or_multiversion_designs_allow_uncited_drafts(
    export, prepared_studies, design
):
    make, response, _ = export
    snapshot = make()
    factors = [uuid4() for _ in design[0]]
    rows = [
        prepared_studies.run({response.id: 1}, dict(zip(factors, levels, strict=True)))
        for levels in design
    ]
    matrix = prepared_studies.study(
        [response], rows, selection=PreparedSelection(condition_kind="planned")
    )
    source = snapshot.source.model_copy(update={"experiment_id": matrix.experiment_id})
    study = Study.model_validate_json(
        ExperimentMatrixExport(source=source, matrix=project_matrix(matrix)).model_dump_json()
    )
    draft = study.compare(response.id, question="Which dose?")
    assert not draft.selection.factor_version_ids
    with pytest.raises(ValidationError, match="pinned categorical factor"):
        study.compare(
            response.id,
            question="Which dose?",
            narrative=[EffectsCitation(request="effects", field="estimate", levels=design[0])],
        )


def test_citations_require_one_level_for_each_distinct_version(export, tmp_path):
    make, response, _ = export
    study = Study.model_validate_json(make().model_dump_json())
    citation = MeanCitation(request="means", field="value", levels=["A"])
    draft = study.compare(response.id, question="A or B?", narrative=[citation])
    raw = draft.model_dump(mode="json")
    version = raw["selection"]["factor_version_ids"][0]
    path = tmp_path / "draft.json"
    for versions, message in (
        ([], "one level"),
        ([version, str(uuid4())], "one level"),
        ([version, version], "Duplicate factor version"),
    ):
        raw["selection"]["factor_version_ids"] = versions
        path.write_text(json.dumps(raw))
        with pytest.raises(ValidationError, match=message):
            Draft.read(path)


def test_planned_intent_needs_an_active_plan(export):
    make, response, _ = export
    study = Study.model_validate_json(make().model_dump_json())
    with pytest.raises(ValidationError, match="active analysis plan"):
        study.compare(response.id, question="A or B?", intent="planned")
    study.matrix.active_plan_id = uuid4()
    study.matrix.active_plan_digest = "a" * 64
    draft = study.compare(response.id, question="A or B?", intent="planned")
    assert draft.selection.active_plan_id == study.matrix.active_plan_id


def test_complete_server_cohort_can_still_be_a_partial_download(export):
    make, _, _ = export
    snapshot = make()
    matrix = snapshot.matrix.model_copy(update={"selection": PreparedSelection(limit=2)})
    partial = snapshot.model_copy(update={"matrix": page_matrix(matrix)})
    with pytest.raises(ValidationError, match="all 5 home runs"):
        Study.model_validate_json(partial.model_dump_json())


def test_modified_draft_cannot_supply_the_answer_or_narrow_effects(export, tmp_path):
    make, response, _ = export
    draft = Study.model_validate_json(make().model_dump_json()).compare(
        response.id, question="A or B?"
    )
    path = tmp_path / "review.json"
    for key, extra in (("means", {"value": 9}), ("effects", {"run_ids": [str(uuid4())]})):
        raw = draft.model_dump(mode="json")
        raw["requests"][key]["spec"].update(extra)
        path.write_text(json.dumps(raw))
        with pytest.raises(ValidationError, match="Rebuild requests"):
            Draft.read(path)


def test_recorded_conditions_remain_inspectable_but_cannot_request_effects(export, tmp_path):
    make, response, _ = export
    document = make().model_dump(mode="json")
    matrix = document["matrix"]
    for row in matrix["rows"]:
        conditions = row["unit"]["conditions"]
        (planned,) = conditions
        recorded = "B" if planned["value_categorical"] == "A" else "A"
        conditions.append({**planned, "kind": "recorded", "value_categorical": recorded})

    path = tmp_path / "matrix.json"
    matrix["selection"]["condition_kind"] = "recorded"
    path.write_text(json.dumps(document))
    study = Study.read(path)
    assert study.matrix.selection.condition_kind == "recorded"
    assert sorted(
        item.value_categorical
        for row in study.observations(response.id)
        if row.unit
        for item in row.unit.conditions
        if item.kind == "recorded" and item.value_categorical is not None
    ) == ["A", "A", "B", "B", "B"]
    with pytest.raises(ValueError, match="planned conditions.*Recorded"):
        study.compare(response.id, question="A or B?", intent="planned")

    matrix["selection"]["condition_kind"] = None
    path.write_text(json.dumps(document))
    draft = Study.read(path).compare(response.id, question="A or B?")
    assert draft.selection.condition_kind == "planned"

    for row in matrix["rows"]:
        row["unit"]["conditions"].pop(0)
    path.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="planned conditions.*Recorded"):
        Study.read(path).compare(response.id, question="A or B?")
