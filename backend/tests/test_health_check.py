"""Tests for the health check endpoint."""

from unittest.mock import MagicMock

from sqlalchemy.exc import SQLAlchemyError

from app.db.database import get_db


def _override_db(session):
    """Build a dependency override that yields a mocked DB session."""

    def _get_db():
        yield session

    return _get_db


def _get_app():
    """Import the FastAPI app lazily to preserve test fixture setup."""
    from app.main import app

    return app


def test_health_check_verifies_database_connectivity(client):
    app = _get_app()
    mock_db = MagicMock()
    app.dependency_overrides[get_db] = _override_db(mock_db)

    try:
        response = client.get("/health")
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "database": "connected"}
    mock_db.execute.assert_called_once()
    assert str(mock_db.execute.call_args.args[0]) == "SELECT 1"


def test_health_check_reports_database_failure(client):
    app = _get_app()
    mock_db = MagicMock()
    mock_db.execute.side_effect = SQLAlchemyError("database unavailable")
    app.dependency_overrides[get_db] = _override_db(mock_db)

    try:
        response = client.get("/health")
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 503
    assert response.json() == {"status": "unhealthy", "database": "disconnected"}
