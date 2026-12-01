from backend.app.main import app
from fastapi.testclient import TestClient


client = TestClient(app, client=("127.0.0.1", 50000))


def test_health_returns_ok() -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "CodePilot AI"
    assert body["environment"] == "local"