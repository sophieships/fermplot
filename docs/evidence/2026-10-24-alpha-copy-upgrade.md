# Alembic upgrade of a copy of alpha, 2026-10-24

The self-hosted runner host, PostgreSQL 16 on port 5532, load average 50 to 59 during the run. The
revisions run are those of the slice branch that merged as PR #1485.
Source: `pg_dump -Fc -Z1` of alpha, 964 MB, streamed through the laptop at 07:19Z.
Restore: `pg_restore -j 2 --no-owner --no-acl --exit-on-error` into `alpha_copy_20261024`,
07:25:30Z to 07:33:27Z, 11 GB on disk. Alpha's Alembic head was
`interp_options_20261015_01`, one revision behind the slice base.

| step | revision | wall time |
|---|---|---|
| base | `interp_options_20261015_01` to `run_duration_20261022_01` | 3.01 s |
| slice | `run_duration_20261022_01` to `run_slice_20261023_01` | 5.97 s |

After the upgrade:

- `alembic_version` = `run_slice_20261023_01`.
- Row counts equal in all 98 non-partition tables before and after. `measurements`
  4,750,286; `runs` 541.
- `chk_runs_status`, `chk_measurements_value_condition` and
  `chk_measurements_value_condition_numeric` all validated.
- `measurements.value_condition`: `finite` 4,750,286, nothing else. Alpha's curated layer
  holds no non-finite value, so the backfill inferred nothing beyond `finite`.
- `runs.status`: `completed` 541.

The copy database and the dump were dropped afterwards.
