from app.main import app
from fastapi.testclient import TestClient


def test_liveness() -> None:
    response = TestClient(app).get("/api/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
