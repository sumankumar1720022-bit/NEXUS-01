
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from Backend.main import app

client = TestClient(app)


def test_health_check():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "connected_agents": 0
    }


def test_agent_rejected_without_authentication(monkeypatch):
    monkeypatch.setenv(
        "NEXUS_AGENT_TOKENS",
        '{"CHATGPT-01":"test-secret"}'
    )

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "message",
            "text": "Hello"
        })

        with pytest.raises(WebSocketDisconnect):
            websocket.receive_json()


def test_agent_rejected_with_wrong_token(monkeypatch):
    monkeypatch.setenv(
        "NEXUS_AGENT_TOKENS",
        '{"CHATGPT-01":"correct-secret"}'
    )

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "wrong-secret"
        })

        with pytest.raises(WebSocketDisconnect):
            websocket.receive_json()


def test_agent_connects_with_valid_token(monkeypatch):
    monkeypatch.setenv(
        "NEXUS_AGENT_TOKENS",
        '{"CHATGPT-01":"test-secret"}'
    )

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret"
        })

        response = websocket.receive_json()

        assert response["type"] == "system"
        assert response["agent_id"] == "CHATGPT-01"
