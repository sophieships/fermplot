"""Safe causes for an ambr250 station upload refused at its ZIP, catalog or history files."""

from __future__ import annotations

from collections.abc import Mapping

AMBR_FAILURE_MESSAGES: Mapping[str, str] = {
    "ambr_catalog_format_unsupported": (
        "The station's VariableIdentifiers.txt is not a Format Version 2.0 catalog."
    ),
    "ambr_catalog_invalid": "The station's VariableIdentifiers.txt could not be read.",
    "ambr_channel_duplicate": "The channel list names one channel twice.",
    "ambr_experiment_format_unsupported": (
        "The station's ambr250 Experiment.txt has an unsupported format."
    ),
    "ambr_history_format_unsupported": (
        "A history file in the station ZIP is not a PEGASUS_TIMESERIES_FILE_003 file."
    ),
    "ambr_history_invalid": "A history file in the station ZIP could not be read.",
    "ambr_interval_invalid": "The import interval is not a valid start and end time.",
    "ambr_member_manifest_mismatch": (
        "The station ZIP no longer matches the channels recorded for this upload."
    ),
    "ambr_no_channels": "The station upload selects no channels to import.",
    "ambr_options_invalid": "The ambr250 import options are not valid.",
    "ambr_record_invalid": "A history file in the station ZIP has an unreadable record.",
    "ambr_required_member_duplicate": (
        "The station ZIP holds more than one catalog or experiment file."
    ),
    "ambr_required_member_missing": (
        "The station ZIP has no VariableIdentifiers.txt or ambr250 Experiment.txt."
    ),
    "ambr_station_mismatch": (
        "The history files in the station ZIP belong to more than one station."
    ),
    "ambr_submicrosecond_collision": (
        "A channel has two different timestamps within one microsecond."
    ),
    "ambr_timezone_invalid": "The declared time zone is not a known time zone.",
    "ambr_timezone_required": ("The ambr250 station upload has no declared time zone."),
    "ambr_too_many_records": "The station import has more records than the limit.",
    "ambr_value_invalid": (
        "A history file has a value that is not a number, NaN, Infinity or empty."
    ),
    "ambr_zip_invalid": "The station upload is not a readable ZIP file.",
    "ambr_zip_member_duplicate": "The station ZIP repeats a member path.",
    "ambr_zip_member_encrypted": "The station ZIP has an encrypted member.",
    "ambr_zip_member_path_invalid": "The station ZIP has a member with an unsafe path.",
    "ambr_zip_member_symlink": "The station ZIP has a member that is a symbolic link.",
    "ambr_zip_too_large": "The station ZIP expands beyond the size limit.",
    "ambr_zip_too_many_members": "The station ZIP has too many members.",
}
