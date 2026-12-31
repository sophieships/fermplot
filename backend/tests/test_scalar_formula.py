import pytest

from app.services.scalar_formula import arithmetic

pytestmark = pytest.mark.reference


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        ("sum:v1", 14),
        ("difference:v1", 6),
        ("ratio:v1", 2.5),
        ("scale:v1", 40),
    ],
)
def test_arithmetic_on_declared_numbers(operation, expected):
    assert arithmetic(operation, 10.0, 4.0) == expected


def test_zero_divisor_has_no_value():
    assert arithmetic("ratio:v1", 10.0, 0.0) == "zero_divisor"
