"""Tests for the validators the domain ORM models enforce on assignment."""

from uuid import uuid4

import pytest

from app.models.domain import AssayResult


def _assay_result(**overrides):
    return AssayResult(
        sample_id=uuid4(),
        run_id=uuid4(),
        measurement_type_id=uuid4(),
        value_numeric=1.0,
        **overrides,
    )


class TestAssayResultModel:
    """Tests for offline assay results."""

    def test_assay_result_validates_quality(self):
        result = _assay_result()

        try:
            result.quality = "questionable"
        except ValueError as exc:
            assert "quality must be one of" in str(exc)
        else:
            raise AssertionError("Expected invalid assay quality to raise")

    def test_assay_result_keeps_a_contract_shaped_validation_flag(self):
        flag = {
            "rule": "below_loq",
            "severity": "info",
            "message": "Below limit of quantification",
            "params": {},
        }

        result = _assay_result(quality="good", validation_flags=[flag])

        assert result.quality == "good"
        assert result.validation_flags == [flag]

    @pytest.mark.parametrize(
        ("flag", "reason"),
        [
            pytest.param({"rule": "below_loq", "severity": "info"}, "missing keys", id="missing-keys"),
            pytest.param(
                {
                    "rule": "below_loq",
                    "severity": "info",
                    "message": "Below limit of quantification",
                    "params": {},
                    "source": "hplc",
                },
                "unexpected keys: source",
                id="unexpected-key",
            ),
            pytest.param(
                {"rule": " ", "severity": "info", "message": "m", "params": {}},
                r"validation_flags\[\]\.rule",
                id="blank-rule",
            ),
            pytest.param(
                {"rule": "below_loq", "severity": "fatal", "message": "m", "params": {}},
                r"validation_flags\[\]\.severity",
                id="unknown-severity",
            ),
            pytest.param(
                {"rule": "below_loq", "severity": "info", "message": "", "params": {}},
                r"validation_flags\[\]\.message",
                id="blank-message",
            ),
            pytest.param(
                {"rule": "below_loq", "severity": "info", "message": "m", "params": []},
                r"validation_flags\[\]\.params",
                id="non-object-params",
            ),
        ],
    )
    def test_assay_result_rejects_a_malformed_validation_flag(self, flag, reason):
        with pytest.raises(ValueError, match=reason):
            _assay_result(validation_flags=[flag])

    def test_assay_result_rejects_validation_flags_that_are_not_a_list(self):
        with pytest.raises(ValueError, match="must be a list"):
            _assay_result(validation_flags="below_loq")
