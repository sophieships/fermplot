"""Environment policy tables exercised through each setting's consumer."""

import math
import os
import re
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core import capabilities, delegated_credentials, demo_access, performance, tokens
from app.mcp.settings import AdapterConfigurationError, AdapterSettings
from app.services import audit_context, command_receipts, retained_storage_operations
from app.workers import __main__ as workers
from app.workers import job_threads
from tests.test_database import load_database_module

INTEGER_INPUTS = (None, "", " \t ", " 2 ", "0", "-1", "nope", "1.5")
FLOAT_INPUTS = (*INTEGER_INPUTS, "nan", "inf", "-inf", "0.25")


def _check(read, expected, name, error=RuntimeError):
    if isinstance(expected, str) and expected != "nan":
        with pytest.raises(error, match=re.escape(f"{name} {expected}")):
            read()
    else:
        actual = read()
        if expected == "nan":
            assert math.isnan(actual)
        else:
            assert actual == expected


@pytest.mark.parametrize(
    "name,read,outcomes",
    [
        (
            "JWT_ACCESS_TTL_SECONDS",
            tokens.access_ttl,
            (
                900,
                900,
                "must be a whole number of seconds",
                2,
                "must be a positive number of seconds",
                "must be a positive number of seconds",
                "must be a whole number of seconds",
                "must be a whole number of seconds",
            ),
        ),
        (
            "JWT_REFRESH_TTL_SECONDS",
            tokens.refresh_ttl,
            (
                1209600,
                1209600,
                "must be a whole number of seconds",
                2,
                "must be a positive number of seconds",
                "must be a positive number of seconds",
                "must be a whole number of seconds",
                "must be a whole number of seconds",
            ),
        ),
        (
            "JWT_SESSION_TTL_SECONDS",
            tokens.session_ttl,
            (
                2592000,
                2592000,
                "must be a whole number of seconds",
                2,
                "must be a positive number of seconds",
                "must be a positive number of seconds",
                "must be a whole number of seconds",
                "must be a whole number of seconds",
            ),
        ),
        (
            "JWT_INVITE_TTL_SECONDS",
            tokens.invite_ttl,
            (
                604800,
                604800,
                "must be a whole number of seconds",
                2,
                "must be a positive number of seconds",
                "must be a positive number of seconds",
                "must be a whole number of seconds",
                "must be a whole number of seconds",
            ),
        ),
        (
            "JWT_PASSWORD_RESET_TTL_SECONDS",
            tokens.password_reset_ttl,
            (
                3600,
                3600,
                "must be a whole number of seconds",
                2,
                "must be a positive number of seconds",
                "must be a positive number of seconds",
                "must be a whole number of seconds",
                "must be a whole number of seconds",
            ),
        ),
        (
            "DEMO_SESSION_HOURS",
            demo_access.demo_session_lifetime,
            (
                14400,
                14400,
                14400,
                7200,
                "must be a positive whole number",
                "must be a positive whole number",
                "must be a positive whole number",
                "must be a positive whole number",
            ),
        ),
        (
            "DELEGATED_LAST_USE_INTERVAL_SECONDS",
            delegated_credentials.last_use_interval,
            (
                3600,
                3600,
                "must be an integer number of seconds",
                2,
                "must be positive",
                "must be positive",
                "must be an integer number of seconds",
                "must be an integer number of seconds",
            ),
        ),
        (
            "COMMAND_LOCK_TIMEOUT_MS",
            command_receipts.command_lock_timeout_ms,
            (
                5000,
                5000,
                "must be an integer number of milliseconds",
                2,
                "must be positive",
                "must be positive",
                "must be an integer number of milliseconds",
                "must be an integer number of milliseconds",
            ),
        ),
        (
            "COMMAND_STATEMENT_TIMEOUT_MS",
            command_receipts.command_statement_timeout_ms,
            (
                15000,
                15000,
                "must be an integer number of milliseconds",
                2,
                "must be positive",
                "must be positive",
                "must be an integer number of milliseconds",
                "must be an integer number of milliseconds",
            ),
        ),
        (
            "RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES",
            retained_storage_operations.default_workspace_allowance_bytes,
            (
                None,
                None,
                "must be a whole number of bytes",
                2,
                "must be a positive number of bytes",
                "must be a positive number of bytes",
                "must be a whole number of bytes",
                "must be a whole number of bytes",
            ),
        ),
    ],
)
@pytest.mark.parametrize("index,raw", enumerate(INTEGER_INPUTS))
def test_integer_setting_policy(monkeypatch, name, read, outcomes, index, raw):
    if raw is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, raw)

    def value():
        result = read()
        return result.total_seconds() if hasattr(result, "total_seconds") else result

    _check(value, outcomes[index], name)


@pytest.mark.parametrize(
    "name,key,default",
    [
        ("POOL_SIZE", "pool_size", 10),
        ("POOL_MAX_OVERFLOW", "max_overflow", 20),
        ("POOL_TIMEOUT", "pool_timeout", 30),
    ],
)
@pytest.mark.parametrize(
    "raw,expected",
    zip(
        INTEGER_INPUTS,
        (
            None,
            "must be an integer",
            "must be an integer",
            2,
            0,
            -1,
            "must be an integer",
            "must be an integer",
        ),
        strict=True,
    ),
)
def test_pool_setting_policy(monkeypatch, name, key, default, raw, expected):
    def read():
        with load_database_module(monkeypatch, **({name: raw} if raw is not None else {})) as (
            _,
            _,
            captured,
        ):
            return captured["kwargs"][key]

    _check(read, default if raw is None else expected, name)


@pytest.mark.parametrize(
    "name,default,integer",
    [
        ("INGESTION_WORKER_POLL_SECONDS", 5.0, False),
        ("INGESTION_WORKER_LEASE_SECONDS", 60, True),
        ("SESSION_PURGE_INTERVAL_SECONDS", 3600.0, False),
    ],
)
@pytest.mark.parametrize("raw", FLOAT_INPUTS)
def test_import_worker_setting_policy(monkeypatch, name, default, integer, raw):
    for variable in (
        "INGESTION_WORKER_POLL_SECONDS",
        "INGESTION_WORKER_LEASE_SECONDS",
        "SESSION_PURGE_INTERVAL_SECONDS",
    ):
        monkeypatch.delenv(variable, raising=False)
    if raw is not None:
        monkeypatch.setenv(name, raw)
    worker = MagicMock()
    threads = MagicMock()
    monkeypatch.setattr(workers.signal, "signal", MagicMock())
    monkeypatch.setattr(workers.threading, "Thread", threads)
    monkeypatch.setattr(workers.threading, "excepthook", workers.threading.excepthook)
    monkeypatch.setattr(workers, "create_worker_engine", MagicMock())
    monkeypatch.setattr(workers, "sessionmaker", MagicMock())
    monkeypatch.setattr(workers, "IngestionWorker", worker)
    monkeypatch.setattr(workers, "start_job_threads", MagicMock(return_value=([], [])))

    def read():
        assert workers.main() == 0
        if name == "INGESTION_WORKER_LEASE_SECONDS":
            return worker.call_args.kwargs["lease_seconds"]
        if name == "SESSION_PURGE_INTERVAL_SECONDS":
            return threads.call_args_list[0].kwargs["kwargs"]["interval_seconds"]
        return worker.return_value.run_until_stopped.call_args.kwargs["poll_seconds"]

    expected = {
        None: default,
        "": "must be an integer" if integer else "must be a number",
        " \t ": "must be an integer" if integer else "must be a number",
        " 2 ": 2,
        "0": "must be greater than zero",
        "-1": "must be greater than zero",
        "nope": "must be an integer" if integer else "must be a number",
        "1.5": "must be an integer" if integer else 1.5,
        "nan": "must be an integer" if integer else "nan",
        "inf": "must be an integer" if integer else math.inf,
        "-inf": "must be an integer" if integer else "must be greater than zero",
        "0.25": "must be an integer" if integer else 0.25,
    }[raw]
    _check(read, expected, name)


_LEASE_BOUND_REFUSALS = {
    ("RESPONSE_JOB_LEASE_SECONDS", " 2 "): "2 must be longer than",
    ("RESPONSE_HEARTBEAT_SECONDS", "nan"): "120 must be longer than",
    ("RESPONSE_HEARTBEAT_SECONDS", "inf"): "120 must be longer than",
}


@pytest.mark.parametrize(
    "name,family,key,default,integer",
    [
        ("RESPONSE_MAX_RETAINED_BYTES", "response-jobs", "max_retained_bytes", 2147483648, True),
        ("RESPONSE_JOB_LEASE_SECONDS", "response-jobs", "lease_seconds", 120, True),
        ("RESPONSE_HEARTBEAT_SECONDS", "response-jobs", "heartbeat_seconds", 20, False),
        ("RESPONSE_SQL_DEADLINE_SECONDS", "response-jobs", "sql_deadline_seconds", 300, True),
        ("RESPONSE_WALL_DEADLINE_SECONDS", "response-jobs", "wall_deadline_seconds", 600, True),
        ("RESPONSE_JOB_POLL_SECONDS", "response-jobs", "poll_seconds", 5.0, False),
        ("PREVIEW_JOB_POLL_SECONDS", "preview-jobs", "poll_seconds", 0.2, False),
        ("ARTIFACT_JOB_POLL_SECONDS", "artifact-materialization-jobs", "poll_seconds", 2.0, False),
        ("JOB_REAPER_INTERVAL_SECONDS", "job-reaper", "interval", 5.0, False),
    ],
)
@pytest.mark.parametrize("raw", FLOAT_INPUTS)
def test_worker_job_setting_policy(monkeypatch, tmp_path, name, family, key, default, integer, raw):
    for variable in tuple(os.environ):
        if variable.startswith(("RESPONSE_", "ARTIFACT_")):
            monkeypatch.delenv(variable)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    if raw is not None:
        monkeypatch.setenv(name, raw)
    monkeypatch.setattr(job_threads, "control_engine", MagicMock())
    monkeypatch.setattr(job_threads, "JobReaper", MagicMock())
    kind_loop = MagicMock()
    monkeypatch.setattr(job_threads, "KindLoop", kind_loop)
    monkeypatch.setattr(
        job_threads,
        "threading",
        SimpleNamespace(Thread=lambda **kwargs: SimpleNamespace(**kwargs, start=lambda: None)),
    )

    def read():
        threads, _ = job_threads.start_job_threads(MagicMock())
        thread = next(thread for thread in threads if thread.name == family)
        if key == "poll_seconds":
            return thread.kwargs["poll_seconds"]
        if key == "interval":
            return thread.args[1]
        kinds = {call.args[1].name: call.args[1] for call in kind_loop.call_args_list}
        response = kinds["response"]
        if key == "max_retained_bytes":
            return response.body.keywords[key]
        return getattr(response.policy, key)

    refusal = _LEASE_BOUND_REFUSALS.get((name, raw))
    if refusal is not None:
        _check(read, refusal, "RESPONSE_JOB_LEASE_SECONDS")
        return
    invalid = "must be an integer" if integer else "must be a number"
    expected = {
        None: default,
        "": default,
        " \t ": invalid,
        " 2 ": 2,
        "0": "must be greater than zero",
        "-1": "must be greater than zero",
        "nope": invalid,
        "1.5": invalid if integer else 1.5,
        "nan": invalid if integer else "nan",
        "inf": invalid if integer else math.inf,
        "-inf": invalid if integer else "must be greater than zero",
        "0.25": invalid if integer else 0.25,
    }[raw]
    _check(read, expected, name)


@pytest.mark.parametrize(
    "raw,expected",
    zip(
        FLOAT_INPUTS,
        (
            60.0,
            60.0,
            "must be a number",
            2.0,
            "must be positive",
            "must be positive",
            "must be a number",
            1.5,
            "nan",
            math.inf,
            "must be positive",
            0.25,
        ),
        strict=True,
    ),
)
def test_adapter_timeout_policy(monkeypatch, raw, expected):
    environment = {
        "FERMPLOT_API_ORIGIN": "https://api.example.test",
        "FERMPLOT_WORKSPACE_ID": "00000000-0000-0000-0000-000000000001",
    }
    if raw is not None:
        environment["FERMPLOT_API_TIMEOUT_SECONDS"] = raw
    monkeypatch.setenv("FERMPLOT_API_TIMEOUT_SECONDS", "-99")
    _check(
        lambda: AdapterSettings.from_environment(environment).timeout_seconds,
        expected,
        "FERMPLOT_API_TIMEOUT_SECONDS",
        AdapterConfigurationError,
    )


@pytest.mark.parametrize("name", ["planning", "responses", "artifacts", "agent_access", "reports"])
@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, False),
        ("", "must be true or false"),
        (" \t ", "must be true or false"),
        ("true", True),
        ("TRUE", True),
        ("True", True),
        ("false", False),
        ("FALSE", False),
        ("1", "must be true or false"),
        ("0", "must be true or false"),
        ("-1", "must be true or false"),
        ("yes", "must be true or false"),
        ("on", "must be true or false"),
        ("no", "must be true or false"),
        ("off", "must be true or false"),
        ("nope", "must be true or false"),
        (" true ", "must be true or false"),
    ],
)
def test_feature_flag_policy(monkeypatch, name, raw, expected):
    variable = f"FEATURE_{name.upper()}_ENABLED"
    for feature in ("planning", "responses", "artifacts", "agent_access", "reports"):
        monkeypatch.delenv(f"FEATURE_{feature.upper()}_ENABLED", raising=False)
    if raw is not None:
        monkeypatch.setenv(variable, raw)
    _check(lambda: capabilities.configured_capabilities()[name], expected, variable)


@pytest.mark.parametrize(
    "raw,audit,timing",
    [
        (None, True, False),
        ("", False, False),
        (" \t ", False, False),
        ("true", True, True),
        ("TRUE", True, True),
        ("True", True, True),
        ("1", True, True),
        ("yes", True, True),
        ("YES", True, True),
        ("on", False, True),
        ("ON", False, True),
        ("false", False, False),
        ("FALSE", False, False),
        ("0", False, False),
        ("-1", False, False),
        ("no", False, False),
        ("off", False, False),
        ("nope", False, False),
        (" true ", False, True),
    ],
)
def test_audit_and_timing_flag_policy(monkeypatch, raw, audit, timing):
    for variable in ("AUDIT_STRICT", "PERFORMANCE_TIMING_ENABLED"):
        if raw is None:
            monkeypatch.delenv(variable, raising=False)
        else:
            monkeypatch.setenv(variable, raw)
    assert audit_context.is_audit_strict() is audit
    assert performance.performance_timing_enabled() is timing
