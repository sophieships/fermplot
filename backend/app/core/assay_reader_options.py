"""The ``assay_reader`` options every analyser reader takes, and the interpretation they make."""

from __future__ import annotations

import re
from typing import Annotated, ClassVar, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints, ValidationError

from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.layout_profile.columns import METRIC_CODE_CHARS
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.record_producers import implements
from app.core.source_interpretation import SourceInterpretation
from app.core.strict_timestamp import SOURCE_INTERPRETATION_UNSUPPORTED

MAX_ANALYTES = 1_000

_METRIC_CODE = re.compile(r"[^\x00-\x1f\x7f-\x9f]+")


def _metric_code(text: str) -> str:
    if _METRIC_CODE.fullmatch(text) is None:
        raise ValueError(f"metric code {text!r} holds a control character")
    return text


MetricCode = Annotated[
    str,
    StringConstraints(min_length=1, max_length=METRIC_CODE_CHARS),
    AfterValidator(_metric_code),
]


class ReaderOptions(BaseModel):
    """The ``assay_reader`` form field: the reader it names and that reader's analyte map."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    parser_version: ClassVar[str]
    timestamp_policy: ClassVar[str]
    extensions: ClassVar[tuple[str, ...]]

    def interpretation(self, timezone: str | None) -> SourceInterpretation:
        """Return the interpretation of an assay upload read under these options."""
        return SourceInterpretation(
            kind="assay",
            timezone=timezone,
            timestamp_policy=self.timestamp_policy,
            parser_version=self.parser_version,
            options=canonical_bytes(self.model_dump(mode="json"), UTF8_COMPACT).decode(),
        )


Options = TypeVar("Options", bound=ReaderOptions)


def stored_options(options: type[Options], interpretation: SourceInterpretation) -> Options:
    """Return the options a stored interpretation holds for the reader ``options`` belongs to.

    Raises:
        LayoutRefusal: ``source_interpretation_unsupported`` when the interpretation is not
            one that reader reproduces.
    """
    if not implements(options, interpretation):
        raise _unsupported(interpretation)
    try:
        return options.model_validate_json(interpretation.options or "")
    except ValidationError as exc:
        raise _unsupported(interpretation) from exc


def _unsupported(interpretation: SourceInterpretation) -> LayoutRefusal:
    return LayoutRefusal(
        SOURCE_INTERPRETATION_UNSUPPORTED,
        "Stored source interpretation requires unavailable parser profile "
        f"{interpretation.parser_version!r}/{interpretation.timestamp_policy!r}",
        {
            "parser_version": interpretation.parser_version,
            "timestamp_policy": interpretation.timestamp_policy,
        },
    )
