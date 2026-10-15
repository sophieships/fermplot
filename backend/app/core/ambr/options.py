"""Channel selection and the canonical interpretation options of an ambr250 station import."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from os import PathLike
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.ambr.catalog import Catalog, check_catalog_size, parse_catalog
from app.core.ambr.history import LocalTick, parse_interval_bound
from app.core.ambr.package import StationPackage
from app.core.ambr.refusal import AmbrRefusal, echo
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


def _length_delimited(parts: Iterable[str]) -> bytes:
    out = bytearray()
    for part in parts:
        encoded = part.encode("utf-8")
        out += len(encoded).to_bytes(8, "big") + encoded
    return bytes(out)


def channel_token(member_path: str, station: str, variable_key: str) -> str:
    """Return the ``column_name`` that identifies one history member's channel."""
    digest = hashlib.sha256(
        _length_delimited((ADAPTER_VERSION, member_path, station, variable_key))
    ).hexdigest()
    return TOKEN_PREFIX + digest


def manifest_digest(members: Iterable[tuple[str, str]]) -> str:
    """Return the SHA-256 over sorted ``(member path, member sha256)`` pairs."""
    return hashlib.sha256(
        _length_delimited(part for pair in sorted(members) for part in pair)
    ).hexdigest()


def canonical_json(value: object) -> str:
    """Serialize options exactly as they are stored and fingerprinted."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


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
    if not definition.units:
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
                        {"variable_key": key, "code": code} for key, code in verdicts if code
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


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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
    check_catalog_size(package.catalog_path, package.declared_size(package.catalog_path))
    catalog_bytes = package.read(package.catalog_path)
    catalog = parse_catalog(catalog_bytes)
    experiment_bytes = package.read(package.experiment_path)
    first_line = experiment_bytes[:_EXPERIMENT_HEAD_BYTES].decode("utf-8-sig", errors="replace")
    first_line = first_line.split("\n", 1)[0]
    if not first_line.startswith(EXPERIMENT_HEADER_PREFIX):
        raise AmbrRefusal(
            "ambr_experiment_format_unsupported",
            f"{echo(package.experiment_path)!r} does not start with "
            f"{EXPERIMENT_HEADER_PREFIX!r}",
            {"member": echo(package.experiment_path), "header": echo(first_line)},
        )

    present = {member.header.variable_key for member in package.histories.values()}
    selected = _select_channels(catalog, present, channels)
    station = package.station
    if station is None:
        raise AmbrRefusal("ambr_no_channels", "The station ZIP has no history members", {})

    members: list[dict[str, str | None]] = []
    for path in sorted(package.histories):
        key = package.histories[path].header.variable_key
        if key not in selected:
            continue
        definition = catalog.definitions[key]
        members.append(
            {
                "path": path,
                "sha256": _sha256(package.read(path)),
                "variable_key": key,
                "name": definition.name,
                "units": definition.units,
                "role": definition.role,
                "mode": definition.mode,
                "datatype": definition.datatype,
            }
        )

    consumed = [
        (package.catalog_path, _sha256(catalog_bytes)),
        (package.experiment_path, _sha256(experiment_bytes)),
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
        options_text=canonical_json(options),
        station=station,
        members=members,
        interval=bounds,
    )


def plan_interpretation(
    zip_path: str | PathLike[str],
    timezone: str | None,
    channels: Sequence[str] | None = None,
    interval: tuple[str, str] | None = None,
) -> SourceInterpretation:
    """Build the source interpretation for importing one ambr250 station ZIP.

    Args:
        zip_path: The uploaded station ZIP on disk.
        timezone: The IANA zone of the station's naive clock.
        channels: VariableKeys to import; None selects the eligible core channels present.
        interval: Half-open ``(start, end)`` naive times in the declared clock, or None.

    Raises:
        AmbrRefusal: When the timezone, package, channels or interval cannot be imported.
    """
    if not timezone:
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
