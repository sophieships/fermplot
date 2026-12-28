# Rebuilding alpha in a slot

A release whose `DATA_GENERATION` (`backend/app/core/data_generation.py`) differs from the
generation in `/srv/fermplot/data-generation` cannot deploy in place. `deploy.sh` refuses
before it stops anything. Rebuild alpha in a slot, a second stack named `fermplot-next`.
It keeps its data in `/srv/fermplot/next/` and runs nginx on `127.0.0.1:8081`.

The slot has a quarter of the live stack's CPU weight and a 1 GB worker. When memory
runs out, the kernel selects the slot first. The live site keeps serving during the
rebuild. The swap stops it for about a minute.

On alpha (t4g.medium, arm64, 2 vCPU, 3.8 GB), the empty schema took 67 s. The 180-run
corpus load took 74 min. Experiments took 12 min. You can generate the corpus (step 6)
beforehand. The swap on 2026-12-09 took 72 s. The slot rehearsal on 2026-11-16 measured
the rollback at 40 to 43 s.

On the box, from `/srv/fermplot/deploy`:

```bash
fn() { docker compose --env-file .env.next -f docker-compose.base.yml -f docker-compose.prod.yml "$@"; }
```

`fn` reaches the slot. The live stack keeps `.env.prod` and `fp` ([deploy-production.md](deploy-production.md)).
Every tool on the Mac goes through the tunnel in step 3 with
`--base-url http://127.0.0.1:8081` and the placeholder
`DATABASE_URL='postgresql+psycopg://unused:unused@127.0.0.1:1/unused'`. The tools speak
only HTTP, but they import a module that refuses to load without `DATABASE_URL`.

## 1. Backups

Run the backup by hand with a fresh suffix and check that its heartbeat published
([deploy-production.md](deploy-production.md) (i)):

```bash
ssh fermplot-alpha 'sudo /srv/fermplot/deploy/scripts/ops/pg-backup-to-s3.sh --suffix pre-slot && sudo tail -5 /var/log/fermplot-backup.log'
```

The swap keeps the old data in `/srv/fermplot/prev/<timestamp>/` until step 11. The
live stack continues to accept writes while you build the slot. These writes stay in
the old data, outside the new release. Examples include access requests and sign-ups.

## 2. Prepare and start the slot

Sync the deploy directory first ([deploy-production.md](deploy-production.md) (d)(2)), then:

```bash
./scripts/ops/alpha-slot.sh prepare <IMAGE_TAG>
./scripts/ops/alpha-slot.sh up
```

`prepare` refuses while a `fermplot-next` container exists, while `next/` holds files,
and when free disk is under 1.5 times the live data. It writes `.env.next` from
`.env.prod` with the slot's project, container prefix, data root, port, image tag, CPU
weight, OOM score and worker memory limit. It adds the loopback origins of port 8081
and raises `RATE_LIMIT_WRITE` to `600/minute` for the bulk tools. It sets
`EMAIL_BACKEND=disabled`. It creates the data directories with their owners and
records the image's data generation in `next/data-generation`.

`up` runs `deploy.sh` against `.env.next`. The script migrates the empty database
and seeds the metric catalog ([metric-catalog.md](metric-catalog.md) does not apply).
It then waits for `/` and `/api/auth/me`.

## 3. Tunnel

On the Mac, in its own terminal, for steps 4 to 9:

```bash
ssh -N -L 8081:127.0.0.1:8081 fermplot-alpha
```

## 4. Administrator and demo account

The password comes from `~/.config/fermplot/alpha-login.json` over ssh's stdin, so it is
never on a command line or in the shell history on either side:

```bash
jq -r .password ~/.config/fermplot/alpha-login.json | ssh fermplot-alpha \
  'cd /srv/fermplot/deploy && docker compose --env-file .env.next -f docker-compose.base.yml -f docker-compose.prod.yml \
   exec -T -e BOOTSTRAP_ADMIN_EMAIL=sophie@fermplot.com backend sh -c \
   "IFS= read -r BOOTSTRAP_ADMIN_PASSWORD; export BOOTSTRAP_ADMIN_PASSWORD; exec python -m app.db.bootstrap_admin --workspace-slug alpha-studies --workspace-name \"Demo Lab\""'
ssh fermplot-alpha 'cd /srv/fermplot/deploy && docker compose --env-file .env.next -f docker-compose.base.yml -f docker-compose.prod.yml exec -T backend python -m app.db.ensure_demo_user'
```

The first prints the `alpha-studies` workspace id that step 5 needs.

## 5. Settings

**Canonical units.** The metric seed sets none, and without them the pilot plan does
not validate. Copy `docs/ops/canonical-unit-plan-20260905.json`,
`docs/ops/canonical-unit-plan-20261027.json` and
`docs/ops/canonical-unit-plan-20261127.json` to the deploy directory, then preview and
apply each, in that order:

```bash
for plan in canonical-unit-plan-20260905.json canonical-unit-plan-20261027.json \
  canonical-unit-plan-20261127.json; do
  docker cp "$plan" "$(fn ps -q backend)":/tmp/
  fn exec backend python -m app.db.adopt_canonical_units --plan "/tmp/$plan" --actor "Sophie"
  fn exec backend python -m app.db.adopt_canonical_units --plan "/tmp/$plan" --actor "Sophie" --apply
done
```

68 of the 69 metrics then have a canonical unit (`foam_proxy` has none).

If an upgraded catalog still has a canonical unit other than `mol/h` on `airflow_lpm`,
make a reviewed copy of `canonical-unit-plan-20261127.json`. Keep `units.airflow_lpm`
set to `mol/h` and set `replaces.airflow_lpm` to the current unit's exact symbol.
Preview and apply the reviewed plan with `--fill`.

**Retained storage.** Uploads, corpus loads and response work refuse with
`retained_capacity_unconfigured` until the capacity row exists. The plan for
`alpha-studies` creates it and the workspace's budget; a workspace approved later gets
`RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES` automatically
([deploy-production.md](deploy-production.md) (m)).

```bash
fn exec backend python -m app.db.retained_storage --workspace <WORKSPACE_UUID> --output /tmp/retained-measure
```

Fill `minimum_free_bytes`, `retained_limit_bytes` and `rationale` in
`/tmp/retained-measure/plan-template.json` ([retained-storage.md](retained-storage.md))
and save it as `/tmp/retained-plan.json`. The expected digest is the digest of the
parsed plan, not the file's sha256:

```bash
fn exec -T backend python -c 'from pathlib import Path; from app.services.retained_storage_operations import RetainedStoragePlan, document_digest; print(document_digest(RetainedStoragePlan.model_validate_json(Path("/tmp/retained-plan.json").read_text())))'
fn exec backend python -m app.db.retained_storage --workspace <WORKSPACE_UUID> \
  --apply /tmp/retained-plan.json --expected-digest <PLAN_DIGEST> \
  --actor "Sophie" --reason "Alpha prototype"
```

Once you apply the floor, you can never lower it. Each response attempt reserves the
size it calculates for its snapshot, up to 2 GiB. Two attempts run at once. If the
allowance or the space above the floor falls below what the attempts calculate,
fermPlot refuses the recompute with `storage_refused`. Alpha uses an 8 GiB floor and
an 8 GiB allowance.

**Pilot plan and rate results.** Previews and recomputes refuse with
`pilot_plan_inactive` until a reviewed plan is active ([pilot-catalogue.md](pilot-catalogue.md)).
The catalog digest binds the plan to the snapshot, so write the plan against this slot's snapshot:

```bash
fn exec backend python -m app.db.pilot_catalogue                       # snapshot and digest
docker cp pilot-plan.json "$(fn ps -q backend)":/tmp/
fn exec backend python -m app.db.pilot_catalogue --plan /tmp/pilot-plan.json             # validate
fn exec backend python -m app.db.pilot_catalogue --plan /tmp/pilot-plan.json --register --activate --actor "Sophie"
fn exec backend python -m app.db.rate_activation --actor "Sophie" --reviewer "Sophie"    # preview
fn exec backend python -m app.db.rate_activation --actor "Sophie" --reviewer "Sophie" --apply
```

Alpha's plan approves the metrics with a canonical unit, with pH and OD600 at
`absent_unit: adopt_canonical`. Include `NL/min 0°C 1 atm` as an approved source
unit for `airflow_lpm` so closure responses can read the demo corpus flow meter.

The active plan stays current while its approved catalog rows stay the same. A stale
plan blocks refresh jobs and previews until an operator registers and activates a plan
with the commands above. The `stale` flag in `/api/catalogue-status` reports withheld
observations with stale unit evidence. If the full catalog digest stays the same, register
and activate the same plan file. If the digest changed, review the new snapshot and
update the plan before registering it.

### Recompute and refresh the demo

When a release, catalog write or plan change makes demo results stale, the worker
recomputes eligible results in planned, active and completed experiments. Watch
`recompute` in `GET /api/catalogue-status`. It reports the generation, pending
experiments and cells, failed cells, and the reason if something blocks recomputation.
Completion snapshots, board figures and report editions keep their saved evidence.

The read-only demo readiness check reports recompute status, saved evidence and featured
response counts. It also reports the current productivity cells in g/(L·h) for each
demo experiment.

```bash
cd backend
uv run python -m app.db.alpha_smoke --base-url https://alpha.fermplot.com --demo-readiness
```

## 6. Corpus

Set `DEMO_AUTHOR_EMAIL` in `.env.prod` before preparing the slot. On the box, create
the `fermPlot demo data` scientist account and its private credentials file:

```bash
fn exec -T backend python -m app.db.ensure_demo_author --workspace alpha-studies \
  --credentials /tmp/demo-author.json
```

The corpus loader uses this account for its records and audit entries.

Generate on the Mac from the commit of the slot's image, and copy it into the slot's
corpus directory, which the slot mounts at `/corpus`:

```bash
cd backend
uv run python -m scripts.synth_data.generate --campaign alpha_studies --out generated-data/alpha_studies
rsync -av generated-data/alpha_studies/ fermplot-alpha:/srv/fermplot/next/corpus/alpha_studies/
```

Load inside the slot's backend, dry run first, detached:

```bash
fn exec -T backend python -m app.db.load_demo_corpus --manifest /corpus/alpha_studies/manifest.jsonl \
  --workspace alpha-studies --dry-run
nohup docker compose --env-file .env.next -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T backend python -m app.db.load_demo_corpus --manifest /corpus/alpha_studies/manifest.jsonl \
  --workspace alpha-studies > ~/load-alpha-studies.log 2>&1 &
```

The load adds 180 runs and about 1.83 million observations. The database grows to
about 6.2 GB.
Watch `df -h /srv/fermplot` during the load: the live data and the slot share the disk.

### Public example

After applying the canonical unit plans in section 5 and provisioning the shared demo account, run:

```bash
fn exec -T backend python -m app.db.corpus.public_example
```

The loader verifies the Zenodo workbook against its pinned manifest entry and caches
the verified bytes in `public-corpus/` beside the upload storage directory. It registers
reviewed profiles and ingests one run per worksheet into **Public example**, with one
retained copy of the workbook. The profiles read pH, dissolved oxygen, temperature,
glucose, and dry cell weight on the workbook's two elapsed-time columns.

Rerun the command to verify the cache and resume an interrupted load. The loader reuses
completed runs. The shared demo account gets viewer access after all sheets finish, and
visitors can select **Public example** in the workspace menu.

## 7. Experiments

On the Mac, copy the demo author's credentials over SSH. Use a fresh local credentials
path for each slot and keep the plan and journal in the same directory:

```bash
mkdir -p ~/.config/fermplot
(umask 077; set -C; ssh fermplot-alpha \
  'cd /srv/fermplot/deploy && docker compose --env-file .env.next -f docker-compose.base.yml -f docker-compose.prod.yml exec -T backend cat /tmp/demo-author.json' \
  > ~/.config/fermplot/alpha-demo-author.json)
cd backend
DATABASE_URL='postgresql+psycopg://unused:unused@127.0.0.1:1/unused' \
  uv run python -m app.db.adapt_demo_studies --base-url http://127.0.0.1:8081 \
  --credentials ~/.config/fermplot/alpha-demo-author.json --workspace alpha-studies \
  --studies generated-data/alpha_studies/studies.json --output ~/.config/fermplot/alpha-study-plan.json
```

Review the plan, then repeat with `--apply --journal ~/.config/fermplot/alpha-study-journal.json`.
Before the first experiment, `--apply` declares run-zero clock alignment for every
elapsed-time source that lacks it. This applies to each corpus run in the `manifest.jsonl`
beside `studies.json`. After the last experiment, it checks that all declared experiments
exist and have all their run bindings. `--verify` in place of `--output` checks the
experiments and clock alignments.

If the adapter reports a `studies.json` schema version mismatch, regenerate the corpus
with the command in section 6. Retry with its `studies.json` and adjacent `manifest.jsonl`.

The current alpha plan has nine experiments and 603 response jobs. Check the expected
job count before applying a generated plan with
`jq '[.studies[] | (.runs | length) * (.responses | length)] | add' ~/.config/fermplot/alpha-study-plan.json`.
It has 124 runs bound to 125 planned
units (`bacillus-medium-ph` declares one unit without a run). The production experiments
include product yields on amounts using measured working volume, recorded sampling, and
tracked substrate deliveries.

## 8. Boards

```bash
DATABASE_URL='postgresql+psycopg://unused:unused@127.0.0.1:1/unused' \
  uv run python -m app.db.author_demo_boards --base-url http://127.0.0.1:8081 \
  --credentials ~/.config/fermplot/alpha-demo-author.json --workspace alpha-studies
```

It prints the plan from the workspace's experiments. Review it, then repeat with
`--apply --journal ~/.config/fermplot/alpha-board-journal.json`. `--apply` creates the
lead overlay first, because the demo opens the workspace's oldest `timeseries:v1`
artifact, and ends with the check `--verify` runs alone. The lead board finding reports
observed means alone when the matrix and Effects values differ or a grouped fit prevents
checking each run's value.

## 9. Checks

The invariant probes, read-only, from the repo root on the Mac:

```bash
ssh fermplot-alpha "docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' fermplot-next-db \
  psql -U fermplot -d fermplot -v ON_ERROR_STOP=1" < scripts/ops/invariant-probes.sql
```

Every count must be 0 except AU7, which counts gaps in the audit id sequence: a
rolled-back insert leaves one.

Then the smoke check, which signs in as the demo visitor, times the first screens and
checks demo readiness:

```bash
cd backend
DATABASE_URL='postgresql+psycopg://unused:unused@127.0.0.1:1/unused' \
  uv run python -m app.db.alpha_smoke --base-url http://127.0.0.1:8081 --demo-readiness
```

The smoke check exits 1 when a check fails or takes over 5 s (`--max-seconds`). Demo
readiness treats a recompute with status `sweeping` or `blocked` as a failed check. It
also reports when the latest edition comes from a different revision of the lead board.
Publish a new edition after editing the board, then rerun the check.

The smoke check exits 3 when the only failure is `pilot plan current`. In that case,
`/api/catalogue-status` answers `pilot_plan: stale`. Either the approved rows changed,
the registration lacks an approved row digest, or its plan schema predates the release's.
Register and activate the plan again ("Pilot plan and rate results" in section 5).
With no active plan (`pilot_plan: none`) the check passes. Open
`http://127.0.0.1:8081` in a browser for anything else worth a look.

## 10. Swap

On the box:

```bash
./scripts/ops/alpha-slot.sh swap
```

The swap refuses before stopping anything unless the host has the slot's images and
the live stack's images. Neither the swap nor a rollback pulls images while the live
stack is down. The swap also refuses when a live image has no registry digest on the
host.

The swap records the live image tag and its digests (`image-digests`) in
`/srv/fermplot/prev/<timestamp>/`. It removes the slot's containers, then stops the
live stack. It moves the live data into that directory and moves `next/` into place.
It sets `IMAGE_TAG` in `.env.prod` and deploys. It prints the downtime.

The swap runs detached and logs to `~/alpha-slot-swap-<time>-<pid>.log`. The terminal follows
the log. If the ssh session drops, the swap carries on: reconnect and
`tail -f ~/alpha-slot-swap-*.log`. The same holds for `rollback`.

Then from the Mac:

```bash
DATABASE_URL='postgresql+psycopg://unused:unused@127.0.0.1:1/unused' \
  uv run python -m app.db.alpha_smoke --base-url https://alpha.fermplot.com
```

If Cloudflare challenges the smoke check's user agent, `fermplot-alpha-smoke/1`, add a
WAF skip rule for the operator address.

If anything is wrong, or the swap stopped halfway, run
`./scripts/ops/alpha-slot.sh rollback`. It restores the contents of the newest `prev/`
directory and points its image tag at the recorded digests. This starts the build that
ran before the swap. The rollback refuses before stopping anything if the host lacks
a recorded digest. A `prev/` directory from before the script recorded digests has no
`image-digests`. The rollback then reports the missing file and starts the tag.

The rollback moves each live entry it replaces into `/srv/fermplot/failed/<timestamp>/`
and leaves every other entry in place. It keeps the `prev/` directory and its image
record until the restored stack passes its health check. If deployment or the health
check fails, fix the error. Run `./scripts/ops/alpha-slot.sh rollback` again to finish
restoring the same slot.

To try the swapped-in release again after a successful rollback, run
`./scripts/ops/alpha-slot.sh retry`. It moves the newest `failed/` directory back into
`next/`. Then run `up` and `swap`.

## 11. Finish

Once the new release has served long enough to trust:

```bash
./scripts/ops/alpha-slot.sh finish --yes --backup <snapshot-id>
```

It takes the deploy lock before checking the live stack or deleting any files.
It refuses, deleting nothing, without `--backup` naming the backup taken before it. It
makes no call to AWS, so it does not check that the backup exists. It refuses unless the
live root holds a database and its `data-generation` matches the running backend's. It
then checks the live stack's health, appends the backup id to `~/alpha-slot.log`, and
deletes the newest `prev/` directory and `.env.next`.

Delete an old `failed/` directory by its literal path.
`./scripts/ops/alpha-slot.sh status` shows both stacks, the generations, what `prev/`
and `failed/` hold, and free disk.

Alpha has now run every migration through the release's head. In the next pull request,
delete the per-revision migration tests for those revisions while keeping the single-head,
forward-upgrade, and ORM-model-match checks.
