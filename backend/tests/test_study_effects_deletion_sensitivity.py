"""Level rounding in the refit for the reported outlier."""

import pytest

from app.services.effects.fit import (
    Scale,
    StudyEffects,
    StudyEffectsDesign,
    StudyUnit,
    fit_effects_design,
    fit_payload,
)

pytestmark = pytest.mark.reference


def _outlier(rows, *, scale=Scale.RAW, blocks=None):
    units = [
        StudyUnit(
            f"{i:03d}",
            blocks[i] if blocks else None,
            {"A": str(level)},
            value if isinstance(value, list) else [value],
            True,
        )
        for i, (level, value) in enumerate(rows)
    ]
    design = StudyEffectsDesign(units, ("A",), "main_effects", numeric_factors=("A",))
    result = fit_effects_design(
        design,
        [unit.responses for unit in design.units],
        scale,
        test_level=0.05,
        power=0.8,
        max_cells=None,
        declared_numeric=("A",),
    )
    assert isinstance(result, StudyEffects)
    names = {unit.unit_id: unit.unit_id for unit in units}
    payload = fit_payload(result, {key: [] for key in names}, names, {"A": None}, {})
    return payload.outlier_test.model_dump(mode="json")


def test_a_change_below_one_stored_step_affects_only_the_deleted_fit_check():
    def fit(middle):
        return _outlier([(1, 1), (2, 2), (middle, 3), (4, 4), (5, 5), (1000, 1)])

    test = fit("3")
    assert test["unit_id"] == "005" and test["flagged"]
    assert test["studentized_residual"] == pytest.approx(-1.8068495258895772e14, rel=1e-8)
    assert test["p_value"] == pytest.approx(3.738563724694819e-43, rel=1e-8, abs=0)
    assert test["adjusted_p_value"] == pytest.approx(2.2431382348168913e-42, rel=1e-8, abs=0)
    assert test["level_sensitive"] is True
    assert fit("3.0000000000000005") == test
    assert fit("3.00000000000001") == {**test, "level_sensitive": False}


@pytest.mark.parametrize("scale", list(Scale))
def test_only_the_named_group_is_deleted_after_omitting_missing_units(scale):
    def group(k):
        if scale is Scale.LOG:
            return [2.0 ** (k - 1), 2.0 ** (k + 1)]
        # Only the recorded decimal means lie on the line 20 + k/10.
        return [20 + (k - 1) / 10, 20 + (k + 1) / 10]

    rows = [(7, None), (1, group(1)), (30, group(1)), *((k, group(k)) for k in range(2, 6))]
    test = _outlier(rows, scale=scale)
    assert test["unit_id"] == "002" and test["df"] == 3
    assert test["flagged"] and test["level_sensitive"] is True


@pytest.mark.parametrize("magnitude", [2.0**-400, 1.0, 2.0**400])
@pytest.mark.parametrize("change", [2.0**-30, 2.0**-50])
def test_a_real_small_residual_keeps_the_flag_without_a_level_warning(magnitude, change):
    rows = [(1, 1), (2, 2 + change), (3, 3), (4, 4), (5, 5), (1000, 1)]
    test = _outlier([(k, y * magnitude) for k, y in rows])
    assert test["unit_id"] == "005" and test["flagged"]
    assert test["level_sensitive"] is False


@pytest.mark.parametrize("change, sensitive", [(0, True), (2.0**-50, False)])
def test_a_replicate_difference_across_blocks_survives_the_response_floor(change, sensitive):
    first = [(1, 1 + change), (2, 2), (3, 3), (4, 4), (5, 5), (1000, 1)]
    second = [(k, k - 8) for k in range(1, 6)]
    test = _outlier(first + second, blocks="aaaaaabbbbb")
    assert test["unit_id"] == "005" and test["flagged"]
    assert test["level_sensitive"] is sensitive


def test_a_stored_exact_deletion_still_withholds_the_test():
    test = _outlier([(k, k) for k in range(1, 6)] + [(10, 1)])
    assert test == {"kind": "unavailable", "reason": "exact_fit_without_one_unit"}


def test_the_winner_is_checked_even_when_studentization_needs_no_refit():
    # Unit 006 explains less than half the residual sum of squares.
    rows = [(k, k) for k in range(1, 9)] * 4 + [(1000, None)]
    rows[6] = (7, 7 + 2**-44)
    test = _outlier(rows)
    assert test["unit_id"] == "006" and test["flagged"]
    assert test["adjusted_p_value"] == pytest.approx(0.000437198, rel=1e-5)
    assert test["level_sensitive"] is True


def test_exact_coordinates_rule_out_a_rounding_effect_without_a_deletion_solve():
    test = _outlier([(0, 1), (1, 0), (2, 1), (3, 4), (4, 2)])
    assert test["kind"] == "tested" and test["level_sensitive"] is False


def test_deletion_limits_count_distinct_retained_settings():
    repeated = _outlier([(k, k) for k in range(1, 6)] * 52 + [(30, 1)])
    assert repeated["flagged"] and repeated["level_sensitive"] is True
    for n, sensitive in ((256, False), (257, None)):
        rows = [(k, k + (-1) ** k) for k in range(1, n + 1)] + [(1000, -5000)]
        test = _outlier(rows)
        assert test["flagged"] and test.get("level_sensitive") is sensitive
