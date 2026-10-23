"""Immutable interpretation profiles for uploaded scientific source files."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol, cast

from app.core.digests import sha256_hex

SourceKind = Literal["timeseries", "assay"]

CURRENT_TIMESTAMP_POLICY = "strict_iso8601_v1"
CURRENT_PARSER_VERSION = "fermplot_csv_v2"


class InterpretationSource(Protocol):
    """Structural subset of a data-source row needed to recover its profile."""

    source_kind: str
    interpretation_timezone: str | None
    timestamp_policy: str
    parser_version: str
    interpretation_options: str | None


@dataclass(frozen=True)
class SourceInterpretation:
    """The scientific choices that determine how identical bytes are parsed."""

    kind: SourceKind
    timezone: str | None
    timestamp_policy: str = CURRENT_TIMESTAMP_POLICY
    parser_version: str = CURRENT_PARSER_VERSION
    options: str | None = None

    @property
    def fingerprint(self) -> str:
        """Return the stable SHA-256 identity used by the database unique index."""
        identity = "\x1f".join(
            (self.kind, self.timezone or "", self.timestamp_policy, self.parser_version)
        )
        if self.options is not None:
            identity += "\x1f" + self.options
        return sha256_hex(identity.encode("utf-8"))

    @property
    def is_current(self) -> bool:
        """Return whether a registered record producer implements this exact profile."""
        from app.core.record_producer_registry import declared_timestamp_policy

        return declared_timestamp_policy(self.parser_version) == self.timestamp_policy

    def as_dict(self) -> dict[str, str | None]:
        """Serialize the applied interpretation for API and audit responses."""
        return {
            "kind": self.kind,
            "timezone": self.timezone,
            "timestamp_policy": self.timestamp_policy,
            "parser_version": self.parser_version,
            "options": self.options,
            "fingerprint": self.fingerprint,
        }


def current_interpretation(kind: str, timezone: str | None) -> SourceInterpretation:
    """Build the profile applied to a newly uploaded source."""
    if kind not in {"timeseries", "assay"}:
        raise ValueError(f"Unsupported source kind {kind!r}")
    return SourceInterpretation(kind=cast(SourceKind, kind), timezone=timezone)


def stored_interpretation(source: InterpretationSource) -> SourceInterpretation:
    """Rebuild the immutable profile persisted on a data-source row."""
    # SQLAlchemy applies column defaults at flush, so a transient instance may lack them.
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
        options=getattr(source, "interpretation_options", None),
    )
