# Stuck states

```sh
make stuck-states
```

`python -m app.db.stuck_states` needs `DATABASE_URL`, reads in one read-only transaction
and writes nothing. It prints one JSON report with a count per machine and one row per
stuck row, each with its `machine` and `stuck`: `past_deadline` or `owner_absent`.

- `storage_reservation`, `past_deadline`: a reservation active beyond the owner's
  cleanup age plus one interval (25 hours by default). Either the reservation cleanup
  (the `reservation-sweep` thread) left it active or the worker is not running it. The worker log names the reason.
- `corpus_load`, `owner_absent`: a corpus load record still `running` while no session
  holds its workspace's corpus lock. No loader is working on it. The next load of that
  workspace and corpus takes it over. A load that stops at its `--limit` leaves its
  record `limited`. The report omits that load.
- `ingestion_job`, `owner_absent`: a generation `pending` or `running` with no job, last
  written more than one lease (60 s) ago. No worker claims it. An inline pipeline run
  makes a `running` one without a job, so its process stopped. The report lists a
  generation with a job under `job`, as kind `ingestion`.
- `uploaded_file`, `owner_absent`: an upload still `processing` with no pending or
  running ingestion job.
- `job`, `owner_absent`: a `queued` job out of attempts. It also lists jobs due for
  720 s if the worker claimed and finished no job of their `kind` in the last
  720 s. A due job stays queued until a worker claims it or a cancellation ends it. An artifact
  materialization request has kind `artifact_materialization`, and a scalar response
  job has kind `response`. A queued ingestion generation has kind `ingestion`.
  Each carries its subject row's ID.
- `job`, `past_deadline`: a `running` job more than one reaper pass past its lease or
  wall deadline. The report also lists a job that ended more than one reaper pass ago
  and still has a registered backend.

  The reaper requeues or fails the running job. It requeues only after it confirms that
  the backend is gone. It frees the ended job's slot after the same confirmation. With
  the worker running, a job stays on the list only if the reaper cannot confirm its
  backend is gone. The `backend_registered` field shows this.

  A listed job holds its slot. A listed materialization holds its preparation slot.
  Do not edit the rows by hand.
- `preparation_admission`, `past_deadline`: an admission past the reaper's one-minute
  cleanup age plus one pass since expiry. No job backend holds the admission. The
  reaper's cleanup should have deleted it. The worker is not running its reaper.

A machine adds its rows in `MACHINES` in `backend/app/db/stuck_states.py`.

## Schedule and alarms

`scripts/ops/stuck-states-to-cloudwatch.sh` first publishes the root disk's free space
in bytes as `root_disk_free_bytes`, then runs the report inside `worker`. Both go to
`fermplot/capacity` in us-east-1 with the `InstanceId` dimension. The script publishes
`stuck_rows` per machine with a `Machine` dimension and the `stuck_rows` total without
a `Machine` dimension. It also publishes the heartbeat `stuck_states_reported` = 1, even when
every count is 0.

The script publishes no counts if the report exits nonzero or
`scripts/ops/stuck_states_metrics.py` cannot read it. A stopped worker therefore raises
the missed alarm instead of producing a zero. The disk reading goes out before the
report, so it still arrives when the worker is down.

The script reads the instance ID from IMDSv2, runs `python3` on the host and logs to
`/var/log/fermplot-stuck-states.log`. A CloudWatch alarm notifies only an SNS topic in
its own Region. The alarms and `fermplot-ses-events` are in us-east-1 for that reason.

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

The alarms do not notify SNS themselves. Each calls the Lambda function
`fermplot-alarm-email` (`scripts/ops/alarm_email.py`). The function publishes an email
to `fermplot-ses-events`. The subject says what happened. The body says what it means
and what to check. `DISPLAY_TZ` sets the time zone the email shows beside UTC.

When the function fails, `fermplot-alarm-email-errors` notifies the topic directly,
in AWS's own format.

From the Mac, create the function, update the SNS topic policy, then create or replace the
alarms. `<aws-account-id>` is the output of `aws sts get-caller-identity --query Account --output text`,
and `<iana-zone>` a time zone name such as `Europe/Berlin`.

```bash
aws iam create-role --role-name fermplot-alarm-email --assume-role-policy-document \
  '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
aws iam attach-role-policy --role-name fermplot-alarm-email \
  --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
aws iam put-role-policy --role-name fermplot-alarm-email --policy-name publish-alarm-email \
  --policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"sns:Publish","Resource":"arn:aws:sns:us-east-1:<aws-account-id>:fermplot-ses-events"}]}'
(cd scripts/ops && zip -q /tmp/alarm_email.zip alarm_email.py)
sleep 10   # a new role takes seconds to become assumable; rerun create-function if it says so
aws lambda create-function --region us-east-1 --function-name fermplot-alarm-email \
  --runtime python3.12 --handler alarm_email.handler --timeout 15 \
  --role arn:aws:iam::<aws-account-id>:role/fermplot-alarm-email --zip-file fileb:///tmp/alarm_email.zip \
  --environment 'Variables={TOPIC_ARN=arn:aws:sns:us-east-1:<aws-account-id>:fermplot-ses-events,DISPLAY_TZ=<iana-zone>}'
aws lambda add-permission --region us-east-1 --function-name fermplot-alarm-email \
  --statement-id cloudwatch-alarms --action lambda:InvokeFunction \
  --principal lambda.alarms.cloudwatch.amazonaws.com --source-account <aws-account-id> \
  --source-arn 'arn:aws:cloudwatch:us-east-1:<aws-account-id>:alarm:fermplot-*'
aws sns set-topic-attributes --region us-east-1 \
  --topic-arn arn:aws:sns:us-east-1:<aws-account-id>:fermplot-ses-events --attribute-name Policy \
  --attribute-value '{"Version":"2012-10-17","Statement":[
    {"Sid":"AllowSESPublish","Effect":"Allow","Principal":{"Service":"ses.amazonaws.com"},"Action":"sns:Publish","Resource":"arn:aws:sns:us-east-1:<aws-account-id>:fermplot-ses-events","Condition":{"StringEquals":{"AWS:SourceAccount":"<aws-account-id>"}}},
    {"Sid":"AllowAlarms","Effect":"Allow","Principal":{"Service":"cloudwatch.amazonaws.com"},"Action":"sns:Publish","Resource":"arn:aws:sns:us-east-1:<aws-account-id>:fermplot-ses-events","Condition":{"ArnEquals":{"AWS:SourceArn":["arn:aws:cloudwatch:us-east-1:<aws-account-id>:alarm:fermplot-backup-missed","arn:aws:cloudwatch:us-east-1:<aws-account-id>:alarm:fermplot-stuck-states","arn:aws:cloudwatch:us-east-1:<aws-account-id>:alarm:fermplot-stuck-states-missed","arn:aws:cloudwatch:us-east-1:<aws-account-id>:alarm:fermplot-alarm-email-errors"]}}}]}'
aws cloudwatch put-metric-alarm --region us-east-1 --alarm-name fermplot-stuck-states \
  --alarm-description "Alpha stuck-state rows for 30 minutes (docs/ops/stuck-states.md)" \
  --namespace fermplot/capacity --metric-name stuck_rows \
  --dimensions Name=InstanceId,Value=i-0529101d9d28d56be \
  --statistic Maximum --period 900 --evaluation-periods 2 --datapoints-to-alarm 2 \
  --threshold 0 --comparison-operator GreaterThanThreshold --treat-missing-data missing \
  --alarm-actions arn:aws:lambda:us-east-1:<aws-account-id>:function:fermplot-alarm-email \
  --ok-actions arn:aws:lambda:us-east-1:<aws-account-id>:function:fermplot-alarm-email
aws cloudwatch put-metric-alarm --region us-east-1 --alarm-name fermplot-stuck-states-missed \
  --alarm-description "No alpha stuck-state report in 1 hour (scripts/ops/stuck-states-to-cloudwatch.sh)" \
  --namespace fermplot/capacity --metric-name stuck_states_reported \
  --dimensions Name=InstanceId,Value=i-0529101d9d28d56be \
  --statistic Sum --period 900 --evaluation-periods 4 --datapoints-to-alarm 4 \
  --threshold 1 --comparison-operator LessThanThreshold --treat-missing-data breaching \
  --alarm-actions arn:aws:lambda:us-east-1:<aws-account-id>:function:fermplot-alarm-email \
  --ok-actions arn:aws:lambda:us-east-1:<aws-account-id>:function:fermplot-alarm-email
aws cloudwatch put-metric-alarm --region us-east-1 --alarm-name fermplot-root-disk-low \
  --alarm-description "Alpha root disk under 3 GiB free in two 15-minute checks (docs/ops/stuck-states.md)" \
  --namespace fermplot/capacity --metric-name root_disk_free_bytes \
  --dimensions Name=InstanceId,Value=i-0529101d9d28d56be \
  --statistic Minimum --period 900 --evaluation-periods 2 --datapoints-to-alarm 2 \
  --threshold 3221225472 --comparison-operator LessThanThreshold --treat-missing-data missing \
  --alarm-actions arn:aws:lambda:us-east-1:<aws-account-id>:function:fermplot-alarm-email \
  --ok-actions arn:aws:lambda:us-east-1:<aws-account-id>:function:fermplot-alarm-email
aws cloudwatch put-metric-alarm --region us-east-1 --alarm-name fermplot-backup-missed \
  --alarm-description "No verified alpha SQL backup in 26 hourly periods (scripts/ops/pg-backup-to-s3.sh)" \
  --namespace fermplot/capacity --metric-name backup_succeeded --dimensions Name=Prefix,Value=alpha \
  --statistic Sum --period 3600 --evaluation-periods 26 --datapoints-to-alarm 26 \
  --threshold 1 --comparison-operator LessThanThreshold --treat-missing-data breaching \
  --alarm-actions arn:aws:lambda:us-east-1:<aws-account-id>:function:fermplot-alarm-email \
  --ok-actions arn:aws:lambda:us-east-1:<aws-account-id>:function:fermplot-alarm-email
aws cloudwatch put-metric-alarm --region us-east-1 --alarm-name fermplot-alarm-email-errors \
  --alarm-description "The alarm email function failed, so an alarm email may be missing (docs/ops/stuck-states.md)" \
  --namespace AWS/Lambda --metric-name Errors --dimensions Name=FunctionName,Value=fermplot-alarm-email \
  --statistic Sum --period 300 --evaluation-periods 1 \
  --threshold 0 --comparison-operator GreaterThanThreshold --treat-missing-data notBreaching \
  --alarm-actions arn:aws:sns:us-east-1:<aws-account-id>:fermplot-ses-events
aws cloudwatch put-metric-alarm --region us-east-1 --alarm-name fermplot-app-errors \
  --alarm-description "Alpha's backend or worker logged an error (docs/ops/logs.md#configure-the-log-group-and-alarm)" \
  --namespace fermplot/logs --metric-name app_errors \
  --statistic Sum --period 300 --evaluation-periods 1 \
  --threshold 1 --comparison-operator GreaterThanOrEqualToThreshold --treat-missing-data notBreaching \
  --alarm-actions arn:aws:lambda:us-east-1:<aws-account-id>:function:fermplot-alarm-email \
  --ok-actions arn:aws:lambda:us-east-1:<aws-account-id>:function:fermplot-alarm-email
aws cloudwatch describe-alarms --region us-east-1 \
  --alarm-names fermplot-stuck-states fermplot-stuck-states-missed fermplot-root-disk-low \
  fermplot-backup-missed fermplot-alarm-email-errors fermplot-app-errors \
  --query 'MetricAlarms[].{name:AlarmName,state:StateValue}'
```

After a change to `alarm_email.py`, zip it again and run `aws lambda update-function-code
--region us-east-1 --function-name fermplot-alarm-email --zip-file fileb:///tmp/alarm_email.zip`.
To verify the app error email, send the JSON test line in [Logs](logs.md#switch-to-json).
To see an email while the alarm is `OK`, run `aws cloudwatch set-alarm-state --region us-east-1 --alarm-name
fermplot-stuck-states-missed --state-value ALARM --state-reason test`; the next evaluation
restores the computed state and sends the recovery email. A change from `INSUFFICIENT_DATA`
to `OK` sends a short email that names the period without data. A new alarm is one example.

Two periods let a row stuck only across a deploy's restart clear before it alarms. A
replaced instance has a new id: update the three alarms dimensioned by `InstanceId`. The
disk alarm treats missing data as missing, because the missed alarm already reports a
probe that stopped.

When `fermplot-stuck-states` fires, the per-machine `stuck_rows` names the machine. Run
the report inside the worker and follow that machine's entry above:

```sh
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec worker python -m app.db.stuck_states
```

The alarm returns to `OK` once a report counts no rows.

When `fermplot-stuck-states-missed` fires, the last `FAILED:` line in
`/var/log/fermplot-stuck-states.log` identifies the failed step. The failure is one of
these: `worker` is down, the report fails, the parser refuses the report, IMDS fails,
or `put-metric-data` fails. If the parser refuses the report, the previous line gives
its reason. No new lines at all means cron is not running it
(`sudo crontab -l | grep stuck-states`).
