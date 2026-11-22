"""Tests for the health check endpoint."""

from unittest.mock import MagicMock

from sqlalchemy.exc import SQLAlchemyError



def test_health_check_verifies_database_connectivity(client, api_client):
    mock_db = MagicMock()
    api_client(db=mock_db, client=client)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "database": "connected"}
    mock_db.execute.assert_called_once()
    assert str(mock_db.execute.call_args.args[0]) == "SELECT 1"


def test_health_check_reports_database_failure(client, api_client):
    mock_db = MagicMock()
    mock_db.execute.side_effect = SQLAlchemyError("database unavailable")
    api_client(db=mock_db, client=client)

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "unhealthy", "database": "disconnected"}


def test_the_api_root_reports_that_the_service_is_running(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {"message": "FermPlot API is running"}
