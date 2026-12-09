# Constructed fed-batch pilot

This is a synthetic 30-hour, 5 L vessel case for *E. coli* L-threonine accounting.
The model tracks glucose, xylose, biomass, threonine, acetate, and ammonia. Net
oxygen uptake and carbon dioxide release close the electron and carbon accounts.
The load cell follows solution delivery, gas exchange, evaporation, and withdrawals.

Run the writer from `backend`. It uses the standard library and the repository's
XLSX serializer.

```sh
uv run --no-sync python -m tests.pilot_fedbatch.writer /tmp/pilot-fedbatch
```

Use `--variant samples_counted_twice`, `--variant load_cell_gap`, or
`--variant load_cell_gap_status` for the three implemented faults. Use `--campaign`
to write eight separate runs with five-minute exports.

Both load-cell gap variants store 1,650 finite broth-mass readings. The blank gap
stores no unavailable readings, and the `BAD` gap stores 151. The balance refuses
with `bracket_too_wide` in both cases.

- `case.toml` declares the clock, streams, composition, events, rate fits, samples,
  resolutions, and campaign perturbations.
- The test generates `files/controller.csv` in a temporary directory because
  its one-minute rows exceed the 20,000-byte file cap. The test verifies its SHA-256
  against `case.toml`. The vessel column and the sample-code prefix share the label R1.
- `files/offline.xlsx` holds draw times and HPLC and biomass readings on `Samples`.
  `Harvest` holds the floor-scale net harvest weight after the last analytical draw.
- `files/cedex.txt` is a Cedex Bio HT result export. It joins on sample code and
  reports ammonium in mM and fed-phase glucose as a left-censored value in g/L.
- `truth.toml` gives the forward results. `tolerances.toml` gives the limits for
  comparisons to values derived from the files and to the forward results.
- `variants/` lists the edits, expected outcomes, and accounting PRs for each fault.

The controller and assays read the broth before withdrawals at the same instant.
Use the 22-hour assay and the declared whole-broth volume for the partial harvest.
Add the last sample mass to the net floor-scale weight when comparing against the
final pre-withdrawal load-cell reading.

Productivity A and production-phase productivity add the product in the vessel at the
final reading and the product in the partial harvest. They subtract the opening or
induction inventory. They express the result per final pre-harvest volume-hour. C uses
net formation per integrated volume.

The rate fits include observations at both window endpoints. The growth fit uses
withdrawal-corrected log biomass amounts. qP and qS use cumulative formation and
consumption against integrated DCW amounts.

Sample share is total analytical volume over final pre-harvest volume. Yield and closure inventories include withdrawals in
the half-open interval. Production-phase yield and qS use glucose. Carbon yields
express formed biomass carbon over consumed sugar carbon. The closure curves start
at the second assay. The three gas knots use whole-vessel molar rates.

Saved-profile preview supports the controller layout. The workbook goes through
the assay upload with an inline samples profile because preview refuses that target.
The samples profile reads draw time and assays. The harness posts sample volumes
through the sample route because the profile has no volume or withdrawal-kind
role yet. It posts the events through the run event route. The balance tests use the
stored density assays to build the density series, since the volume declaration
currently reads density series from measurement channels.
