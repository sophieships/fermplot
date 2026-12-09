"""Turn a CloudWatch alarm state change into a plain-language email on the alarm topic.

Runs as the Lambda function ``fermplot-alarm-email``, which the alarms call as their
action. ``TOPIC_ARN`` names the SNS topic to publish to; ``DISPLAY_TZ`` (an IANA zone,
default UTC) is the zone the email shows beside UTC.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

STUCK_STATES_DOC = "docs/ops/stuck-states.md"
REPORT_COMMAND = (
    "docker compose --env-file .env.prod -f docker-compose.base.yml "
    "-f docker-compose.prod.yml exec worker python -m app.db.stuck_states"
)

MESSAGES = {
    "fermplot-stuck-states-missed": {
        "ALARM": (
            "fermPlot alpha: the stuck-work check stopped reporting",
            [
                (
                    "Alpha's stuck-work check has not reported for an hour. It normally "
                    "reports every 15 minutes."
                ),
                "Since: {since}",
                (
                    "What it means: the check could not run on the server. The site itself "
                    "may still be up. On 8 December 2026 the cause was a full root disk."
                ),
                (
                    "What to check on the server:\n"
                    "1. df -h /  (is the root disk full?)\n"
                    "2. docker ps  (is the worker container running?)\n"
                    "3. sudo tail -5 /var/log/fermplot-stuck-states.log  "
                    "(the last FAILED line names the step that stopped)"
                ),
                f"Runbook: {STUCK_STATES_DOC}",
                "You will get another email when it reports again.",
            ],
        ),
        "OK": (
            "fermPlot alpha: the stuck-work check is reporting again",
            [
                "Alpha's stuck-work check is reporting again.",
                "It stopped reporting at {previous} and recovered at {since}, after {duration}.",
                "Nothing to do.",
            ],
        ),
        "OK_AFTER_NO_DATA": (
            "fermPlot alpha: the stuck-work check is reporting",
            [
                "Alpha's stuck-work check is reporting.",
                "The alarm had no data from {previous} until {since}, as when it is new.",
                "Nothing to do.",
            ],
        ),
    },
    "fermplot-stuck-states": {
        "ALARM": (
            "fermPlot alpha: work has been stuck for 30 minutes",
            [
                (
                    "Alpha has work that has been stuck for at least 30 minutes, such as an "
                    "upload, a job or a corpus load that stopped without finishing."
                ),
                "Since: {since}",
                (
                    "What to check: run the stuck-state report on the server. It names each "
                    "stuck row and why it is stuck:\n" + REPORT_COMMAND
                ),
                f"Runbook: {STUCK_STATES_DOC}, one entry for each kind of work.",
                "You will get another email when nothing is stuck.",
            ],
        ),
        "OK": (
            "fermPlot alpha: nothing is stuck any more",
            [
                "Alpha has no stuck work any more.",
                "Work was stuck from {previous} until {since}, for {duration}.",
                "Nothing to do.",
            ],
        ),
        "OK_AFTER_NO_DATA": (
            "fermPlot alpha: nothing is stuck",
            [
                "Alpha has no stuck work.",
                (
                    "The alarm had no data from {previous} until {since}, because the "
                    "stuck-work check did not report or the alarm was just created. If you had "
                    "a stuck-work email before that, the work is no longer stuck."
                ),
                "Nothing to do.",
            ],
        ),
    },
}


def _parse(timestamp: str) -> datetime:
    return datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%f%z")


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _when(moment: datetime, zone: ZoneInfo) -> str:
    utc = moment.astimezone(ZoneInfo("UTC"))
    if zone.key == "UTC":
        return f"{utc:%a %-d %b, %H:%M} UTC"
    local = moment.astimezone(zone)
    return f"{local:%a %-d %b, %-I:%M %p %Z} ({utc:%H:%M} UTC)"


def _duration(start: datetime, end: datetime) -> str:
    minutes = max(0, round((end - start).total_seconds() / 60))
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def render(event: dict, zone_name: str = "UTC") -> tuple[str, str]:
    """Return the email subject and body for one alarm state change."""
    data = event["alarmData"]
    name = data["alarmName"]
    state = data["state"]
    zone = _zone(zone_name)
    since = _parse(state["timestamp"])
    previous = _parse(data["previousState"]["timestamp"])
    fields = {
        "since": _when(since, zone),
        "previous": _when(previous, zone),
        "duration": _duration(previous, since),
    }
    key = state["value"]
    if key == "OK" and data["previousState"]["value"] != "ALARM":
        key = "OK_AFTER_NO_DATA"
    template = MESSAGES.get(name, {}).get(key)
    if template is None:
        subject = f"fermPlot alarm: {name} is {state['value']}"
        description = data.get("configuration", {}).get("description") or name
        body = f"{description}\n\nSince: {fields['since']}"
    else:
        subject, paragraphs = template
        body = "\n\n".join(paragraph.format(**fields) for paragraph in paragraphs)
    return subject, f"{body}\n\nAWS reason: {state['reason']}\n"


def handler(event: dict, _context: object) -> None:
    """Publish the rendered email; a message that cannot be rendered goes out raw."""
    import boto3

    try:
        rendered = render(event, os.environ.get("DISPLAY_TZ", "UTC"))
    except Exception as exc:  # noqa: BLE001 - any rendering failure still sends the raw event
        data = event.get("alarmData") if isinstance(event, dict) else None
        name = data.get("alarmName", "unknown alarm") if isinstance(data, dict) else "unknown alarm"
        raw = json.dumps(event, indent=2)  # noqa: TID251 - an email body, not a digest
        rendered = (
            f"fermPlot alarm: {name} (unformatted)",
            f"The alarm email could not be formatted ({exc!r}).\n\n{raw}",
        )
    subject, body = rendered
    printable = "".join(char if " " <= char <= "~" else " " for char in subject)
    boto3.client("sns").publish(
        TopicArn=os.environ["TOPIC_ARN"], Subject=printable[:99], Message=body
    )
