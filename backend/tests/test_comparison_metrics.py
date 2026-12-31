"""Eligibility at the Compare picker boundary."""

import pytest

from app.services.comparison_metrics import comparison_metrics
from tests.run_export_fixtures import export_run as export_run


@pytest.mark.integration
def test_picker_includes_unplaced_assays_but_omits_unusable_channels(export_run):
    export_run.channel([0, 1], code="absorbance", quality="suspect")
    export_run.channel([0, 1], code="rejected", quality="bad")
    export_run.channel([0, 1], code="unresolved", reason="reported_unit_missing")
    export_run.assay(export_run.sample(), value_numeric=2.0)

    result = comparison_metrics(export_run.db, export_run.actor, [str(export_run.run.id)])

    assert [(metric.variable_name, metric.units) for metric in result.metrics] == [
        ("absorbance", ["AU"]),
        ("glucose", ["g/L"]),
    ]
