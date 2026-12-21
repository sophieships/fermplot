"""An author can return native requests without installing the web application."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.analysis_plan_fixtures import enable_effects_artifacts as enable_effects_artifacts
from tests.analysis_plan_fixtures import study as study
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("enable_effects_artifacts")]


def test_export_to_example_to_native_previews(study, tmp_path):
    study.refresh(study.run_ids)
    matrix = study.client.get(
        study.root + "/export",
        params={"representation": "matrix", "limit": 200, "condition_kind": "planned"},
    )
    assert matrix.status_code == 200, matrix.text
    source = tmp_path / "matrix.json"
    source.write_bytes(matrix.content)
    draft = tmp_path / "draft.json"
    effects = study.effects()
    subprocess.run(
        [sys.executable, "-m", "fermplot.example", source, effects["response_id"], draft],
        cwd=Path(__file__).parents[1] / "app/portable",
        check=True,
    )
    requests = json.loads(draft.read_bytes())["requests"]
    means, fit = [
        study.client.post("/api/artifacts/preview", json=requests[key])
        for key in ("means", "effects")
    ]
    assert means.status_code == 200, means.text
    assert fit.status_code == 200, fit.text
    assert fit.json()["payload"]["response"] == effects
    assert sum(row["eligible_count"] for row in means.json()["payload"]["treatments"]) == len(
        study.run_ids
    )
