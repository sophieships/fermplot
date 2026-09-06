# Retained storage capacity and allowances

`make retained-storage` configures the measured admission that
`docs/contracts/retained-scientific-inputs.md` requires before any retained scalar
write: the singleton volume floor in `retained_storage_capacity` and one workspace's
allowance in `scientific_storage_budgets`. It is a private operator command. It needs
`MIGRATION_DATABASE_URL` and an absolute `UPLOAD_STORAGE_DIR`, never defaults to the
application database, and seeds nothing on its own. A synthetic fixture measurement
proves the software; it is not a production capacity decision.

## Measure

```sh
make retained-storage STORAGE_ARGS='--workspace WORKSPACE_UUID --output /private/retained-new'
```

Read-only measurement is the default. It runs in a read-only repeatable-read snapshot
and publishes a new private directory only after the whole observation succeeds:

- `measurement.json` — platform and kernel, canonical root, `st_dev`, filesystem and
  available bytes, database identity and schema revision, the existing capacity and
  budget rows or their absence, reservation sums with active remaining bytes separate
  from published and abandoned counts, blob/manifest/chunk/pin/upload totals for the
  volume and the workspace, other workspaces' allowances, and bytes under the chunk
  tree that no blob row claims.
- `plan-template.json` — the plan pre-filled with that state and its measurement
  digest. `minimum_free_bytes`, `retained_limit_bytes` and `rationale` are `null` until
  the operator fills them. All byte values are exact integers.

The command reports arithmetic, not policy:

- volume headroom for new reservations = available bytes − floor − outstanding reserve;
- workspace committed = accounted blob bytes + active scalar reserve;
- the allowance must be at least the committed bytes and its additional allowance must
  fit the measured headroom. Other allowances are reported for review; nothing shares
  the volume automatically.

If the database or backups live on the retained filesystem, their peak and growth
belong in the chosen floor. Used bytes are already excluded from available bytes and
must not be subtracted again.

## Apply

```sh
make retained-storage STORAGE_ARGS='--workspace WORKSPACE_UUID --apply /private/plan.json --expected-digest PLAN_DIGEST --actor "Operator name" --reason "Reviewed measurement"'
```

Apply takes the whole-volume file exclusion before any database work, then locks the
capacity and budget rows and re-reads the reservation and blob sums. It refuses when the
plan digest, database, canonical root, device or any reviewed sum differs, when the
current available bytes no longer support the reviewed floor and allowance, or when an
allowance falls below the workspace's committed bytes. It never shrinks a reviewed value,
releases or relabels a reservation, or changes an established device: a moved volume is
bound only through the fresh-target restore path.

First configuration inserts the capacity row with the measured device and the exact
outstanding reserve, and the budget row with the exact ledger sums; for an ordinary first
deployment those sums are proven zero. Existing rows on the same device take the new floor,
allowance and measurement digest. Two strict audit events (`retained_storage`, target
`capacity:1` globally and `budget:<workspace>` in the workspace) are staged last and commit
with the rows. Re-running an applied plan reports the committed result without writing.
