"""Revision unit_ratios_20260903_01: legacy decimals become exact ratios, nothing reinterpreted."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.db.test_database import reset_test_database

BACKEND_ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_REVISION = "source_interp_20260830_01"
RATIO_REVISION = "unit_ratios_20260903_01"


def _alembic(target, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=target.child_environment(),
        capture_output=True,
        text=True,
        check=False,
    )


def _ratios(connection) -> dict[str, tuple]:
    rows = connection.execute(
        text(
            """
            SELECT symbol,
                   conversion_factor_numerator, conversion_factor_denominator,
                   conversion_offset_numerator, conversion_offset_denominator
            FROM units
            WHERE symbol LIKE 'ratio-test-%'
            """
        )
    )
    return {row[0]: tuple(row[1:]) for row in rows}


@pytest.mark.integration
def test_legacy_decimals_become_exact_ratios_and_round_trip_on_downgrade(guarded_database):
    target = guarded_database.for_sibling_database(f"{guarded_database.target.database}_ratios")
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    try:
        previous = _alembic(target, "upgrade", PREVIOUS_REVISION)
        assert previous.returncode == 0, previous.stderr
        with engine.begin() as connection:
            celsius_id = connection.execute(
                text("SELECT id FROM units WHERE symbol = 'C'")
            ).scalar_one()
            connection.execute(
                text(
                    """
                    INSERT INTO units
                        (symbol, name, unit_type,
                         conversion_factor, conversion_offset, base_unit_id)
                    VALUES
                        ('ratio-test-F', 'quantized Fahrenheit', 'temperature',
                         0.555556, -17.777778, :celsius),
                        ('ratio-test-milli', 'milli', 'temperature', 0.001, NULL, :celsius),
                        ('ratio-test-zero', 'zero factor', 'temperature', 0, 0, :celsius),
                        ('ratio-test-root', 'root', 'temperature', NULL, NULL, NULL)
                    """
                ),
                {"celsius": celsius_id},
            )

        head = _alembic(target, "upgrade", RATIO_REVISION)
        assert head.returncode == 0, head.stderr
        with engine.connect() as connection:
            assert _ratios(connection) == {
                # 0.555556 stays 0.555556 (138889/250000); the migration never guesses 5/9.
                "ratio-test-F": (138889, 250000, -8888889, 500000),
                "ratio-test-milli": (1, 1000, None, None),
                # A zero factor was unusable before and is no ratio now; offset 0 is 0/1.
                "ratio-test-zero": (None, None, 0, 1),
                "ratio-test-root": (None, None, None, None),
            }
            columns = set(
                connection.execute(
                    text(
                        """
                        SELECT column_name FROM information_schema.columns
                        WHERE table_schema = 'public' AND table_name = 'units'
                        """
                    )
                ).scalars()
            )
            assert {"conversion_factor", "conversion_offset"}.isdisjoint(columns)

        with engine.connect() as connection:
            for numerator, denominator in ((10, 20), (1, -9), (0, 1), (5, None)):
                with pytest.raises(IntegrityError, match="chk_units_factor_ratio"):
                    with connection.begin():
                        connection.execute(
                            text(
                                """
                                UPDATE units
                                SET conversion_factor_numerator = :numerator,
                                    conversion_factor_denominator = :denominator
                                WHERE symbol = 'ratio-test-milli'
                                """
                            ),
                            {"numerator": numerator, "denominator": denominator},
                        )

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        with engine.connect() as connection:
            decimals = connection.execute(
                text(
                    """
                    SELECT symbol, conversion_factor, conversion_offset
                    FROM units WHERE symbol LIKE 'ratio-test-%' ORDER BY symbol
                    """
                )
            ).all()
            assert [(row[0], str(row[1]), str(row[2])) for row in decimals] == [
                ("ratio-test-F", "0.555556", "-17.777778"),
                ("ratio-test-milli", "0.001000", "None"),
                ("ratio-test-root", "None", "None"),
                ("ratio-test-zero", "None", "0.000000"),
            ]
    finally:
        engine.dispose()
