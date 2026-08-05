import pytest
from fastapi.testclient import TestClient

from app.main import app

@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c

def test_health_check(client):
    """GET /api/v1/health should return healthy status."""
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] in ("healthy", "degraded")
    assert "version" in data


def test_root_redirect(client):
    """GET / should send portfolio visitors directly to the UI."""
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/ui/"


def test_create_repository_invalid_url(client):
    """POST /api/v1/repositories with non-GitHub URL should fail."""
    response = client.post(
        "/api/v1/repositories",
        json={
            "repo_url": "https://gitlab.com/user/repo",
            "branch": "main",
        },
    )
    assert response.status_code == 422  # Validation error


def test_create_repository_missing_url(client):
    """POST /api/v1/repositories without repo_url should fail."""
    response = client.post(
        "/api/v1/repositories",
        json={"branch": "main"},
    )
    assert response.status_code == 422


def test_get_repository_not_found(client):
    """GET /api/v1/repositories/99999 should return 404."""
    from unittest.mock import patch, MagicMock
    with patch("sqlalchemy.ext.asyncio.AsyncSession.execute") as mock_exec:
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = None
        mock_exec.return_value = mock_res
        response = client.get("/api/v1/repositories/99999")
        assert response.status_code == 404


def test_delete_repository_not_found(client):
    """DELETE /api/v1/repositories/99999 should return 404."""
    from unittest.mock import patch, MagicMock
    with patch("sqlalchemy.ext.asyncio.AsyncSession.execute") as mock_exec:
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = None
        mock_exec.return_value = mock_res
        response = client.delete("/api/v1/repositories/99999")
        assert response.status_code == 404


def test_list_repositories(client):
    """GET /api/v1/repositories should return a list."""
    from unittest.mock import patch, MagicMock
    with patch("sqlalchemy.ext.asyncio.AsyncSession.execute") as mock_exec:
        mock_count = MagicMock()
        mock_count.scalar.return_value = 0
        mock_items = MagicMock()
        mock_items.scalars.return_value.all.return_value = []
        mock_exec.side_effect = [mock_count, mock_items]

        response = client.get("/api/v1/repositories")
        assert response.status_code == 200
        data = response.json()
        assert "total" in data
        assert "repositories" in data
        assert isinstance(data["repositories"], list)

def test_update_repository_not_found(client):
    """PUT /api/v1/repositories/99999 should return 404."""
    from unittest.mock import patch, MagicMock
    with patch("sqlalchemy.ext.asyncio.AsyncSession.execute") as mock_exec:
        mock_res = MagicMock()
        mock_res.scalar_one_or_none.return_value = None
        mock_exec.return_value = mock_res
        response = client.put(
            "/api/v1/repositories/99999",
            json={"action": "reanalyze"}
        )
        assert response.status_code == 404


def test_public_demo_blocks_repository_mutations(client, monkeypatch):
    """A portfolio deployment must preserve its curated repository index."""
    from app.config import settings

    monkeypatch.setattr(settings, "DEMO_READ_ONLY", True)
    response = client.delete("/api/v1/repositories/1")

    assert response.status_code == 403
    assert response.json()["detail"]["error"] == "Public demo is read-only"
