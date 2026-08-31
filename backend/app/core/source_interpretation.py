"""Immutable interpretation profiles for uploaded scientific source files."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Literal, Protocol, cast

SourceKind = Literal["timeseries", "assay"]

CURRENT_TIMESTAMP_POLICY = "strict_iso8601_v1"
CURRENT_PARSER_VERSION = "fermplot_csv_v2"
LEGACY_TIMESTAMP_POLICY = "legacy_pandas_infer_utc_v1"
LEGACY_PARSER_VERSION = "fermplot_csv_legacy_v1"


class InterpretationSource(Protocol):
    """Structural subset of a data-source row needed to recover its profile."""

    source_kind: str
    interpretation_timezone: str | None
    timestamp_policy: str
    parser_version: str


@dataclass(frozen=True)
class SourceInterpretation:
    """The scientific choices that determine how identical bytes are parsed."""

    kind: SourceKind
    timezone: str | None
    timestamp_policy: str = CURRENT_TIMESTAMP_POLICY
    parser_version: str = CURRENT_PARSER_VERSION

    @property
    def fingerprint(self) -> str:
        """Return the stable SHA-256 identity used by the database unique index."""
        identity = "\x1f".join(
            (self.kind, self.timezone or "", self.timestamp_policy, self.parser_version)
        )
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()

    @property
    def is_current(self) -> bool:
        """Return whether the running parser implements this exact profile."""
        return (
            self.timestamp_policy == CURRENT_TIMESTAMP_POLICY
            and self.parser_version == CURRENT_PARSER_VERSION
        )

    def as_dict(self) -> dict[str, str | None]:
        """Serialize the applied interpretation for API and audit responses."""
        return {
            "kind": self.kind,
            "timezone": self.timezone,
            "timestamp_policy": self.timestamp_policy,
            "parser_version": self.parser_version,
            "fingerprint": self.fingerprint,
        }


def current_interpretation(kind: str, timezone: str | None) -> SourceInterpretation:
    """Build the profile applied to a newly uploaded source."""
    if kind not in {"timeseries", "assay"}:
        raise ValueError(f"Unsupported source kind {kind!r}")
    return SourceInterpretation(kind=cast(SourceKind, kind), timezone=timezone)


def stored_interpretation(source: InterpretationSource) -> SourceInterpretation:
    """Rebuild the immutable profile persisted on a data-source row."""
    # SQLAlchemy applies Python column defaults during flush, so transient model
    # instances used by synchronous pipeline callers may not carry them yet.
    kind = getattr(source, "source_kind", None) or "timeseries"
    if kind not in {"timeseries", "assay"}:
        raise ValueError(f"Unsupported stored source kind {kind!r}")
    return SourceInterpretation(
        kind=cast(SourceKind, kind),
        timezone=getattr(source, "interpretation_timezone", None),
        timestamp_policy=(
            getattr(source, "timestamp_policy", None) or CURRENT_TIMESTAMP_POLICY
        ),
        parser_version=getattr(source, "parser_version", None) or CURRENT_PARSER_VERSION,
    )
