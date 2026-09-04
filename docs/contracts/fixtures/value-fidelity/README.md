# Value-fidelity oracle

`timestamped.csv` pins offset-aware and declared-zone timestamps across the 2025 America/Los_Angeles fall-back day, missing cells, non-numeric `nan` text, source-number spellings, and Fahrenheit conversion. It holds no repeated instant: one metric column at one instant twice is now a parse-time rejection (`docs/contracts/source-interpretation.md`, "Duplicate timestamp amendment (2026-09-04)").

`relative.csv` pins a `Time (h)` upload carrying a subset of the same source-number spellings and Fahrenheit values, plus the duplicate case: its last row repeats the `0.5` reading, so both rows persist as `suspect` with a `duplicate_timestamp` warn flag and the run-data response reports the count.

`expected.json` pins the observed raw, normalized, curated, run-data, and comparison representations for both files. The fixture seeds Fahrenheit as the exact ratios 5/9 and -160/9, so converted values are compared with binary64 identity. Current deviations remain visible: timezone and origin behavior remain owned by #632 and #633. Any change to `expected.json` must cite a dated contract amendment in the commit message.

`generate_expected.py` is the thin entrypoint for the shared backend oracle implementation; run it with `cd backend && uv run python ../docs/contracts/fixtures/value-fidelity/generate_expected.py` to deliberately regenerate `expected.json` by uploading both CSVs through the HTTP endpoint, running the ingestion worker, reading all three measurement layers, and calling both public run APIs against the explicitly selected test database.
