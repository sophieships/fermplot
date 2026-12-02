# Backend test coverage, 2026-12-01

Statement and branch coverage of the backend package `app` by the backend test suite, in
one run of `make coverage`. The frontend has no coverage measurement here.

Measured at `16bc4a918` (main) on a 12-core arm64 Mac laptop: macOS, Python 3.13.11 and
PostgreSQL 16.16 in the compose test server. Other work ran on the same machine during the
run, so the times are high. The coverage figures do not depend on load.

## Method

From the repository root, with the compose `db` service up:

    make coverage

The target erases earlier data, then runs two pytest sessions with `--cov=app`, appending
to one data file:

- the unit set, `-m "not integration and not performance"`;
- the integration set against the checkout's guarded test database, with
  `--cov-report=term-missing --cov-report=html`.

It ends with the scientific regression report's `verify` step.

## Result

| Session | Passed | Skipped | Expected failures | Time |
|---|---|---|---|---|
| Unit | 6,698 | 0 | 2 | 1,470.63 s |
| Integration | 3,885 | 3 | 1 | 847.46 s |

`make coverage` exited 0 after 2,353 s (39 min 13 s) of wall time. The verify step checked
23 complete scientific cases.

| Statements | Missed | Branches | Partial branches | Coverage |
|---|---|---|---|---|
| 47,968 | 2,078 | 11,330 | 1,167 | 94% |

The report lists 540 modules; 22 of them are under 80%. Among modules of 150 statements or
more, the lowest are database operator tools:

| Module | Statements | Missed | Coverage |
|---|---|---|---|
| `app/db/retained_restore.py` | 174 | 78 | 50% |
| `app/db/adapt_demo_studies.py` | 451 | 166 | 62% |
| `app/db/retained_linux.py` | 249 | 67 | 70% |
| `app/db/operator_database.py` | 195 | 50 | 73% |
