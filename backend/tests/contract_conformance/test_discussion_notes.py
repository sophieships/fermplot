"""Golden responses for discussion threads and note command receipts."""

import pytest

from tests.contract_conformance._harness import (
    authorized_headers,
    operation_key,
    operations,
    refusal,
    registered,
    send,
)

pytestmark = pytest.mark.integration

NOTES = "/api/notes/{subject}/{subject_id}"
NOTE = NOTES + "/{note_id}"


@pytest.mark.parametrize("operation", [registered(op) for op in operations(tag="notes")])
def test_missing_experiment(operation, series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    bodies = {
        "post": {"text": "Check the pump"},
        "patch": {"text": "Pump recalibrated", "edited_at": None},
    }
    kwargs = {"body": bodies[operation.method]} if operation.body else {}
    response = send(
        client, headers, operation_key(operation), path={"subject": "experiment"}, **kwargs
    )
    assert refusal(response) == (404, "not_found")


def test_run_note_receipts_identify_the_listed_note(series_study, authed_client):
    client = authed_client(series_study)
    headers = authorized_headers(series_study.actor)
    path = {"subject": "run", "subject_id": series_study.run_ids[0]}
    body = {"text": "Foam appeared", "time_hours": 14}
    created = send(client, headers, f"POST {NOTES}", path=path, body=body)
    assert created.status_code == 200, created.text
    note_id = created.json()["result"]["id"]
    item = {**path, "note_id": note_id}

    listed = send(client, headers, f"GET {NOTES}", path=path)
    assert listed.status_code == 200, listed.text
    (note,) = listed.json()
    assert (note["id"], note["text"], note["time_hours"]) == (note_id, body["text"], 14)

    edit = {"text": "Foam reached the probe", "edited_at": note["edited_at"]}
    edited = send(client, headers, f"PATCH {NOTE}", path=item, body=edit)
    removed = send(client, headers, f"DELETE {NOTE}", path=item)
    for response in (edited, removed):
        assert response.status_code == 200, response.text
        assert response.json()["result"]["id"] == note_id
