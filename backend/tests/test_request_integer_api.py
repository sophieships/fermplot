"""JSON integer validation through metric create and update."""

import pytest

from tests.factories.platform_admins import commit_platform_admin

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("method,success", [("POST", 201), ("PUT", 200)])
def test_sub_metric_priority_refuses_boolean_but_accepts_whole_float(
    requires_postgres, api_client, method, success
):
    client = api_client(principal=commit_platform_admin("Platform Admin"))
    path = "/api/metrics"
    body = {"display_name": "Sub-metric priority"}
    if method == "PUT":
        created = client.post(path, json=body)
        assert created.status_code == 201, created.text
        path += f"/{created.json()['code']}"

    sub_metric = {"code": "glucose", "priority": True}
    body["sub_metrics"] = [sub_metric]
    refused = client.request(method, path, json=body)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"][0]["loc"] == ["body", "sub_metrics", 0, "priority"]

    sub_metric["priority"] = 1.0
    accepted = client.request(method, path, json=body)
    assert accepted.status_code == success, accepted.text
    assert accepted.json()["sub_metrics"][0]["priority"] == 1
