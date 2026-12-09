# Releases on alpha

This guide gives details for [deploy-production.md](deploy-production.md) (g).
Letters such as (f) and (i) refer to sections of that document. The table in (g)
lists the release kinds.

## Routine deploy

```bash
scripts/ops/alpha-deploy.sh sha-<short>
```

The following steps describe what `alpha-deploy.sh` does on the Mac, in order.

1. Read the backend container's tag on the box and the tag in `.env.prod`.

After a deploy finishes, both tags match and that tag is the previous tag.
The script stops at this step if another command holds the deploy lock on the box.
It also stops if the two tags differ and the target tag is a third one.
See "Two tags on the box" below.

2. Copy this checkout's `deploy.sh`, `deploy-lock.sh`, `stale-images.sh`, and
   `detached.sh` to a staging directory under `.alpha-deploy/`.

The box uses the staged files to classify, deploy and roll back. An old tag
cannot bring its own old `deploy.sh`.

3. Check the release kind and previous image digests.

The script stages the target commit's Compose files in the same staging directory.
It then asks the box for the release kind. For a different tag in the deploy log,
the script uses the recorded digests to classify and deploy that tag.

The script stops at this step for `rebuild` or `behind`. It also stops for
`migration` if the operator omits `--allow-migration`. In these cases the
script leaves the stack, tag and deploy files on the box as they are.

The script then asks the box for the previous tag's registry image digests
(`repo@sha256:...`). It stops if any previous image is missing from the box
or if the box did not pull that image from a registry.

4. Send the deploy files of the tag's commit to the staging directory.

The script takes the archive from Git and excludes `.env.prod`.

5. Run `deploy.sh` detached from ssh.

On the box, `deploy.sh` takes the deploy lock. It installs the staged files
and sets `IMAGE_TAG` in `.env.prod`. It then compares the image's migration
head with the database's revision. If the operator approved a `code-only`
deploy and the revisions differ, the script refuses before stopping anything.
The new files and tag are then in place, and the old containers are still
running. The deploy goes back as described in "After a failure".

The log is `~/alpha-deploy-<time>-<process id>-forward.log`.

6. Restart Compose nginx under the lock if an nginx file differs between the commits.

The `deploy.sh` script does this restart.

7. Check the deployment from the Mac.

The script waits until `/` answers 200 and `/api/auth/me` answers 401. It then
runs the smoke check `python -m app.db.alpha_smoke` from the Mac against
`https://alpha.fermplot.com`.

8. Append one line to `~/.config/fermplot/alpha-deploys.log`.

The line records the time, the previous tag and image digests (`from=`, `from_images=`),
and the new tag and image digests (`to=`, `to_images=`). It also records the release
kind, the smoke result and whether the deploy rolled back. The value `to_images=none`
means the box did not give the new tag's digests.

After a deploy that changes the evaluator or resolver version, the worker starts
recomputing stale demo results. Check automatic recompute progress with
[`--demo-readiness`](empty-database-bootstrap.md#recompute-and-refresh-the-demo).
The deploy smoke check can pass while those jobs are still running.

### Stale pilot plan

The smoke check asks `/api/catalogue-status` whether the active pilot plan is current.
An active plan is stale if a release changes its approved catalog rows or if the
registration has no approved row digest. Refresh jobs and previews refuse under a stale
plan. System recompute reports `pilot_plan_stale` when it has work waiting for a current
plan.

When this is the only failed check, `alpha-deploy.sh` keeps the new tag. It logs
`smoke=stale-plan rolled_back=no` and exits with an error that names the reactivation
steps. A rollback would leave the plan stale because the previous tag runs on the
same catalog. Follow "Pilot plan and rate results" in
[empty-database-bootstrap.md](empty-database-bootstrap.md) against the live stack.
Use `--env-file .env.prod` in place of `.env.next`. Then run the smoke check
again.

A deploy with no active plan does not fail this check. After a rollback, the last
message also names the steps if the previous tag reports a stale plan.

### After a failure

This applies when one of the steps 4 to 7 fails. The `alpha-deploy.sh` script
asks the box for the previous tag's release kind. The box uses the recorded
digests and the database as it is at that moment.

- If the kind is `code-only`, the script copies back the previous commit's
  deploy files. It sets the previous tag and points it at the digests from
  step 3. It deploys that tag without a pull and runs the smoke check again.
  The rollback also requires `code-only` under the lock. The same build starts
  again. The script exits with an error in all cases.

  The last message says whether the previous tag is live and passes the smoke check.
- If the release is `migration` and the previous tag is `behind`, the database
  has already changed during migration. The previous code cannot run on it, so no
  rollback runs. The `alpha-deploy.sh` script prints the command to continue
  the migration. It also prints the box dry run and the Mac command to undo
  the migration after Sophie's approval.
- In all other cases, no rollback runs. The `alpha-deploy.sh` script prints the
  rollback command to use when the box answers again. It prints no undo commands.
  Do not run `undo-migration.sh` after a failed `code-only` release.

With no registry login, a rollback to a private package digest from the deploy log
requires that exact image on the host.

When the backend of the new image starts, the entrypoint runs
`python -m app.db.seeds.runner metrics`. The seed inserts missing metrics and leaves
existing rows as they are. Rows from the seed persist when the previous tag goes live
again. An edit to a metric that the seed already inserted takes an Alembic revision.

The smoke check runs once. A release that fails it one time goes back, even if a
second run would pass.

### A dropped ssh session

If the ssh session drops, `deploy.sh` continues on the box. The `alpha-deploy.sh`
script waits 30 minutes for its exit status. If `deploy.sh` is still running
after that time, `alpha-deploy.sh` does not roll back. The old writers must not
start while a migration runs. The script logs `smoke=still-running`, prints the
command that follows the log on the box and exits with an error.

When `deploy.sh` ends, run the same `alpha-deploy.sh` command again. The script
finds the deployed tag and runs the smoke check. It reads the previous tag, its
digests and the release kind from the last log line (`smoke=still-running`).
If the smoke check fails, the script follows "After a failure".

### Two tags on the box

A deploy that stops before starting its containers leaves two tags on the box.
The backend container runs the previous tag. The file `.env.prod` names the tag
of the deploy. The `alpha-deploy.sh` script then deploys only one of those two tags.

- The tag in `.env.prod` finishes that deploy. The previous tag is the container's
  tag.
- The container's tag returns the deploy to the tag that is running.

For a third tag, `alpha-deploy.sh` prints the two tags and changes nothing.
Deploy one of the two first.

### Locks and the host vhost

Only one `alpha-deploy.sh` runs at a time on the Mac. Each invocation holds the
directory `~/.config/fermplot/alpha-deploy.lock`. If an invocation died and left
the directory, remove it.

Only one of `deploy.sh`, `undo-migration.sh`, `alpha-slot.sh swap`,
`alpha-slot.sh rollback` and `alpha-slot.sh finish` runs at a time on the box.
Each invocation holds the directory `.deploy.lock` in the deploy directory.
The `pid` file in that directory records the process number and start time.

The `swap` and `rollback` commands take the lock before stopping the live stack.
They hold it for the `deploy.sh` invocation they start. The `finish` command
takes the lock before checking health or deleting files. The `alpha-slot.sh up`
command takes the lock through `deploy.sh`. A deploy from the Mac stages files
separately. It replaces the live files only while `deploy.sh` holds the lock.

If a process finds that another process holds the lock, it changes nothing.
The message names the process that holds the lock and the command to remove it.
An invocation can take over when no process has that number and start time.
It publishes its own lock directory with the PID file already inside.
Concurrent attempts therefore cannot overwrite the new holder's record.

Each invocation of `deploy.sh` deploys one tag. It reads `IMAGE_TAG` once at
startup.

If the merge changed `docker/nginx/app-vhost.example.conf`, `alpha-deploy.sh`
reports the change. Reinstall the host vhost with the commands in (f) "Host vhost".
The deploy updates only the deploy directory. The host nginx serves the old
server block from `/etc/nginx` until you reinstall it and reload nginx.

## Migration release

For the scientific-data release from the frozen baseline, use the explicit
[2026-09-05 rehearsal and maintenance procedure](scientific-data-rollout-20260905.md)
before the ordinary flow below. Workbench changes also use the current
[drained maintenance and storage procedure](scientific-workbench-rollout.md).

While old row versions remain, a whole-table `UPDATE` can use almost twice
the affected table and index size, plus WAL and any new-column growth.
Reserve and measure that peak on a restored populated copy. The `max_wal_size`
setting targets checkpoint behavior and does not set a hard ceiling.

For a reviewed gp3 expansion, confirm the volume and device with `lsblk -f`
and `findmnt /srv/fermplot`. Run
`aws ec2 modify-volume --volume-id VOLUME_ID --size SIZE_GIB`. Wait for the
modification to reach `optimizing` or `completed`.

For an ext4 filesystem on the whole device, run `sudo resize2fs /dev/nvme1n1`.
If `lsblk` shows partition 1, run `sudo growpart /dev/nvme1n1 1` and then
`sudo resize2fs /dev/nvme1n1p1` instead. Substitute the verified device and
partition, then check `df -h /srv/fermplot`. You cannot reverse volume growth
in place.

Migration history is append-only from the frozen baseline `pre_user_20260827_01`
(`docs/pre-v0-1-migration-policy.md`). A release that carries a new Alembic
revision is a `migration` release. Complete these steps before deploying it.

1. Get Sophie's approval.

2. Read the revision for operations that lock `measurements` for a long time.

A plain `CREATE INDEX` on a populated `measurements` blocks writes for minutes.
Build such indexes with `postgresql_concurrently=True` inside
`op.get_context().autocommit_block()`.

Use a unique suffix for each S3 dump. The script never overwrites the nightly key.
The database copy below is on the same volume as the database.

3. When the data must survive the loss of the box, take an S3 dump on the deploy host.

   ```bash
   sudo /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh --suffix pre-0157
   ```

Then deploy from the Mac.

```bash
scripts/ops/alpha-deploy.sh --allow-migration sha-<short>
```

The following steps describe what `deploy.sh` does for a migration.

1. Refuse the deploy if free space in `/srv/fermplot` is less than 1.5 times the database size.

In that case the script stops no services. The copy is as large as the database.

2. Stop the writers (`backend` and `worker`).

The script also removes the service containers that the release dropped from
the Compose files.

3. End the sessions that are still connected to the database.

The script prints the sessions. With the writers stopped, each such session is
a backup, a probe or an operator command. Each can run again. The copy cannot
start while one is open.

4. Copy the database inside PostgreSQL to `fermplot_premigration_<UTC time>`.

The copy's note records the previous tag, the revision before, the revision
after and `state=pending`. The copy takes about 15 s per GB of database.

5. Drop older copies.

The box keeps only the newest copy.

6. Wait up to about 60 s for the `db` container to report `healthy`.

While the copy runs, new database connections wait. The health check can fail,
and Docker can mark `db` unhealthy. The migration container does not start
while `db` is unhealthy. If `db` does not report healthy in time,
`deploy.sh` stops. The writers stay stopped, the database stays at its previous
revision and the copy stays `state=pending`.

The previous tag can go back without an undo. A rerun takes a new copy.

7. Run the migration once.

The script then checks the revision, sets the note to `state=migrated` and
starts the stack.

A migration can stop partway, with the database at a revision between the two.
The copy then stays `state=pending` and is the only copy from before the migration.
To continue, run the same `alpha-deploy.sh` command again or deploy a newer
release that repairs the migration. In either case `deploy.sh` keeps the
`pending` copy. A new copy would hold a half-migrated database. The script sets
the revision after in the note to the head of the release that continues.

The `deploy.sh` script keeps a `pending` copy only while the database is between
the two revisions in the note. An invocation can also stop after the migration
reaches its revision and before the script changes the note. The database is then
at the revision after in the note, and the migration is complete. The next
`deploy.sh` invocation sets that note to `state=migrated`. A later migration
release discards that copy and takes a new one.

After the deploy, confirm the migration revision.

```bash
ssh fermplot-alpha 'docker exec fermplot-db psql -U fermplot -d fermplot -Atc "select version_num from alembic_version"'
```

The frozen baseline is the schema that `beta.fermplot.com` ran on 2026-08-27.
Never edit `alembic_version` by hand. At startup, the deployed image refuses a
database at a revision it does not know.

## Undo a migration

The undo puts the copy back in place of the migrated database. It starts the tag
that ran before the migration. Use it soon after a migration release. It has
these limits.

- The copy omits every write to the database after the copy. The undo keeps the
  migrated database as `fermplot_failed_<UTC time>` so you can read those rows later.
- The copy holds only the database. Files that the release wrote in
  `/srv/fermplot/storage` stay.
- Results that fermPlot computes after the copy lose their retained inputs.
  Use the kept database only to read rows. Do not use it to replay results.
- The box keeps one copy. The next migration release replaces it.

```bash
# box: print what the undo will do, and change nothing
ssh fermplot-alpha 'cd /srv/fermplot/deploy && ./scripts/ops/undo-migration.sh'
```

After Sophie's approval, run this from the checkout on the Mac. Use the exact
`sha-<previous>` that the box prints.

```bash
scripts/ops/alpha-deploy.sh --undo --allow-migration sha-<previous>
```

The Mac command requires `--allow-migration` and refuses a tag that differs from
the copy's note. It stages that commit's Compose files and a commit marker on the
box, then runs the undo detached. The box takes the deploy lock before checking
the copy again.

The `undo-migration.sh` script refuses in these cases and changes nothing.

- There is no copy, or the copy does not record the tag that ran.
- The database is at the revision that the copy holds.
- The copy is `state=migrated` and the database is not at the revision in the
  copy's note. The copy then comes from an earlier migration than the newest one.
  It does not hold what later releases wrote.
- The copy is `state=pending` and the database is at the revision after in the note.
  The `deploy.sh` script stopped after the migration. First run
  `./scripts/ops/deploy.sh` on the box to mark the copy `state=migrated`.
  Then run the undo.
- With `--yes`, the script also checks the deploy lock, staged Compose files
  and commit marker. It refuses if another invocation holds the lock or either
  file is missing. It also refuses if the marker does not name the commit in
  the copy's tag.

The box stops the writers and renames the two databases in one transaction.
It sets `IMAGE_TAG` in `.env.prod` to the copy's tag. It starts the stack with
the staged Compose files and requires a code-only deploy against the restored
database. It then installs that commit's deploy files, restarts nginx and checks
`/` and `/api/auth/me`.

After the HTTP checks pass, the worker must be running with zero restarts.
Its status, restart count and start time must stay the same over 30 seconds.
The undo keeps the newest `fermplot_failed_<UTC time>` database and prints the
command that drops it. The Mac runs the smoke check after the box checks pass.
When there is no copy, restore from a backup (i).

If the undo stops after it renames the databases, the copy is already in place.
Do not run the undo again. Read the last message in the newest
`~/alpha-deploy-*-undo.log` on the box. If the restored tag did not classify
as `code-only`, ask Sophie before doing anything else. If the log prints a
`deploy.sh` command, set `IMAGE_TAG` in `.env.prod` to the tag it names, then
run that command. It uses that tag's staged Compose files and requires a
code-only deploy.
