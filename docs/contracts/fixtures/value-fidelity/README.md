# Value-fidelity oracle

`timestamped.csv` pins offset-aware and declared-zone timestamps across the 2025 America/Los_Angeles fall-back day, duplicate timestamps, missing cells, non-numeric `nan` text, source-number spellings, and Fahrenheit conversion.

`relative.csv` pins a `Time (h)` upload carrying a subset of the same source-number spellings and Fahrenheit values.

`expected.json` pins the observed raw, normalized, curated, run-data, and comparison representations for both files. Current deviations remain visible: `value_raw` reflects pandas formatting and the global catalog lacks the fixture's quantized Fahrenheit factor (#690), duplicate timestamps remain distinct (#688), and timezone and origin behavior remain owned by #632 and #633. Any change to `expected.json` must cite a dated contract amendment in the commit message.

`generate_expected.py` is the thin entrypoint for the shared backend oracle implementation; run it with `cd backend && uv run python ../docs/contracts/fixtures/value-fidelity/generate_expected.py` to deliberately regenerate `expected.json` by uploading both CSVs through the HTTP endpoint, running the ingestion worker, reading all three measurement layers, and calling both public run APIs against the explicitly selected test database.
