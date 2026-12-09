# Logs

When the env file sets `FERMPLOT_LOG_GROUP`, `deploy.sh` and `alpha-slot.sh` add
`docker-compose.cloudwatch.yml`. It sends each container's log to that CloudWatch Logs
group with Docker's `awslogs` driver, in a stream with the container's name, such as
`fermplot-backend`. Without the setting, each container keeps Docker's local log, and
Docker deletes that log when a deploy removes the container.

Alpha sets `FERMPLOT_LOG_GROUP=fermplot-alpha`. The group is in `us-east-1`, beside the
alarms, and keeps 30 days of lines. `FERMPLOT_LOG_REGION` names a different Region. The
`fermplot-alpha-backup` role's `fermplot-logs-write` inline policy allows
`logs:CreateLogStream` and `logs:PutLogEvents` on that group only. The driver does not
block: when CloudWatch does not answer, Docker drops lines and the app keeps running. On
the box, `docker logs` still shows the lines of the current container.

The host's `logrotate` keeps nginx logs for 14 days. If either retention period changes,
update the [privacy notice](https://fermplot.com/privacy).

Each request line holds the path, the status and the duration. Each nginx line also holds
the visitor's IP address and browser name. The backend and the worker add their own
messages. nginx removes
the token from invite and password-reset links before it writes a line. Never log a
request body, a password, a token or an email address.

The `app-errors` metric filter counts lines that contain `ERROR app.` (backend and worker
code) or `Exception in ASGI application` (a request that failed with no handler). The
`fermplot-app-errors` alarm sends an email when the count reaches 1 in five minutes;
[stuck-states.md](stuck-states.md) creates it with the other alarms.

Read the logs from the Mac:

```bash
aws logs tail fermplot-alpha --region us-east-1 --since 1h --follow
aws logs tail fermplot-alpha --region us-east-1 --since 1d --log-stream-name-prefix fermplot-worker
```

Create the group, the policy and the filter once, then add `FERMPLOT_LOG_GROUP=fermplot-alpha`
to `.env.prod`. The next deploy starts the containers with the new driver. That deploy also
restarts the database container, because its log setting changes, so requests fail for a few
seconds. A manual `docker compose up` must also name `-f docker-compose.cloudwatch.yml`, or
the containers it starts go back to the local log.

```bash
aws logs create-log-group --region us-east-1 --log-group-name fermplot-alpha
aws logs put-retention-policy --region us-east-1 --log-group-name fermplot-alpha --retention-in-days 30
aws iam put-role-policy --role-name fermplot-alpha-backup --policy-name fermplot-logs-write \
  --policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["logs:CreateLogStream","logs:PutLogEvents"],"Resource":"arn:aws:logs:us-east-1:<aws-account-id>:log-group:fermplot-alpha:*"}]}'
aws logs put-metric-filter --region us-east-1 --log-group-name fermplot-alpha --filter-name app-errors \
  --filter-pattern '?"ERROR app." ?"Exception in ASGI application"' \
  --metric-transformations metricName=app_errors,metricNamespace=fermplot/logs,metricValue=1
```
