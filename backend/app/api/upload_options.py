"""The upload route's option form fields, parsed and refused before a file is stored."""

from pathlib import Path

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, ValidationError

from app.core.ambr.options import plan_interpretation
from app.core.ambr.refusal import AmbrRefusal
from app.core.layout_profile.grammar import LayoutProfile, parse_profile
from app.core.layout_profile.refusal import LAYOUT_PROFILE_INVALID, LayoutRefusal
from app.core.source_interpretation import SourceInterpretation
from app.kernel.refusals import CodedError

AMBR_OPTIONS_MAX_BYTES = 64 * 1024
LAYOUT_PROFILE_MAX_BYTES = 512 * 1024


class AmbrInterval(BaseModel):
    """A half-open ``[start, end)`` window of naive times in the declared clock."""

    model_config = ConfigDict(extra="forbid")

    start: str
    end: str


class AmbrUploadOptions(BaseModel):
    """The ``ambr_options`` form field of an ambr250 station upload."""

    model_config = ConfigDict(extra="forbid")

    channels: list[str] | None = None
    interval: AmbrInterval | None = None


def coded_refusal(exc: CodedError) -> HTTPException:
    """Return the 422 that carries a coded refusal's code, message and context."""
    return HTTPException(
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={**exc.context, "code": exc.code, "message": str(exc)},
    )


def parse_ambr_options(raw: str | None) -> AmbrUploadOptions:
    """Return the ``ambr_options`` field, or the defaults when it is absent.

    Raises:
        HTTPException: ``422 ambr_options_invalid`` when it is too long or does not validate.
    """
    if raw is None:
        return AmbrUploadOptions()
    if len(raw.encode("utf-8")) > AMBR_OPTIONS_MAX_BYTES:
        raise coded_refusal(
            AmbrRefusal(
                "ambr_options_invalid",
                f"ambr_options is longer than {AMBR_OPTIONS_MAX_BYTES} bytes",
            )
        )
    try:
        return AmbrUploadOptions.model_validate_json(raw)
    except ValidationError as exc:
        raise coded_refusal(
            AmbrRefusal(
                "ambr_options_invalid",
                "ambr_options must be a JSON object with optional channels (a list of "
                "VariableKeys) and interval ({start, end})",
                {"errors": [error["msg"] for error in exc.errors()]},
            )
        ) from exc


def parse_layout_profile(raw: str) -> LayoutProfile:
    """Return the profile the ``layout_profile`` field declares.

    Raises:
        HTTPException: ``422 layout_profile_invalid`` when it is too long or not grammar 1.
    """
    if len(raw.encode("utf-8")) > LAYOUT_PROFILE_MAX_BYTES:
        raise coded_refusal(
            LayoutRefusal(
                LAYOUT_PROFILE_INVALID,
                f"layout_profile is longer than {LAYOUT_PROFILE_MAX_BYTES} bytes",
                {"limit": LAYOUT_PROFILE_MAX_BYTES},
            )
        )
    try:
        return parse_profile(raw)
    except LayoutRefusal as exc:
        raise coded_refusal(exc) from exc


def ambr_interpretation(
    path: Path, timezone: str | None, options: AmbrUploadOptions
) -> SourceInterpretation:
    """Return the interpretation of a station ZIP under the requested channels and interval.

    Raises:
        HTTPException: ``422`` with the ``ambr_*`` code of a refused package or option.
    """
    try:
        return plan_interpretation(
            path,
            timezone,
            options.channels,
            None if options.interval is None else (options.interval.start, options.interval.end),
        )
    except AmbrRefusal as exc:
        raise coded_refusal(exc) from exc
