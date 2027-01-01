# From a run bundle to pandas

This guide reads a run bundle in a notebook. It gives one pandas data frame for each
channel of the run. Each frame keeps its unit and the source digest when available.

## Get the bundle

Open the run and select **Export bundle…**, then **Download**. Keep every component
selected. Any member of the workspace can download the bundle. The route is
`GET /api/runs/{run_id}/export`. Delegated credentials can call it only when a workspace
admin explicitly grants `export:read`.

The file name is the run name and the start of the run ID, for example
`fed-batch-7-1a2b3c4d.zip`.

## What the bundle holds

| Member | It holds |
| --- | --- |
| `manifest.json` | The format version, the data revision, the selection, the source digests and the reason for each missing part |
| `run.json` | Run name, origin time, organism, strain, metadata and direct `seed_links` when present |
| `curation_actions.json` | The curation actions that touched the run |
| `series.csv` | One row for each series segment, with display name, source column and descriptor |
| `timeseries.csv` | One row for each reading, after curation |
| `samples.csv` | One row for each physical sample, including withdrawal samples without assays |
| `assays.csv` | One row for each assay result |
| `endpoints.csv` | One row per untimed sample or well reading when present, also included under the run in workspace bundles |
| `events.csv` | The run events |
| `phases.csv` | The process phases |
| `sources/<file name>` | The uploaded files, byte for byte |
| `audit.jsonl` | The audit rows that name the run, for a workspace admin only |

A `series.csv` row holds the constants for one series segment:

- `series_key`: short join key (`s1`, `s2`, ...) referenced by `timeseries.csv`;
- `variable_code` and `variable_display_name`: the metric;
- `unit`: the unit symbol of the series;
- `acquisition_id`, `series_id` and `series_descriptor`: the plot series identity and JSON
  descriptor;
- `data_source_id` and `column_name`: the uploaded source and column header.

A `timeseries.csv` row holds one reading:

- `series_key`: joins the reading to `series.csv`;
- `variable_code` and `unit`: the metric code and unit symbol;
- `time_hours`: hours from the run origin;
- `value`: the value in that unit;
- `quality`: `good`, `suspect` or `bad`;
- `source_row_index`: zero-based row index in the source file (`source_cell` origin);
- `ineligibility_reason`: why fermPlot excludes the reading from calculations, or empty;
- `reading_notes`: JSON advisory notes on an eligible reading, for example a pH reading
  outside the calibrated span, or empty.

A reading excluded from calculations may still show its reported value. For example,
an `OD 600` column without a unit retains the file values, a blank `unit` and the
reason `reported_unit_missing`. Check `ineligibility_reason` before using any number.
A `nan` value indicates a missing instrument reading.

A text cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return starts
with an apostrophe. A spreadsheet then shows it as text. Plain numbers keep their sign.

## Read the manifest

Set `bundle_path` to the file you downloaded.

```python
import hashlib
import json
import zipfile

import pandas as pd

bundle_path = "fed-batch-7-1a2b3c4d.zip"
bundle = zipfile.ZipFile(bundle_path)
manifest = json.loads(bundle.read("manifest.json"))
if manifest["bundle_format_version"] not in (4, 5):
    raise ValueError(f"unknown bundle format {manifest['bundle_format_version']}")
```

`manifest["components"]` has one entry for each component. An entry with
`"included": false` gives the `reason`.

## Check the source digests

Each source file in the manifest has a `checksum_sha256`. fermPlot recorded it when the
file arrived. This step computes the digest of the file in the bundle and compares the
two.

```python
sources = manifest["components"]["sources"]
source_files = {entry["data_source_id"]: entry for entry in sources.get("omitted", [])}
for source in sources.get("members", []):
    digest = hashlib.sha256(bundle.read(source["member"])).hexdigest()
    if source["checksum_sha256"] and digest != source["checksum_sha256"]:
        raise ValueError(f"{source['member']} does not match its recorded SHA-256")
    source_files[source["data_source_id"]] = source
```

A source with `"integrity": "unverified_source"` has no recorded digest. Nothing proves
its content. The manifest lists each source that the bundle cannot carry under
`omitted`, with the reason.

## Find the sheet and source profile

A source that a source profile read has a `source_profile`: the profile's `id` and
`name`, and the `revision` that read the source. The `revision` has an `id` and a
`revision_number`. The source's `sheet` is the worksheet that revision read, `null` for
a delimited file. A source read any other way has `null` for both.

## Build one frame for each channel

A channel is one column of one source file. Join `timeseries.csv` to `series.csv` on
`series_key` to attach each reading's `data_source_id` and `column_name`.

```python
series = pd.read_csv(bundle.open("series.csv"), dtype=str, keep_default_na=False)
points = pd.read_csv(bundle.open("timeseries.csv")).merge(
    series[["series_key", "data_source_id", "column_name"]],
    on="series_key",
    how="left",
    validate="many_to_one",
)

frames = {}
for (source_id, column), channel in points.groupby(
    ["data_source_id", "column_name"], sort=False
):
    source = source_files.get(source_id, {})
    frame = channel.set_index("time_hours")[["value", "quality", "ineligibility_reason"]]
    frame.attrs = {
        "data_source_id": source_id,
        "metric": channel["variable_code"].iloc[0],
        "unit": channel["unit"].iloc[0],
        "source_file": source.get("filename"),
        "source_sha256": source.get("checksum_sha256"),
        "source_sheet": source.get("sheet"),
        "source_profile": source.get("source_profile"),
        "data_revision": manifest["data_revision"],
    }
    frames[(source.get("member", f"omitted/{source_id}"), column)] = frame

assert sum(map(len, frames.values())) == len(points)
```

The key of `frames` is the source file's member in the bundle and the column header, for
example `("sources/bioreactor.csv", "Glucose (g/L)")`. Two uploads with the same file name
get different members (`bioreactor.csv`, `bioreactor-2.csv`). When a file is absent, the key
uses `omitted/<data_source_id>` in place of the member. Two absent files can have the same
column name. The ID keeps both channels distinct. A header-only table yields no frames.

`frame.attrs` keeps the data source ID, the unit, the source digest, the sheet and the
source profile. Some pandas operations drop `attrs`, so copy them to each frame you derive.

`data_revision` changes each time the run data changes. Compare it with a later bundle
to see whether the run changed.

## Read the assays

`assays.csv` has one row for each assay result. `value` is in the canonical `unit` of the
metric. `reported_value` and `reported_unit` keep what the lab reported. `censoring` is
`left` when the true value is below `value`, and `right` when it is above.

`value_json` holds a structured result as a JSON object or array, with sorted keys. It is
empty for a number, a text result or an absent value. Format 4 bundles do not have this
column.

```python
assays = pd.read_csv(bundle.open("assays.csv"))
if "value_json" in assays:
    assays["value_json"] = assays["value_json"].map(json.loads, na_action="ignore")
bundle.close()
```
