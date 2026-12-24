
from fastapi.testclient import TestClient

from Backend.main import app

client = TestClient(app)


def test_health_check():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "connected_agents": 0
    }
