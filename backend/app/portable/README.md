# Send instrument files to the inbox

[Watch an export folder](../../../docs/folder-watch.md) with Python alone or use `fp watch`
with the base installation. This command sends files to the configured server.

# Check an instrument export locally

From the repository root, install the check extra with Python 3.12 or later.

```sh
uv pip install './backend/app/portable[check]'
fp check run.csv
fp check samples.tsv --json
fp check export.xlsx --skeleton example.xlsx
```

The command reads CSV, TSV, TXT and XLSX files up to 50 MiB. It uses no server or
database. It treats timestamps without an offset as UTC. A workbook report names the
sheet checked. The local assay check covers result cells, times and repeat identities.
It does not resolve metrics or validate sample metadata against a workspace.

A read exits 0 and lists source rows, channels, units and time ranges. A refusal or
an unresolved layout exits 1. The report gives the refusal code and available cell
coordinates or lists the layout decisions still needed. Invalid arguments, missing
check dependencies and unexpected reader failures exit 2. Use `--json` for scripts.

`--skeleton` writes a new file even when the layout needs review, if the scrubber can
replace the values safely. A workbook skeleton contains one sheet. Check the output
before sharing it. Headers, units, sheet names, preamble keys and status words can
contain identifying text. An existing destination or a failed scrub exits 1.

The base install supports `fp inspect`, `fp validate` and `fp verify-bundle` on Python 3.11 or later.
