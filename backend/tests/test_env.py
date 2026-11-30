"""Declared environment policies and caller-supplied diagnostics."""

import pytest

from app.core.env import env_bool, env_float, env_int


@pytest.mark.parametrize(
    "read,default,extra",
    [
        (env_int, 7, {}),
        (env_float, 2.5, {}),
        (env_bool, True, {"true_values": {"yes"}}),
    ],
)
@pytest.mark.parametrize(
    "blank,environment",
    [
        ("parse", {}),
        ("default", {"SETTING": ""}),
        ("strip", {"SETTING": " \t "}),
    ],
)
def test_declared_defaults_override_the_process_environment(
    monkeypatch, read, default, extra, blank, environment
):
    monkeypatch.setenv("SETTING", "invalid")
    assert (
        read("SETTING", default=default, minimum=None, blank=blank, environ=environment, **extra)
        == default
    )


@pytest.mark.parametrize(
    "read,raw,minimum,extra,reason",
    [
        (env_int, "wrong", None, {}, "whole seconds required"),
        (env_int, "0", 0, {}, "positive seconds required"),
        (env_float, "wrong", None, {}, "whole seconds required"),
        (env_float, "-0.5", 0, {}, "positive seconds required"),
        (
            env_bool,
            "yes",
            None,
            {"true_values": {"true"}, "false_values": {"false"}},
            "whole seconds required",
        ),
        (env_bool, "false", False, {"true_values": {"true"}}, "whole seconds required"),
    ],
)
def test_rejections_name_the_input_in_the_callers_error_type(read, raw, minimum, extra, reason):
    options = {"invalid": "whole seconds required"}
    if read is not env_bool:
        options["below_minimum"] = "positive seconds required"
    with pytest.raises(LookupError) as rejected:
        read(
            "SETTING",
            default=1,
            minimum=minimum,
            blank="parse",
            environ={"SETTING": raw},
            error=LookupError,
            **options,
            **extra,
        )
    assert str(rejected.value) == f"SETTING {reason}, not {raw!r}"


@pytest.mark.parametrize("raw,expected", [("TRUE", True), (" false ", False), ("unknown", False)])
def test_process_flags_are_read_on_each_call(monkeypatch, raw, expected):
    monkeypatch.setenv("SETTING", raw)
    assert (
        env_bool("SETTING", default=False, minimum=None, blank="parse", true_values={"true"})
        is expected
    )
