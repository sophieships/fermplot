# Releases on alpha

This document is the detail of [deploy-production.md](deploy-production.md) (g). Section
letters such as (f) and (i) are sections of that document. The release kinds are in the
table in (g).

## Routine deploy

```bash
scripts/ops/alpha-deploy.sh sha-<short>
```

`alpha-deploy.sh` runs on the Mac and does these steps in order:

1. It reads the tag that the backend container on the box runs and the tag in
   `.env.prod`. The two are the same after a deploy that finished, and that tag is the
   previous tag. It stops here when another command holds the deploy lock on the box.
   It also stops here when the two tags differ and the tag to deploy is a third one.
   See "Two tags on the box" below.
2. It copies `deploy.sh`, `deploy-lock.sh`, `stale-images.sh`, and `detached.sh` of this
   checkout to a staging directory under `.alpha-deploy/`. The box classifies, deploys and goes back
   with these files, not with the files of the tag. Thus an old tag cannot bring an old
   `deploy.sh`.
3. It stages the Compose files of the target commit in the same staging directory and asks
   the box for the kind of the release. When deploying a different tag recorded
   in the log, it classifies and deploys the recorded digests. It stops here, with the
   stack, the tag and the deploy files on the box unchanged, when the kind is `rebuild`
   or `behind`, or when the kind is `migration` and `--allow-migration` is not given. Then it asks the
   box for the registry digests (`repo@sha256:...`) of the previous tag's images. It
   stops here when an image of the previous tag is not on the box or was not pulled from
   a registry.
4. It sends the deploy files of the tag's commit to the staging directory. The archive
   comes from git and excludes `.env.prod`.
5. It runs `deploy.sh` detached from ssh. On the box, `deploy.sh` takes the deploy lock,
   installs the staged files, sets `IMAGE_TAG` in `.env.prod`, then compares the image's
   migration head with the database's revision. A deploy approved as `code-only` refuses
   when they differ, before stopping anything. The new files and tag are then in place
   with the old containers still running, and the deploy goes back ("After a failure").
   The log is
   `~/alpha-deploy-<time>-<process id>-forward.log`.
6. `deploy.sh` restarts the compose nginx under the lock when an nginx file differs
   between the two commits.
7. It waits until `/` answers 200 and `/api/auth/me` answers 401, then runs the smoke
   check `python -m app.db.alpha_smoke` from the Mac against `https://alpha.fermplot.com`.
8. It adds one line to `~/.config/fermplot/alpha-deploys.log`: the time, the tag and the
   image digests before (`from=`, `from_images=`), the tag and the image digests after
   (`to=`, `to_images=`), the kind, the smoke result and whether it went back.
   `to_images=none` means the box did not give the digests of the new tag.

After a deploy that changes the evaluator or resolver version, the worker starts
recomputing stale demo results. Check automatic recompute progress with
[`--demo-readiness`](empty-database-bootstrap.md#recompute-and-refresh-the-demo).
The deploy smoke check can pass while those jobs are still running.

### Stale pilot plan

The smoke check asks `/api/catalogue-status` whether the active pilot plan is current.
An active plan is stale if a release changes its approved catalogue rows or if the
registration has no approved row digest. Refresh jobs and previews refuse under a stale
plan. System recompute reports `pilot_plan_stale` when it has work waiting for a current
plan.

When this is the only failed check, `alpha-deploy.sh` keeps the new tag, logs
`smoke=stale-plan rolled_back=no` and exits with an error that names the re-activation
steps. Going back would not help: the previous tag runs on the same catalogue. Run the
steps in [empty-database-bootstrap.md](empty-database-bootstrap.md) "Pilot plan and rate
results" against the live stack, with `--env-file .env.prod` in place of `.env.next`,
then run the smoke check again. A deploy with no active plan does not fail this check.
After a way back, the last message also names the steps when the previous tag reports a
stale plan.

### After a failure

When one of the steps 4 to 7 fails, `alpha-deploy.sh` asks the box for the kind of the
previous tag using the recorded digests and the database as it is at that moment.

- If the kind is `code-only`, it copies the previous commit's deploy files back, sets the
  previous tag, points that tag at the digests from step 3, deploys it without a pull and
  runs the smoke check again. The return deploy also requires `code-only` under the lock.
  Thus the build that ran before starts again. It exits with
  an error in all cases. The last message says if the previous tag is live and passes.
- If the release is a `migration` release and the previous tag is `behind`, the database
  is already migrated, and the previous code cannot run on it. Nothing goes back.
  `alpha-deploy.sh` prints the command that continues the migration, the box dry run
  and the Mac command that undoes it after Sophie's go.
- In all other cases nothing goes back, and `alpha-deploy.sh` prints the command that
  goes back when the box answers again. It does not print the undo commands. Do not run
  `undo-migration.sh` after a failed `code-only` release.

With no registry login, a rollback to a private package digest from the deploy log
requires that exact image to be on the host.

When the backend of the new image starts, the entrypoint runs
`python -m app.db.seeds.runner metrics`. The seed inserts missing metrics and leaves
existing rows as they are. Seeded rows persist when the previous tag goes live again.
An edit to an existing seeded metric takes an Alembic revision.

The smoke check runs once. A release that fails it one time goes back, also when a
second run would pass.

### A dropped ssh session

If the ssh session drops, `deploy.sh` continues on the box, and `alpha-deploy.sh` waits
30 minutes for its exit status. If `deploy.sh` is still running after that time,
`alpha-deploy.sh` does not go back: the old writers must not start while a migration
runs. It logs `smoke=still-running`, prints the command that follows the log on the box
and exits with an error. When `deploy.sh` ends, run the same `alpha-deploy.sh` command
again. It finds the tag deployed and runs the smoke check. It reads the previous tag,
its digests and the kind from the `smoke=still-running` line, the last line of the log. Thus a failure
of the smoke check takes the same way back as in "After a failure".

### Two tags on the box

A deploy that stopped before it started its containers leaves two tags on the box: the
backend container runs the tag from before, and `.env.prod` names the tag of the deploy.
`alpha-deploy.sh` then deploys only one of these two tags:

- The tag in `.env.prod` finishes that deploy. The previous tag is the tag of the
  container.
- The tag of the container goes back to the tag that runs.

For a third tag `alpha-deploy.sh` prints the two tags and changes nothing. Deploy one of
the two first.

### Locks and the host vhost

Only one `alpha-deploy.sh` runs at a time on the Mac. A run holds the directory
`~/.config/fermplot/alpha-deploy.lock`. If a run died and left the directory, remove it.

Only one of `deploy.sh`, `undo-migration.sh`, `alpha-slot.sh swap`,
`alpha-slot.sh rollback` and `alpha-slot.sh finish` runs at a time on the box. A run holds the directory
`.deploy.lock` in the deploy directory. The file `pid` in it has the process number of
the run and the start time of that process. `swap` and `rollback` take the lock before
they stop the live stack and hold it for the `deploy.sh` that they run. `finish` takes
it before checking health or deleting files. `alpha-slot.sh up` takes the lock through
`deploy.sh`. A deploy from the Mac stages files separately and replaces the live files
only while `deploy.sh` holds the lock.

A run that finds the lock held changes nothing. Its message names the process that holds
the lock and the command that removes the lock. A run can take over when no process
has that number and start time. It publishes its own lock directory with the PID file
already inside, so concurrent attempts cannot overwrite the new holder's record.

One run of `deploy.sh` deploys one tag: it reads `IMAGE_TAG` one time, when it starts.

If the merge changed `docker/nginx/app-vhost.example.conf`, `alpha-deploy.sh` says so.
Reinstall the host vhost with the commands in (f) "Host vhost": the deploy updates only
the deploy directory, and the host nginx serves the old server block from `/etc/nginx`
until it is reinstalled and reloaded.

## Migration release

For the scientific-data release from the frozen baseline, use the explicit
[2026-09-05 rehearsal and maintenance procedure](scientific-data-rollout-20260905.md)
before the ordinary flow below. Workbench changes also use the current
[drained maintenance and storage procedure](scientific-workbench-rollout.md).

A whole-table `UPDATE` can approach twice the affected table+index size while old
row versions remain, plus WAL and any new-column growth. Reserve and measure that
peak on a restored populated copy; `max_wal_size` is a checkpoint target, not a hard
ceiling. For a reviewed gp3 expansion, confirm the volume and device with `lsblk -f`
and `findmnt /srv/fermplot`, run `aws ec2 modify-volume --volume-id VOLUME_ID --size SIZE_GIB`,
and wait for the modification to reach `optimizing` or `completed`. For an ext4
filesystem on the whole device, run `sudo resize2fs /dev/nvme1n1`; if `lsblk` shows
partition 1, run `sudo growpart /dev/nvme1n1 1` then
`sudo resize2fs /dev/nvme1n1p1` instead. Substitute the verified device and partition,
then check `df -h /srv/fermplot`. Volume growth cannot be reversed in place.

Migration history is append-only from the frozen baseline `pre_user_20260827_01`
(`docs/pre-v0-1-migration-policy.md`). A release that carries a new Alembic revision is
a `migration` release. Before that deploy:

1. Get Sophie's go.
2. Read the revision for anything that locks `measurements` for long: a plain
   `CREATE INDEX` on a populated `measurements` blocks writes for minutes. Build such indexes
   with `postgresql_concurrently=True` inside `op.get_context().autocommit_block()`.
3. When the data must survive the loss of the box, take an S3 dump on the deploy host.
   Use a unique suffix for each dump. The script never overwrites the nightly key.
   The database copy below is on the same volume as the database.

   ```bash
   sudo /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh --suffix pre-0157
   ```

Then deploy from the Mac:

```bash
scripts/ops/alpha-deploy.sh --allow-migration sha-<short>
```

`deploy.sh` does these steps for a migration:

1. It refuses, with nothing stopped, when the free space in `/srv/fermplot` is less than
   1.5 times the size of the database. The copy is as large as the database.
2. It stops the writers (`backend` and `worker`) and removes the containers of services
   that the release dropped from the compose files.
3. It ends the sessions that are still connected to the database and prints them. With
   the writers stopped, such a session is a backup, a probe or an operator command. Each
   of these can run again, and the copy cannot start while one is connected.
4. It copies the database inside PostgreSQL to `fermplot_premigration_<UTC time>`. The
   copy carries a note: the tag that ran before, the revision before, the revision after
   and `state=pending`. The copy takes about 15 s per GB of database.
5. It drops older copies. The box keeps only the newest copy.
6. It waits up to about 60 s until the `db` container reports `healthy`. While the copy
   runs, new connections to the database wait, so the health check can fail and Docker
   can mark `db` unhealthy. The migration container does not start while `db` is
   unhealthy. If `db` is not healthy in time, `deploy.sh` stops: the writers stay
   stopped, nothing is migrated and the copy stays `state=pending`. The database is
   still at the revision before, so the previous tag can go back without an undo, and a
   rerun takes a new copy.
7. It migrates one time, checks the revision, sets the note to `state=migrated`, and
   starts the stack.

A migration can stop partway, with the database at a revision between the two. The copy
then stays `state=pending`, and it is the only copy from before the migration. To
continue, run the same `alpha-deploy.sh` command again, or deploy a newer release that
repairs the migration. In the two cases `deploy.sh` keeps the `pending` copy and does
not take a new one, because a new copy would hold a half-migrated database. It sets the
revision after in the note to the head of the release that continues.

`deploy.sh` keeps a `pending` copy only while the database is between the two revisions
in the note. A run can also stop after the migration reached its revision and before
the note changed. The database is then at the revision after in the note, and the
migration is done. The next `deploy.sh` run sets that note to `state=migrated`. A later
migration release does not keep that copy: it takes a new one.

After the deploy, confirm the stamp:

```bash
ssh fermplot-alpha 'docker exec fermplot-db psql -U fermplot -d fermplot -Atc "select version_num from alembic_version"'
```

The frozen baseline is the schema `beta.fermplot.com` ran on 2026-08-27. Never edit
`alembic_version` by hand: a database stamped with a revision the deployed image does
not know is refused at startup.

## Undo a migration

The undo puts the copy back in place of the migrated database and starts the tag that
ran before the migration. It is for the time soon after a migration release. These are
its limits:

- Each write to the database after the copy is not in the copy. The undo keeps the
  migrated database as `fermplot_failed_<UTC time>`, so those rows can be read later.
- The copy holds the database only. Files that the release wrote in
  `/srv/fermplot/storage` stay.
- Results computed after the copy lose their retained inputs; the kept migrated database is for reading rows, not for replay.
- The box keeps one copy. The next migration release replaces it.

```bash
# box: print what the undo will do, and change nothing
ssh fermplot-alpha 'cd /srv/fermplot/deploy && ./scripts/ops/undo-migration.sh'
```

After Sophie's go, run this from the checkout on the Mac. Use the exact
`sha-<previous>` printed by the box.

```bash
scripts/ops/alpha-deploy.sh --undo --allow-migration sha-<previous>
```

The Mac command requires `--allow-migration` and refuses a tag that differs from the
copy's note. It stages that commit's Compose files and a commit marker on the box, then
runs the undo detached. The box takes the deploy lock before checking the copy again.

`undo-migration.sh` refuses, with nothing changed, in these cases:

- There is no copy, or the copy does not record the tag that ran.
- The database is at the revision that the copy holds.
- The copy is `state=migrated` and the database is not at the revision in the copy's
  note. The copy is then from an earlier migration than the newest one, and it does not
  hold what later releases wrote.
- The copy is `state=pending` and the database is at the revision after in the note. The
  `deploy.sh` run stopped after the migration. Run `./scripts/ops/deploy.sh` on the box
  first to mark the copy `state=migrated`. Then run the undo.
- With `--yes`, another run holds the deploy lock, either staged Compose file is missing,
  or the marker does not name the commit in the copy's tag.

The box stops the writers, renames the two databases in one transaction and sets
`IMAGE_TAG` in `.env.prod` to the copy's tag. It starts the stack with the staged Compose
files and requires a code-only deploy against the restored database. It then installs
that commit's deploy files, restarts nginx and checks `/` and `/api/auth/me`. After the
HTTP checks pass, the worker must be running with zero restarts. Its status, restart
count and start time must stay the same over 30 seconds. The undo keeps the newest
`fermplot_failed_<UTC time>` database and prints the command that drops it.
The Mac runs the smoke check after the box checks pass. When there is no copy, the way
back is a restore from a backup (i).

If the undo stops after it renames the databases, the copy is already in place. Do not
run the undo again. Read the last message in the newest `~/alpha-deploy-*-undo.log` on
the box. If the restored tag did not classify as `code-only`, ask Sophie before doing
anything else. If the log prints a `deploy.sh` command, set `IMAGE_TAG` in `.env.prod`
to the tag it names, then run that command. It uses that tag's staged Compose files and
requires a code-only deploy.
