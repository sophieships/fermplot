"""Environment readers with caller-declared defaults, bounds and vocabularies."""

import os
from collections.abc import Callable, Collection, Mapping
from typing import Literal

type Blank = Literal["parse", "default", "strip"]


def _raw(name: str, blank: Blank, environ: Mapping[str, str] | None) -> str | None:
    value = (os.environ if environ is None else environ).get(name)
    if value is not None and blank == "strip":
        value = value.strip()
    return None if value == "" and blank != "parse" else value


def _number[N: (int, float), D](
    name: str,
    parse: Callable[[str], N],
    *,
    default: D,
    minimum: N | None,
    blank: Blank,
    environ: Mapping[str, str] | None,
    error: type[Exception],
    invalid: str,
    below_minimum: str,
) -> N | D:
    raw = _raw(name, blank, environ)
    if raw is None:
        return default
    try:
        value = parse(raw)
    except ValueError as exc:
        raise error(f"{name} {invalid}, not {raw!r}") from exc
    if minimum is not None and value <= minimum:
        raise error(f"{name} {below_minimum}, not {raw!r}")
    return value


def env_int[D: (int, None)](
    name: str,
    *,
    default: D,
    minimum: int | None,
    blank: Blank,
    environ: Mapping[str, str] | None = None,
    error: type[Exception] = RuntimeError,
    invalid: str = "must be an integer",
    below_minimum: str = "must be greater than zero",
) -> int | D:
    """Read an integer above an exclusive minimum, or use the declared default.

    ``blank`` parses empty text, defaults only empty text, or strips text and defaults
    whitespace too. Rejections keep the caller's diagnostic and include the input.
    """
    return _number(
        name,
        int,
        default=default,
        minimum=minimum,
        blank=blank,
        environ=environ,
        error=error,
        invalid=invalid,
        below_minimum=below_minimum,
    )


def env_float(
    name: str,
    *,
    default: float,
    minimum: float | None,
    blank: Blank,
    environ: Mapping[str, str] | None = None,
    error: type[Exception] = RuntimeError,
    invalid: str = "must be a number",
    below_minimum: str = "must be greater than zero",
) -> float:
    """Read a float above an exclusive minimum, retaining Python's nonfinite parsing.

    ``blank`` has the same policies as ``env_int``. A minimum rejects values at or
    below it; NaN remains unordered and therefore passes that comparison.
    """
    return _number(
        name,
        float,
        default=default,
        minimum=minimum,
        blank=blank,
        environ=environ,
        error=error,
        invalid=invalid,
        below_minimum=below_minimum,
    )


def env_bool(
    name: str,
    *,
    default: bool,
    minimum: bool | None,
    blank: Blank,
    true_values: Collection[str],
    false_values: Collection[str] | None = None,
    environ: Mapping[str, str] | None = None,
    error: type[Exception] = RuntimeError,
    invalid: str = "must be true or false",
) -> bool:
    """Read a case-insensitive flag with the declared blank policy and vocabulary.

    Without ``false_values``, every other spelling is false. ``minimum`` is exclusive.
    """
    raw = _raw(name, blank, environ)
    if raw is None:
        return default
    normalized = raw.lower()
    value = normalized in true_values
    if (not value and false_values is not None and normalized not in false_values) or (
        minimum is not None and value <= minimum
    ):
        raise error(f"{name} {invalid}, not {raw!r}")
    return value
