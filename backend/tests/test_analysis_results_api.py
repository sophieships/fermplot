"""Tests for the persisted analysis run reads."""

from datetime import datetime, timezone
from uuid import uuid4

from app.api.endpoints import analysis
from app.models.domain import AnalysisResult, AnalysisRun
from tests.db_doubles import FakeQuery


class FakeAnalysisDB:
    """DB double that answers analysis run queries from memory."""

    def __init__(self, analysis_runs=None, query_sequence=None):
        self.analysis_runs = list(analysis_runs or [])
        self.query_sequence = list(query_sequence or [])

    def query(self, *models):
        if self.query_sequence:
            return self.query_sequence.pop(0)
        if models == (AnalysisRun,):
            return FakeQuery(items=self.analysis_runs)
        return FakeQuery()


def test_get_analysis_run_returns_nested_results(principal_factory, http_request):
    now = datetime.now(timezone.utc)
    analysis_run = AnalysisRun(
        id=uuid4(),
        analysis_type="scientific_scalar",
        method_version="sample_mean:v1",
        status="completed",
        created_at=now,
    )
    result = AnalysisResult(
        id=uuid4(),
        analysis_run_id=analysis_run.id,
        result_type="scientific_scalar",
        scalar_outputs={"value": 0.8},
        warnings=[],
        created_at=now,
    )
    analysis_run.results.append(result)
    db = FakeAnalysisDB(analysis_runs=[analysis_run])

    response = analysis.get_analysis_run(
        request=http_request("GET", f"/api/analysis-runs/{analysis_run.id}"),
        analysis_run_id=analysis_run.id,
        actor=principal_factory("viewer"),
        db=db,
    )

    assert response.id == analysis_run.id
    assert response.results[0].scalar_outputs == {"value": 0.8}


class FilteringQuery(FakeQuery):
    """FakeQuery that applies comparison criteria against its in-memory items."""

    def filter(self, *criteria):
        for criterion in criteria:
            self.items = [
                item
                for item in self.items
                if criterion.operator(getattr(item, criterion.left.key), criterion.right.value)
            ]
        return self


LISTED_WORKSPACE_ID = uuid4()


def _listed_analysis_run(run_id) -> AnalysisRun:
    return AnalysisRun(
        id=uuid4(),
        workspace_id=LISTED_WORKSPACE_ID,
        run_id=run_id,
        analysis_type="scientific_scalar",
        method_version="sample_mean:v1",
        status="completed",
        created_at=datetime(2026, 8, 16, tzinfo=timezone.utc),
        created_by="tester",
    )


def _list_analysis_runs(http_request, principal_factory, items, run_id):
    return analysis.list_analysis_runs(
        request=http_request("GET", "/api/analysis-runs"),
        run_id=run_id,
        limit=50,
        offset=0,
        actor=principal_factory("viewer", workspace_id=LISTED_WORKSPACE_ID),
        db=FakeAnalysisDB(query_sequence=[FilteringQuery(items=items)]),
    )


def test_list_analysis_runs_filters_by_run_id(http_request, principal_factory):
    target_run_id = uuid4()
    target = _listed_analysis_run(target_run_id)
    other = _listed_analysis_run(uuid4())

    response = _list_analysis_runs(http_request, principal_factory, [target, other], target_run_id)

    assert response.total == 1
    assert [item.id for item in response.analysis_runs] == [target.id]
    assert response.has_more is False


def test_list_analysis_runs_returns_empty_list_for_unknown_run_id(http_request, principal_factory):
    existing = _listed_analysis_run(uuid4())

    response = _list_analysis_runs(http_request, principal_factory, [existing], uuid4())

    assert response.total == 0
    assert response.analysis_runs == []
    assert response.has_more is False
