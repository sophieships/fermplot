from datetime import UTC, datetime

import pytest

from app.core.layout_profile import answer, execute, propose


def test_french_clock_uses_the_date_through_midnight():
    data = b"Date;Heure UTC;pH\n17/03/2025;23:45:00;7,1\n18/03/2025;00:00:00;7,2"
    result = execute(data, answer(propose(data), {}), timezone="America/Vancouver")
    assert [(r["ts_utc"], r["value_numeric"]) for r in result["raw_records"]] == [
        (datetime(2025, 3, 17, 23, 45, tzinfo=UTC), 7.1),
        (datetime(2025, 3, 18, tzinfo=UTC), 7.2),
    ]


def test_ambiguous_calendar_next_to_utc_clock_asks_for_order():
    data = b"Date,Heure UTC,pH\n01/03/2025,08:00:00,7\n02/03/2025,08:00:00,8"
    draft = propose(data)
    (order,) = draft.questions
    for which, day in [
        ("day_first", datetime(2025, 3, 1, 8, tzinfo=UTC)),
        ("month_first", datetime(2025, 1, 3, 8, tzinfo=UTC)),
    ]:
        result = execute(data, answer(draft, {order.id: which}), timezone=None)
        assert result["raw_records"][0]["ts_utc"] == day


@pytest.mark.parametrize("label", ["pH.SP", "pH Setpoint", "pH target"])
def test_set_a_constant_target_aside_directly(label):
    data = f"Time (h),pH,{label}\n0,6,7\n1,8,7".encode()
    draft = propose(data)
    (role,) = draft.questions
    result = execute(data, answer(draft, {role.id: "setpoint"}), timezone=None)
    assert [r["value_numeric"] for r in result["raw_records"]] == [6, 8]
