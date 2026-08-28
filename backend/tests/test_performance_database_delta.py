"""Tests for the guarded database workload-delta harness."""

from __future__ import annotations

from scripts.performance.database_delta import DatabaseSnapshot, _report


def test_database_delta_report_omits_targets_commands_and_lsn(monkeypatch):
    before = DatabaseSnapshot(
        wal_lsn="0/PRIVATE1",
        database_bytes=100,
        relations={"public.measurements": 80, "public.runs": 20},
    )
    after = DatabaseSnapshot(
        wal_lsn="0/PRIVATE2",
        database_bytes=175,
        relations={"public.measurements": 140, "public.runs": 20},
    )
    monkeypatch.setattr(
        "scripts.performance.database_delta._wal_delta",
        lambda *_args: 91,
    )

    report = _report("postgresql://secret", before, after, return_code=0)

    assert report["database_target_included"] is False
    assert report["command_included"] is False
    assert report["wal_bytes"] == 91
    assert report["database_growth_bytes"] == 75
    assert report["relation_growth_bytes"] == {"public.measurements": 60}
    assert "PRIVATE" not in str(report)
    assert "secret" not in str(report)
