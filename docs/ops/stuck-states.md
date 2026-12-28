# Stuck states

Inspect stuck background work without mutating state:

```sh
make stuck-states
```

On the production host:

```sh
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec worker python -m app.db.stuck_states
```

The command runs one read-only transaction and emits JSON counts plus rows from `MACHINES`
in `backend/app/db/stuck_states.py`, classified as `past_deadline` or `owner_absent`:

- **`job` (`past_deadline` / `owner_absent`):** running jobs past lease/wall deadline,
  ended jobs still holding a `backend_registered` PostgreSQL session, or queued jobs
  overdue with no recent claims. While the worker runs, a job stays listed only if the
  reaper cannot confirm its backend ended; it retains its workspace slot until cleared.
- **`ingestion_job` / `uploaded_file` (`owner_absent`):** pending/running ingestion or
  processing upload with no owning job row.
- **`storage_reservation` / `preparation_admission` (`past_deadline`):** expired rows
  that the worker's `reservation-sweep` or reaper thread did not clean up.
- **`corpus_load` (`owner_absent`):** running load with no active corpus lock; the next
  load for that workspace/corpus takes over.

**Never hand-edit `jobs`, leases, or generation status rows** — database triggers refuse
invalid moves and manual edits can cause concurrent writers to collide. For live ingestion
backend inspection, run read-only diagnostics:

```sh
make db-worker-diagnostics WORKER_DIAGNOSTIC_ARGS='--warning-seconds 1800'
```

## Schedule and alarms

Root cron runs `scripts/ops/stuck-states-to-cloudwatch.sh` every 15 minutes
(`7,22,37,52 * * * *`), logging to `/var/log/fermplot-stuck-states.log` and publishing
`root_disk_free_bytes`, `stuck_rows`, and heartbeat `stuck_states_reported=1` to
CloudWatch namespace `fermplot/capacity` (`us-east-1`).

Alarms (`fermplot-stuck-states`, `fermplot-stuck-states-missed`, `fermplot-root-disk-low`,
`fermplot-backup-missed`, `fermplot-app-errors`) invoke Lambda `fermplot-alarm-email`
(`scripts/ops/alarm_email.py`), which sends plain-language emails to SNS topic
`fermplot-ses-events`. After updating `alarm_email.py`, rezip and deploy with
`aws lambda update-function-code --region us-east-1 --function-name fermplot-alarm-email --zip-file fileb:///tmp/alarm_email.zip`.

- **`fermplot-stuck-states`:** run the worker report above and inspect worker logs; the
  alarm clears once the report returns zero rows.
- **`fermplot-stuck-states-missed`:** check `sudo tail -5 /var/log/fermplot-stuck-states.log`
  for the `FAILED:` step, `df -h /`, `docker ps`, and `sudo crontab -l | grep stuck-states`.
