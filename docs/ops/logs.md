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
aws logs tail fermplot-alpha --region us-east-1 --since 1d --log-stream-name-prefix fermplot-worker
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

## Configure the log group and alarm

The `app-errors` metric filter counts error lines from application code and unhandled
ASGI exceptions. The `fermplot-app-errors` alarm emails when it counts at least one
error in five minutes. [Stuck states](stuck-states.md#schedule-and-alarms) creates it
with the other alarms.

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
  --filter-pattern '{ ($.level = "ERROR" && $.logger = "app.*") || ($.level = "ERROR" && $.logger = "uvicorn.error" && $.message = "Exception in ASGI application*") }' \
  --metric-transformations metricName=app_errors,metricNamespace=fermplot/logs,metricValue=1
```

## Switch to JSON

Before the alpha slot rebuild, install the filter that accepts both text and JSON errors:

```bash
aws logs put-metric-filter --region us-east-1 --log-group-name fermplot-alpha --filter-name app-errors \
  --filter-pattern '%ERROR\sapp\.|Exception\sin\sASGI\sapplication|^\{\x22level\x22:\x22ERROR\x22,\x22logger\x22:\x22app\.%' \
  --metric-transformations metricName=app_errors,metricNamespace=fermplot/logs,metricValue=1
```

After the swap, run the Logs Insights query above. Check that the request ID, status,
and duration are present. Install the JSON filter above and update the alarm email
function using [Stuck states](stuck-states.md#schedule-and-alarms). Send one test line
and wait for the `fermplot-app-errors` email before deleting the test stream:

```bash
aws logs create-log-stream --region us-east-1 --log-group-name fermplot-alpha --log-stream-name alarm-test
test_line='{"level":"ERROR","logger":"app.alarm_test","message":"Alarm test","request_id":""}'
aws logs put-log-events --region us-east-1 --log-group-name fermplot-alpha --log-stream-name alarm-test \
  --log-events "timestamp=$(($(date +%s) * 1000)),message='$test_line'"
aws logs delete-log-stream --region us-east-1 --log-group-name fermplot-alpha --log-stream-name alarm-test
```
