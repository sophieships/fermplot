# Migration release on alpha

Section letters such as (g) and (i) are sections of
[deploy-production.md](deploy-production.md).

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
a `migration` release (g). Before that deploy:

1. Get Sophie's go.
2. Read the revision for anything that locks `measurements` for long: a plain
   `CREATE INDEX` on a populated `measurements` blocks writes for minutes. Build such indexes
   with `postgresql_concurrently=True` inside `op.get_context().autocommit_block()`.
3. Take a backup (i) when the data must survive the loss of the box. The copy below is on
   the same volume as the database.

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
   and `state=pending`. A copy of about 1 GB takes a few seconds.
5. It drops older copies. The box keeps only the newest copy.
6. It migrates one time, checks the revision, sets the note to `state=migrated` and
   starts the stack.

If the migration stops partway, run the same `alpha-deploy.sh` command again.
`deploy.sh` finds the copy with `state=pending` for this release, keeps it and does not
take a new one, because a new copy would hold a half-migrated database.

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
- The box keeps one copy. The next migration release replaces it.

```bash
# box: print what the undo will do, and change nothing
ssh fermplot-alpha 'cd /srv/fermplot/deploy && ./scripts/ops/undo-migration.sh'
# box: do it
ssh fermplot-alpha 'cd /srv/fermplot/deploy && ./scripts/ops/undo-migration.sh --yes'
# Mac: put the deploy files of the previous tag back and run the smoke check
scripts/ops/alpha-deploy.sh sha-<previous>
```

`undo-migration.sh` refuses, with nothing changed, when there is no copy, or when the
database is at the revision that the copy holds. With `--yes` it stops the writers,
renames the two databases in one transaction, sets `IMAGE_TAG` to the tag in the copy's
note and starts the stack without a migration. It keeps only the newest
`fermplot_failed_<UTC time>` database and prints the command that drops it. When there
is no copy, the way back is a restore from a backup (i).
