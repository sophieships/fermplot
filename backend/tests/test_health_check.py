"""Tests for the health check endpoint."""

import pytest
from sqlalchemy.orm import Session


@pytest.mark.integration
def test_health_check_verifies_database_connectivity(requires_postgres, client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "database": "connected"}


def test_health_check_reports_database_failure(client, api_client):
    api_client(db=Session(), client=client)

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "unhealthy", "database": "disconnected"}


def test_the_api_root_reports_that_the_service_is_running(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {"message": "FermPlot API is running"}
