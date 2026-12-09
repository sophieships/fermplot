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
block: when CloudWatch does not answer, Docker drops lines and the app keeps running.
The overlay disables Docker's local log cache. Read these containers' logs in CloudWatch.
Docker applies log settings when it creates a container. The change to the overlay makes
Compose recreate the containers when it brings up the live stack during the swap.

The host's `logrotate` keeps nginx logs for 14 days. If either retention period changes,
or what the logs hold changes, update the [privacy notice](https://fermplot.com/privacy).

## What the logs hold

With `LOG_FORMAT=json`, the backend and worker write one JSON object per line. The
fields are `time` in UTC, `level`, `logger`, `message`, and `request_id`. An exception
adds `traceback` as a single field. An HTTP request line also has `method`, `path`,
`status`, and `duration_ms`. The path is the route template, or `<unmatched>` when no
route was selected. The duration runs from request entry to the final response body send.

The nginx access log holds the visitor's IP address and browser name. nginx removes
the token from invite and password-reset links before it writes a line. Never log a
request body, a password, a cookie, a token, or an email address.

## Read the logs

Read the logs from the Mac:

```bash
aws logs tail fermplot-alpha --region us-east-1 --since 1h --follow
aws logs tail fermplot-alpha --region us-east-1 --since 1d --log-stream-names fermplot-worker
aws logs tail fermplot-alpha --region us-east-1 --since 1h --log-stream-names fermplot-nginx
```

In Logs Insights, select `fermplot-alpha` and run:

```text
fields @timestamp, request_id, method, path, status, duration_ms
| filter ispresent(duration_ms)
| sort @timestamp desc
```

To follow a request into the worker, use the request ID from the response's
`X-Request-ID` header:

```text
fields @timestamp, @logStream, logger, message
| filter request_id = "<request-id>"
| sort @timestamp asc
```

Worker jobs queued outside an HTTP request have an empty `request_id`.

## Check the client address

After a deploy, once an account exists, check that the backend sees the real client IP
through both proxy hops. Sign in from a private window, copy the `X-Request-ID` header of
`POST /api/auth/login`, and note the `ip=` line at
`https://alpha.fermplot.com/cdn-cgi/trace`. Find the session ID in the sign-in message:

```bash
aws logs tail fermplot-alpha --region us-east-1 --since 10m --log-stream-names fermplot-backend \
  --filter-pattern '{ $.request_id = "<request-id>" && $.message = "Signed in user *" }'
```

On the box, from the deploy directory, read that session's address. It must match the
`ip=` line; sign-in records and the rate limiter use the same address resolver.

```bash
docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml \
  exec -T -e PGOPTIONS='-c default_transaction_read_only=on' db \
  sh -c 'exec psql -X -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v session_id="$1"' sh '<session-id>' <<'SQL'
SELECT ip_address FROM user_sessions WHERE id = :'session_id'::uuid;
SQL
```

## Configure the log group and alarm

The `app-errors` metric filter counts error lines from application code and unhandled
ASGI exceptions. The `fermplot-app-errors` alarm emails when it counts at least one
error in five minutes. [Stuck states](stuck-states.md#schedule-and-alarms) creates it
with the other alarms.

Create the group and policy once. Install the filter below for the log format in use,
then add `FERMPLOT_LOG_GROUP=fermplot-alpha` to `.env.prod`. The next deploy starts the
containers with the new driver. That deploy also
restarts the database container, because its log setting changes, so requests fail for a few
seconds. A manual `docker compose up` must also name `-f docker-compose.cloudwatch.yml`, or
the containers it starts go back to the local log.

```bash
aws logs create-log-group --region us-east-1 --log-group-name fermplot-alpha
aws logs put-retention-policy --region us-east-1 --log-group-name fermplot-alpha --retention-in-days 30
aws iam put-role-policy --role-name fermplot-alpha-backup --policy-name fermplot-logs-write \
  --policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["logs:CreateLogStream","logs:PutLogEvents"],"Resource":"arn:aws:logs:us-east-1:<aws-account-id>:log-group:fermplot-alpha:*"}]}'
```

## Switch to JSON

Before running `prepare` for the alpha slot rebuild, install the filter that accepts both
text and JSON errors:

```bash
aws logs put-metric-filter --region us-east-1 --log-group-name fermplot-alpha --filter-name app-errors \
  --filter-pattern '%ERROR\sapp\.|Exception\sin\sASGI\sapplication|^\{\x22level\x22:\x22ERROR\x22,\x22logger\x22:\x22app\.%' \
  --metric-transformations metricName=app_errors,metricNamespace=fermplot/logs,metricValue=1
```

After the swap, install the JSON filter. From the repository root, update the alarm email
function:

```bash
aws logs put-metric-filter --region us-east-1 --log-group-name fermplot-alpha --filter-name app-errors \
  --filter-pattern '{ ($.level = "ERROR" && $.logger = "app.*") || ($.level = "ERROR" && $.logger = "uvicorn.error" && $.message = "Exception in ASGI application*") }' \
  --metric-transformations metricName=app_errors,metricNamespace=fermplot/logs,metricValue=1
(cd scripts/ops && zip -q /tmp/alarm_email.zip alarm_email.py)
aws lambda update-function-code --region us-east-1 --function-name fermplot-alarm-email \
  --zip-file fileb:///tmp/alarm_email.zip
aws lambda wait function-updated --region us-east-1 --function-name fermplot-alarm-email
```

When `fermplot-app-errors` is `OK`, send one test line:

```bash
aws logs create-log-stream --region us-east-1 --log-group-name fermplot-alpha --log-stream-name alarm-test
test_line='{"level":"ERROR","logger":"app.alarm_test","message":"Alarm test","request_id":""}'
aws logs put-log-events --region us-east-1 --log-group-name fermplot-alpha --log-stream-name alarm-test \
  --log-events "timestamp=$(($(date +%s) * 1000)),message='$test_line'"
```

Run the Logs Insights query above and check that the request ID, status, and duration
are present. After the `fermplot-app-errors` email arrives, delete the test stream:

```bash
aws logs delete-log-stream --region us-east-1 --log-group-name fermplot-alpha --log-stream-name alarm-test
```
