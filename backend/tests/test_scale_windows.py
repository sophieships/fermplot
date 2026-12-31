"""Missing readings on the native clock of a saved equipment window."""

import pytest

from app.models.domain import Vessel
from app.services.scale_windows import read_scale_window
from tests.run_export_fixtures import export_run as export_run

pytestmark = pytest.mark.integration


@pytest.fixture
def equipment(export_run):
    vessel = Vessel(
        workspace_id=export_run.run.workspace_id,
        name="Bench vessel",
        total_volume_l=3,
        tank_diameter_m=0.13,
        impeller_type="rushton_turbine",
        impeller_count=1,
        impeller_diameter_m=0.06,
        power_number=5,
        power_number_origin="vendor_sheet",
        power_number_reference="Vendor sheet, p. 2",
        baffle_count=4,
        sparger_type="ring",
    )
    export_run.add(vessel)
    export_run.run.vessel_id = vessel.id
    export_run.run.scale_window = {"start_hours": 0, "end_hours": 6, "volume_l": 2}
    return export_run


def _read(fixture):
    scale = read_scale_window(fixture.db, fixture.actor, fixture.run)
    return {m.metric: m for m in scale.means}


@pytest.mark.reference
def test_interpolate_measured_viscosity_and_skip_an_isolated_bad_speed(equipment):
    speed = equipment.channel(
        [0, 1, 3, 4, 5, 6], [400, 400, 800, 800, 800, 800], code="agitation", unit="RPM"
    )
    equipment.channel([2], [0], code="agitation", unit="RPM", quality="bad", joins=speed)
    viscosity = equipment.channel([0, 2, 4, 6], [3, 3, 3, 3], code="broth_viscosity", unit="cP")
    equipment.channel([3], [0], code="broth_viscosity", unit="cP", quality="bad", joins=viscosity)
    rows = _read(equipment)
    power = rows["power_per_volume"]
    assert (power.readings, power.skipped) == (6, 1)
    assert power.value == pytest.approx(3264)
    assert rows["reynolds_number"].value == pytest.approx(13333.3333)
    equipment.run.scale_window = {"start_hours": 0, "end_hours": 2}
    assert "edges" in _read(equipment)["tip_speed"].reason


def test_refuse_long_gap_and_negative_speed(equipment):
    speed = equipment.channel([0, 5, 6], [400, 800, -1], code="agitation", unit="RPM")
    equipment.channel(
        [1, 2, 3, 4], [0] * 4, code="agitation", unit="RPM", quality="bad", joins=speed
    )
    assert "Negative" in _read(equipment)["tip_speed"].reason
    equipment.run.scale_window = {"start_hours": 0, "end_hours": 5}
    row = _read(equipment)["tip_speed"]
    assert row.value is None and row.skipped == 4
    assert "Gap" in row.reason


@pytest.mark.parametrize("times", [[0, 0, 6], [0, 6, 6]])
def test_refuse_tied_window_edges(equipment, times):
    equipment.channel(times, [400, 800, 400], code="agitation", unit="RPM", quality="suspect")
    row = _read(equipment)["tip_speed"]
    assert row.value is None and "duplicate" in row.reason


@pytest.mark.reference
def test_separate_elapsed_sources_need_alignment_for_supporting_readings(equipment):
    equipment.channel(
        [0, 6], [400, 800], code="agitation", unit="RPM", coordinate_frame="source_relative"
    )
    equipment.channel(
        [0, 6], [3, 3], code="broth_viscosity", unit="cP", coordinate_frame="source_relative"
    )
    rows = _read(equipment)
    assert rows["reynolds_number"].value is None
    assert "align" in rows["reynolds_number"].reason
    assert rows["tip_speed"].value == pytest.approx(1.88495559)
