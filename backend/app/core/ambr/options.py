"""Channel selection and the canonical interpretation options of an ambr250 station import."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from os import PathLike
from typing import IO
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.ambr.catalog import Catalog, ChannelDefinition, check_catalog_size, parse_catalog
from app.core.ambr.history import LocalTick, parse_interval_bound
from app.core.ambr.package import StationPackage
from app.core.ambr.refusal import AmbrRefusal, echo
from app.core.digests import UTF8_COMPACT, canonical_bytes, sha256_hex
from app.core.record_producers import stated_unit
from app.core.source_interpretation import SourceInterpretation

ADAPTER_VERSION = "ambr250_pegasus003_v1"
TIMESTAMP_POLICY = "ambr_naive_iso8601_100ns_v1"
EXPERIMENT_HEADER_PREFIX = "ambr250 Experiment Data, Format Version "
TOKEN_PREFIX = "ambr1:"
CORE_CHANNELS = (
    "pH (pH)",
    "Temperature (°C)",
    "DO (% air sat.)",
    "OUR (mmol/L/h)",
    "CER (mmol/L/h)",
    "Off-gas O₂% (%)",
    "Off-gas CO₂% (%)",
    "Stir speed (rpm)",
    "Air flow (mL/min)",
    "Total gas flow (mL/min)",
    "Volume - net water loss (mL)",
    "Base volume pumped (mL)",
    "Acid volume pumped (mL)",
    "Antifoam volume pumped (mL)",
    "Feed#1 volume pumped (mL)",
    "Feed#2 volume pumped (mL)",
    "Feed#3 volume pumped (mL)",
    "Feed#4 volume pumped (mL)",
)
_NUMERIC_DATATYPES = {"double", "int"}
_SUPPORTED_MODES = {"Continuous", "Discontinuous"}
_EXPERIMENT_HEAD_BYTES = 4096


@dataclass(frozen=True)
class StationPlan:
    """The derived options of one station import and the bounds its producer applies.

    Attributes:
        options_text: Canonical JSON stored as ``data_sources.interpretation_options``.
        station: The ObjectKey of the station.
        members: The selected history members' descriptors, sorted by path.
        interval: The half-open ``[start, end)`` bounds in the declared clock, if any.
    """

    options_text: str
    station: str
    members: list[dict[str, str | None]]
    interval: tuple[LocalTick, LocalTick] | None


@dataclass(frozen=True)
class StationChannel:
    """A VariableKey an import of a station could name, and whether the import takes it.

    Attributes:
        key: The VariableKey.
        definition: Its catalog definition, or None when the catalog has none or conflicts.
        code: The ``ambr_channel_*`` code that keeps it out of an import, or None.
        default: Whether an import that names no channels takes it.
    """

    key: str
    definition: ChannelDefinition | None
    code: str | None
    default: bool


def _length_delimited(parts: Iterable[str]) -> bytes:
    out = bytearray()
    for part in parts:
        encoded = part.encode("utf-8")
        out += len(encoded).to_bytes(8, "big") + encoded
    return bytes(out)


def channel_token(member_path: str, station: str, variable_key: str) -> str:
    """Return the ``column_name`` that identifies one history member's channel."""
    digest = sha256_hex(_length_delimited((ADAPTER_VERSION, member_path, station, variable_key)))
    return TOKEN_PREFIX + digest


def manifest_digest(members: Iterable[tuple[str, str]]) -> str:
    """Return the SHA-256 over sorted ``(member path, member sha256)`` pairs."""
    return sha256_hex(_length_delimited(part for pair in sorted(members) for part in pair))


def eligibility_code(catalog: Catalog, present: set[str], key: str) -> str | None:
    """Return the code that keeps a VariableKey out of an import, or None if eligible."""
    if key in catalog.conflicts:
        return "ambr_channel_definition_conflict"
    definition = catalog.definitions.get(key)
    if definition is None:
        return "ambr_channel_not_in_catalog"
    role = definition.role or ""
    if role == "Property":
        return "ambr_channel_property"
    if "Setpoint" in role:
        return "ambr_channel_setpoint"
    if role != "PresentValue" or "No present value" in definition.flags:
        return "ambr_channel_not_present_value"
    if definition.datatype == "string":
        return "ambr_channel_text_payload"
    if definition.datatype not in _NUMERIC_DATATYPES:
        return "ambr_channel_not_numeric"
    if definition.mode == "ExtendPointsForward":
        return "ambr_channel_extend_points_forward"
    if definition.mode not in _SUPPORTED_MODES:
        return "ambr_channel_mode_unsupported"
    if stated_unit(definition.units) is None:
        return "ambr_channel_unitless"
    if key not in present:
        return "ambr_channel_not_in_package"
    return None


def _refuse_channels(refused: list[dict[str, str]], message: str) -> AmbrRefusal:
    return AmbrRefusal(refused[0]["code"], message, {"refused_channels": refused})


def _select_channels(
    catalog: Catalog, present: set[str], channels: Sequence[str] | None
) -> list[str]:
    if channels is None:
        verdicts = [(key, eligibility_code(catalog, present, key)) for key in CORE_CHANNELS]
        selected = [key for key, code in verdicts if code is None]
        if not selected:
            raise AmbrRefusal(
                "ambr_no_channels",
                "No default channel is eligible and present in the station ZIP",
                {
                    "refused_channels": [
                        {"variable_key": key, "code": code}
                        for key, code in verdicts
                        if code is not None
                    ]
                },
            )
        return sorted(selected)

    if not channels:
        raise AmbrRefusal("ambr_no_channels", "The channel list is empty", {})
    duplicates = sorted(key for key, count in Counter(channels).items() if count > 1)
    if duplicates:
        raise AmbrRefusal(
            "ambr_channel_duplicate",
            f"The channel list repeats {len(duplicates)} VariableKeys",
            {"duplicates": [echo(key) for key in duplicates]},
        )
    refused = [
        {"variable_key": echo(key), "code": code}
        for key in channels
        if (code := eligibility_code(catalog, present, key)) is not None
    ]
    if refused:
        raise _refuse_channels(
            refused, f"{len(refused)} of {len(channels)} requested channels cannot be imported"
        )
    return sorted(channels)


def _interval(interval: tuple[str, str] | None) -> tuple[LocalTick, LocalTick] | None:
    if interval is None:
        return None
    start_text, end_text = interval
    start, end = parse_interval_bound(start_text), parse_interval_bound(end_text)
    if start is None or end is None or not start < end:
        raise AmbrRefusal(
            "ambr_interval_invalid",
            "The interval needs two naive ISO-8601 times with start before end",
            {"start": echo(start_text), "end": echo(end_text)},
        )
    return start, end


def _station_documents(package: StationPackage) -> tuple[bytes, Catalog, bytes]:
    check_catalog_size(package.catalog_path, package.declared_size(package.catalog_path))
    catalog_bytes = package.read(package.catalog_path)
    catalog = parse_catalog(catalog_bytes)
    experiment_bytes = package.read(package.experiment_path)
    first_line = experiment_bytes[:_EXPERIMENT_HEAD_BYTES].decode("utf-8-sig", errors="replace")
    first_line = first_line.split("\n", 1)[0]
    if not first_line.startswith(EXPERIMENT_HEADER_PREFIX):
        raise AmbrRefusal(
            "ambr_experiment_format_unsupported",
            f"{echo(package.experiment_path)!r} does not start with {EXPERIMENT_HEADER_PREFIX!r}",
            {"member": echo(package.experiment_path), "header": echo(first_line)},
        )
    return catalog_bytes, catalog, experiment_bytes


def _present(package: StationPackage) -> set[str]:
    return {member.header.variable_key for member in package.histories.values()}


def _station(package: StationPackage) -> str:
    if package.station is None:
        raise AmbrRefusal("ambr_no_channels", "The station ZIP has no history members", {})
    return package.station


def station_channels(package: StationPackage) -> tuple[str, list[StationChannel]]:
    """Return an opened station ZIP's station and each channel an import of it could name.

    The channels are every ``CORE_CHANNELS`` key, in that order, then each other VariableKey
    a history member names, sorted. Each carries the code ``plan_station`` refuses it with.

    Raises:
        AmbrRefusal: When the package, its catalog or its experiment file cannot be read,
            or it has no history members.
    """
    _, catalog, _ = _station_documents(package)
    station = _station(package)
    present = _present(package)
    channels = []
    for key in (*CORE_CHANNELS, *sorted(present.difference(CORE_CHANNELS))):
        code = eligibility_code(catalog, present, key)
        default = key in CORE_CHANNELS and code is None
        channels.append(StationChannel(key, catalog.definitions.get(key), code, default))
    return station, channels


def plan_station(
    package: StationPackage,
    channels: Sequence[str] | None,
    interval: tuple[str, str] | None,
) -> StationPlan:
    """Select channels from an opened station ZIP and derive its canonical options.

    Raises:
        AmbrRefusal: When the package or a requested channel cannot be imported.
    """
    bounds = _interval(interval)
    catalog_bytes, catalog, experiment_bytes = _station_documents(package)
    selected = _select_channels(catalog, _present(package), channels)
    station = _station(package)

    members: list[dict[str, str | None]] = []
    for path in sorted(package.histories):
        key = package.histories[path].header.variable_key
        if key not in selected:
            continue
        definition = catalog.definitions[key]
        members.append(
            {
                "path": path,
                "sha256": package.sha256(path),
                "variable_key": key,
                "name": definition.name,
                "units": definition.units,
                "role": definition.role,
                "mode": definition.mode,
                "datatype": definition.datatype,
            }
        )

    consumed = [
        (package.catalog_path, sha256_hex(catalog_bytes)),
        (package.experiment_path, sha256_hex(experiment_bytes)),
        *((str(member["path"]), str(member["sha256"])) for member in members),
    ]
    options = {
        "adapter_version": ADAPTER_VERSION,
        "station": station,
        "channels": selected,
        "interval": (
            None
            if bounds is None
            else {"start": bounds[0].canonical(), "end": bounds[1].canonical()}
        ),
        "member_manifest_digest": manifest_digest(consumed),
        "members": members,
    }
    return StationPlan(
        options_text=canonical_bytes(options, UTF8_COMPACT).decode(),
        station=station,
        members=members,
        interval=bounds,
    )


def plan_interpretation(
    zip_path: str | PathLike[str] | IO[bytes],
    timezone: str | None,
    channels: Sequence[str] | None = None,
    interval: tuple[str, str] | None = None,
) -> SourceInterpretation:
    """Build the source interpretation for importing one ambr250 station ZIP.

    Args:
        zip_path: The uploaded station ZIP, on disk or open.
        timezone: The IANA zone of the station's naive clock.
        channels: VariableKeys to import; None selects the eligible core channels present.
        interval: Half-open ``(start, end)`` naive times in the declared clock, or None.

    Raises:
        AmbrRefusal: When the timezone, package, channels or interval cannot be imported.
    """
    if timezone is None or timezone == "":
        raise AmbrRefusal(
            "ambr_timezone_required", "An ambr250 station import needs a declared timezone", {}
        )
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise AmbrRefusal(
            "ambr_timezone_invalid",
            f"Timezone {echo(timezone)!r} is not an IANA timezone name",
            {"timezone": echo(timezone)},
        ) from exc
    with StationPackage(zip_path) as package:
        plan = plan_station(package, channels, interval)
    return SourceInterpretation(
        kind="timeseries",
        timezone=timezone,
        timestamp_policy=TIMESTAMP_POLICY,
        parser_version=ADAPTER_VERSION,
        options=plan.options_text,
    )
