# Value-fidelity oracle

`timestamped.csv` pins offset-aware and declared-zone timestamps across the 2025 America/Los_Angeles fall-back day, missing cells, non-numeric `nan` text, source-number spellings, and Fahrenheit conversion. It holds no repeated instant: one metric column at one instant twice is now a parse-time rejection (`docs/contracts/source-interpretation.md`, "Duplicate timestamp amendment (2026-09-04)").

`relative.csv` pins a `Time (h)` upload carrying a subset of the same source-number spellings and Fahrenheit values, plus the duplicate case: its third data row reports `0.5` again, right after the first, with different OD 600 and Glucose values (a time earlier than the one above it would refuse the file, "Plain CSV reading" in `docs/contracts/source-interpretation.md`), so both rows persist as `suspect` with a `duplicate_timestamp` warn flag, the run-data response reports the count, and the read paths return the pair in source row order (`docs/contracts/source-interpretation.md`, "Duplicate relative order amendment (2026-10-11)").

`expected.json` pins the observed raw, normalized, curated, run-data, and comparison representations for both files. The fixture seeds Fahrenheit as the exact ratios 5/9 and -160/9, so converted values are compared with binary64 identity. Current deviations remain visible: timezone and origin behavior remain owned by #632 and #633. A commit that changes `expected.json` names, in its message, the contract section that requires the new values. Its comparison block pins each series' `frame` and `anchor_event_type` under "Comparison series frame amendment (2026-09-04)" in `docs/contracts/source-interpretation.md`, which is the amendment that authorizes those expectations.

`generate_expected.py` is the thin entrypoint for the shared backend oracle implementation. It deliberately regenerates `expected.json` by uploading both CSVs through the HTTP endpoint, running the ingestion worker, reading all three measurement layers, and calling both public run APIs. It refuses unless `TEST_DATABASE_URL` and `TEST_MIGRATION_DATABASE_URL` both name the same disposable test database, and it holds that database's ownership lock while it runs. From the repository root, with `<name>` a disposable database such as `fermplot_test_value_fidelity`:

```sh
cd backend
export TEST_DATABASE_URL=postgresql+psycopg://fermplot:fermplot@localhost:5532/<name>
export TEST_MIGRATION_DATABASE_URL="$TEST_DATABASE_URL"
uv run python -m app.db.test_database run --reset -- sh -c 'uv run alembic upgrade head && uv run python ../docs/contracts/fixtures/value-fidelity/generate_expected.py'
```
