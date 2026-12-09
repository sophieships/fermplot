# Profile library

Each directory is one export layout of an instrument's software, approved on a public
export. A workspace imports an entry as a proposed profile on its own staged file and
approves it there (`docs/contracts/source-profiles.md`, "Library").

## Contributing

Open a pull request that adds one directory, named by the entry id in lower-case letters,
digits and hyphens, holding:

- `entry.json`: software, version, the profile's default name, the skeleton's file name,
  and the origin: the public export's file name, URL, SHA-256, licence and attribution,
  the documentation that settled the layout, and the `accounting` the export reads with
  under the layout (`rows_read`, `rows_excluded`, `rows_unread`, `blank_rows`).
- `profile.json` holds the layout (grammar 1, `docs/contracts/layout-profiles.md`) and the
  rules for timeseries channels. In a samples layout, `analyte` columns name metrics by
  `code` and declare units by `symbol` when the export omits them. For an export with a
  `series_key`, the skeleton tests select the first series and check its accounting
  against the corresponding series in the public export.
- The skeleton, made from the export with `scripts/layout_skeleton/`. Read every text it
  reports keeping; commit no real value. For a workbook, pass `--sheet` and `--rows` so
  the skeleton holds the sheet the layout reads and stays small.
- `records.json` holds the timeseries records or the samples and assay results. Generate
  it with `make test-unit TEST_PATHS=tests/test_profile_library.py GOLDEN_UPDATE=1` and
  review the output.

Settle every layout question from the export and its software's documentation, not by
guessing. Contributions are licensed under Apache-2.0, and each entry keeps its source's attribution in
`entry.json`.
