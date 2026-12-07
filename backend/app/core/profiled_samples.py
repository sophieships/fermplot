"""Assay reader for samples tables read under a layout profile (``fermplot_samples_table_v2``)."""

from __future__ import annotations

from typing import ClassVar

from app.core.assay_rows import ASSAY_REPEAT_FIELDS, AssayRead
from app.core.layout_profile.grammar import LayoutProfile, canonical_json, parse_profile
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.samples import read_samples
from app.core.record_producers import implements
from app.core.source_interpretation import SourceInterpretation
from app.core.strict_timestamp import SOURCE_INTERPRETATION_UNSUPPORTED

PARSER_VERSION = "fermplot_samples_table_v2"
V1_PARSER_VERSION = "fermplot_samples_table_v1"
TIMESTAMP_POLICY = "declared_format_v1"


def samples_interpretation(profile: LayoutProfile, timezone: str | None) -> SourceInterpretation:
    """Return the interpretation of an assay upload read under a samples ``profile``."""
    return SourceInterpretation(
        kind="assay",
        timezone=timezone,
        timestamp_policy=TIMESTAMP_POLICY,
        parser_version=PARSER_VERSION,
        options=canonical_json(profile),
    )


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


class ProfiledSamplesReader:
    """Read a samples table under the layout profile its stored interpretation holds."""

    parser_version = PARSER_VERSION
    timestamp_policy = TIMESTAMP_POLICY
    censored: ClassVar[bool] = True

    @classmethod
    def read(cls, data: bytes, interpretation: SourceInterpretation) -> AssayRead:
        """Read the stored bytes under the stored profile into one row per analyte value.

        Raises:
            LayoutRefusal: ``source_interpretation_unsupported`` when the stored
                interpretation is not one this reader reproduces, or the code of the
                first rule the file breaks.
        """
        if not implements(cls, interpretation):
            raise _unsupported(interpretation)
        try:
            profile = parse_profile(interpretation.options or "")
        except LayoutRefusal as exc:
            raise _unsupported(interpretation) from exc
        if profile.target != "samples":
            raise _unsupported(interpretation)
        rows = read_samples(data, profile, timezone=interpretation.timezone, censored=cls.censored)
        return AssayRead(
            columns=profile.header.find,
            rows=rows,
            repeat_fields=tuple(role for role in ASSAY_REPEAT_FIELDS if profile.positions(role)),
        )


class ProfiledSamplesV1Reader(ProfiledSamplesReader):
    """Read a source stored under ``fermplot_samples_table_v1``, which refuses ``<0.1``."""

    parser_version = V1_PARSER_VERSION
    censored = False
