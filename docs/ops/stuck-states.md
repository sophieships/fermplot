# Stuck states

```sh
make stuck-states
```

`python -m app.db.stuck_states` needs `DATABASE_URL`, reads in one read-only transaction
and writes nothing. It prints one JSON report with a count per machine and one row per
stuck row, each with its `machine` and `stuck`: `past_deadline` or `owner_absent`.

- `storage_reservation`, `past_deadline`: active for longer than the owner sweep's age
  plus one interval (25 hours by default), so the sweep has run on it and left it, or
  the ingestion worker is not sweeping. The worker log names the reason.
- `contained_attempt`, `past_deadline`: an unreleased response or preview attempt
  whose lease or wall deadline (a preview's deadline) ended more than
  one reaper pass ago (`RESPONSE_WATCHDOG_INTERVAL_SECONDS` plus 15 s, 20 s by default).
  A finished attempt stops renewing its lease, so this includes one whose backend
  absence is still unproven. A retryable failure then keeps its job `running` and its
  slot occupied; the reaper retries the proof every pass and never fails the job.
  `terminal_reason`, `exit_confirmed` and `backend_registered` say which proof is
  missing; the worker log names the attempt. The reaper acts on attempts from any host
  or PID namespace, so with the worker running only an attempt whose backend cannot be
  confirmed absent stays listed. A listed response attempt still holds one of its
  workspace's execution slots, and a listed preview attempt holds its preparation slot
  while it has a backend registered. Do not edit the rows by hand.
- `corpus_load`, `owner_absent`: a corpus load ledger still `running` while no session
  holds its workspace's corpus lock, so no loader is working on it. The next load of that
  workspace and corpus takes it over. A load that stopped at its `--limit` ends its
  ledger `limited` and is not listed.
- `ingestion_job`: `past_deadline` for a `running` job whose lease ended, or a `pending`
  job whose `available_at` passed, more than one lease (60 s) ago; `owner_absent` for a
  `running` job with no lease, or a `pending` job marked terminal or out of attempts,
  which no worker claims.
- `uploaded_file`, `owner_absent`: an upload still `processing` with no pending or
  running ingestion job.
- `response_job`, `owner_absent`: a `queued` job in a workspace with a free slot that has
  waited one wall deadline plus one lease (720 s) since it was queued or requeued, while
  the worker claimed no response job in the last 720 s. A claim older than that does
  not hide the job. The worker is down or `FEATURE_RESPONSES_ENABLED` is off; a
  disabled capability leaves jobs queued rather than failing them. Nothing sweeps a
  queued job; it waits until the worker claims it or a scientist cancels it.
- `job`, `owner_absent`: a `queued` job out of attempts, or one due for 720 s while the
  worker claimed and finished no job of its `kind` in the last 720 s. The worker is down.
  Nothing sweeps a queued job; it waits until the worker claims it or its request is
  cancelled. An artifact materialization request is a job of kind
  `artifact_materialization` with the request's id.
- `job`, `past_deadline`: a `running` job whose lease or wall deadline ended, or an ended
  job with a backend still registered, more than one reaper pass ago. The reaper requeues
  or fails the first and frees the slot of the second once the backend is confirmed
  absent, so with the worker running only a job whose backend cannot be confirmed absent
  stays listed; `backend_registered` says so. A listed job holds its slot, and a listed
  materialization holds its preparation slot. Do not edit the rows by hand.
- `preparation_admission`, `past_deadline`: an admission expired for longer than the
  reaper's one-minute cleanup age plus one pass, and held by no backend of a preview or
  a job, so the reaper's cleanup should have deleted it. The worker is
  not running its reaper.

A machine adds its rows in `MACHINES` in `backend/app/db/stuck_states.py`.

## Schedule and alarms

`scripts/ops/stuck-states-to-cloudwatch.sh` runs the report inside `worker`,
then publishes to `fermplot/capacity` in us-east-1, dimensioned by `InstanceId`:
`stuck_rows` per machine (with a `Machine` dimension), `stuck_rows` total (no `Machine`
dimension) and the heartbeat `stuck_states_reported` = 1, even when every count is 0. A
report that exits non-zero or that `scripts/ops/stuck_states_metrics.py` cannot read
publishes nothing, so a stopped worker raises the missed alarm, not a zero. It reads the
instance id from IMDSv2, runs `python3` on the host and logs to
`/var/log/fermplot-stuck-states.log`. The alarms are in us-east-1 for the reason the
backup alarm is ([Backups and restore](deploy-production.md#i-backups-and-restore)).

Install on the box after syncing `scripts/ops/` ([Sync the deploy directory](deploy-production.md#2-sync-the-deploy-directory)):

```bash
sudo touch /var/log/fermplot-stuck-states.log && sudo chmod 640 /var/log/fermplot-stuck-states.log
sudo /srv/fermplot/deploy/scripts/ops/stuck-states-to-cloudwatch.sh     # run once by hand first
sudo tail -5 /var/log/fermplot-stuck-states.log
```

Root's crontab (`sudo crontab -e`) carries:

```cron
7,22,37,52 * * * * FERMPLOT_DEPLOY_DIR=/srv/fermplot/deploy /srv/fermplot/deploy/scripts/ops/stuck-states-to-cloudwatch.sh
```

From the Mac, run the topic-policy command in
[Backups and restore](deploy-production.md#i-backups-and-restore) first (it names both
alarms), then create or replace them:

```bash
aws cloudwatch put-metric-alarm --region us-east-1 --alarm-name fermplot-stuck-states \
  --alarm-description "Alpha stuck-state rows for 30 minutes (docs/ops/stuck-states.md)" \
  --namespace fermplot/capacity --metric-name stuck_rows \
  --dimensions Name=InstanceId,Value=i-0529101d9d28d56be \
  --statistic Maximum --period 900 --evaluation-periods 2 --datapoints-to-alarm 2 \
  --threshold 0 --comparison-operator GreaterThanThreshold --treat-missing-data missing \
  --alarm-actions arn:aws:sns:us-east-1:695259538164:fermplot-ses-events \
  --ok-actions arn:aws:sns:us-east-1:695259538164:fermplot-ses-events
aws cloudwatch put-metric-alarm --region us-east-1 --alarm-name fermplot-stuck-states-missed \
  --alarm-description "No alpha stuck-state report in 1 hour (scripts/ops/stuck-states-to-cloudwatch.sh)" \
  --namespace fermplot/capacity --metric-name stuck_states_reported \
  --dimensions Name=InstanceId,Value=i-0529101d9d28d56be \
  --statistic Sum --period 900 --evaluation-periods 4 --datapoints-to-alarm 4 \
  --threshold 1 --comparison-operator LessThanThreshold --treat-missing-data breaching \
  --alarm-actions arn:aws:sns:us-east-1:695259538164:fermplot-ses-events \
  --ok-actions arn:aws:sns:us-east-1:695259538164:fermplot-ses-events
aws cloudwatch describe-alarms --region us-east-1 \
  --alarm-names fermplot-stuck-states fermplot-stuck-states-missed \
  --query 'MetricAlarms[].{name:AlarmName,state:StateValue}'
```

Two periods let a row stuck only across a deploy's restart clear before it alarms. A
replaced instance has a new id: update both alarms.

When `fermplot-stuck-states` fires, the per-machine `stuck_rows` names the machine. Run
the report inside the worker and follow that machine's entry above:

```sh
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec worker python -m app.db.stuck_states
```

The alarm returns to `OK` once a report counts no rows.

When `fermplot-stuck-states-missed` fires, the last `FAILED:` line in
`/var/log/fermplot-stuck-states.log` says which step stopped: `worker` not
running or the report failing, a report the parser refused (its reason is on the line
before), IMDS, or `put-metric-data`. No new lines at all means cron is not running it
(`sudo crontab -l | grep stuck-states`).
