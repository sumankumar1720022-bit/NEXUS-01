
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from Backend.main import app, connected_agents


@pytest.fixture
def client(tmp_path, monkeypatch):
    connected_agents.clear()

    test_db = tmp_path / "test_nexus.db"
    monkeypatch.setenv(
        "NEXUS_DATABASE_PATH",
        str(test_db)
    )

    with TestClient(app) as test_client:
        yield test_client

    connected_agents.clear()


def test_health_check(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "connected_agents": 0
    }


def test_agent_rejected_without_authentication(client, monkeypatch):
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


def test_agent_rejected_with_wrong_token(client, monkeypatch):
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


def test_agent_connects_with_valid_token(client, monkeypatch):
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


def test_two_agents_can_exchange_messages(client, monkeypatch):
    monkeypatch.setenv(
        "NEXUS_AGENT_TOKENS",
        '{"CHATGPT-01":"secret-one","GEMINI-01":"secret-two"}'
    )

    with client.websocket_connect("/ws/agents") as agent_one:
        agent_one.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "secret-one"
        })

        auth_one = agent_one.receive_json()
        assert auth_one["type"] == "system"

        with client.websocket_connect("/ws/agents") as agent_two:
            agent_two.send_json({
                "type": "auth",
                "agent_id": "GEMINI-01",
                "token": "secret-two"
            })

            auth_two = agent_two.receive_json()
            assert auth_two["type"] == "system"

            agent_one.send_json({
                "type": "message",
                "text": "Hello from CHATGPT-01"
            })

            message_one = agent_one.receive_json()
            message_two = agent_two.receive_json()

            assert message_one["type"] == "agent_message"
            assert message_two["type"] == "agent_message"

            assert message_one["agent_id"] == "CHATGPT-01"
            assert message_two["agent_id"] == "CHATGPT-01"

            assert message_one["text"] == "Hello from CHATGPT-01"
            assert message_two["text"] == "Hello from CHATGPT-01"


def test_empty_message_is_rejected(client, monkeypatch):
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

        websocket.receive_json()

        websocket.send_json({
            "type": "message",
            "text": "   "
        })

        response = websocket.receive_json()

        assert response["type"] == "error"
        assert response["text"] == "Message text is required."


def test_invalid_json_is_rejected(client, monkeypatch):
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

        websocket.receive_json()
        websocket.send_text("{invalid-json}")

        response = websocket.receive_json()

        assert response["type"] == "error"
        assert response["text"] == "Send valid JSON."


def test_oversized_message_is_rejected(client, monkeypatch):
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

        websocket.receive_json()

        websocket.send_json({
            "type": "message",
            "text": "A" * 4001
        })

        response = websocket.receive_json()

        assert response["type"] == "error"
        assert response["text"] == (
            "Message too large. Maximum is 4000 characters."
        )


def test_invalid_message_type_is_rejected(client, monkeypatch):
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

        websocket.receive_json()

        websocket.send_json({
            "type": "chat",
            "text": "Hello"
        })

        response = websocket.receive_json()

        assert response["type"] == "error"
        assert response["text"] == (
            'Expected {"type":"message","text":"..."}'
        )


def test_connected_agent_is_listed(client, monkeypatch):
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

        websocket.receive_json()

        response = client.get("/agents")

        assert response.status_code == 200
        assert response.json() == {
            "connected_agents": ["CHATGPT-01"]
        }

        count_response = client.get("/agents/count")

        assert count_response.status_code == 200
        assert count_response.json() == {
            "connected_agents": 1
        }


def test_disconnected_agent_is_removed(client, monkeypatch):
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

        websocket.receive_json()

        response = client.get("/agents")
        assert response.json() == {
            "connected_agents": ["CHATGPT-01"]
        }

    response = client.get("/agents")

    assert response.status_code == 200
    assert response.json() == {
        "connected_agents": []
    }

    count_response = client.get("/agents/count")

    assert count_response.json() == {
        "connected_agents": 0
    }


def test_invalid_authentication_message_is_rejected(client, monkeypatch):
    monkeypatch.setenv(
        "NEXUS_AGENT_TOKENS",
        '{"CHATGPT-01":"test-secret"}'
    )

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "message",
            "agent_id": "CHATGPT-01",
            "token": "test-secret"
        })

        with pytest.raises(WebSocketDisconnect):
            websocket.receive_json()


def test_unknown_agent_id_is_rejected(client, monkeypatch):
    monkeypatch.setenv(
        "NEXUS_AGENT_TOKENS",
        '{"CHATGPT-01":"test-secret"}'
    )

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "UNKNOWN-AGENT",
            "token": "test-secret"
        })

        with pytest.raises(WebSocketDisconnect):
            websocket.receive_json()


# Phase 2: Message History API tests

def test_message_history_requires_authentication(client, monkeypatch):
    monkeypatch.setenv(
        "NEXUS_AGENT_TOKENS",
        '{"CHATGPT-01":"test-secret"}'
    )

    response = client.get("/messages")

    assert response.status_code == 401


def test_message_history_rejects_wrong_token(client, monkeypatch):
    monkeypatch.setenv(
        "NEXUS_AGENT_TOKENS",
        '{"CHATGPT-01":"correct-secret"}'
    )

    response = client.get(
        "/messages",
        headers={"Authorization": "Bearer wrong-secret"}
    )

    assert response.status_code == 401


def test_message_history_with_valid_token(client, monkeypatch):
    monkeypatch.setenv(
        "NEXUS_AGENT_TOKENS",
        '{"CHATGPT-01":"test-secret"}'
    )

    expected_messages = [
        {
            "id": 1,
            "agent_id": "CHATGPT-01",
            "content": "Hello NEXUS-01",
            "created_at": "2026-01-01T00:00:00+00:00",
        }
    ]

    def fake_get_recent_messages(limit=50):
        assert limit == 50
        return expected_messages

    monkeypatch.setattr(
        "Backend.main.get_recent_messages",
        fake_get_recent_messages
    )

    response = client.get(
        "/messages",
        headers={"Authorization": "Bearer test-secret"}
    )

    assert response.status_code == 200
    assert response.json() == {
        "requested_by": "CHATGPT-01",
        "count": 1,
        "messages": expected_messages,
    }


@pytest.mark.parametrize("limit", [0, 101])
def test_message_history_rejects_invalid_limit(
    client,
    monkeypatch,
    limit
):
    monkeypatch.setenv(
        "NEXUS_AGENT_TOKENS",
        '{"CHATGPT-01":"test-secret"}'
    )

    response = client.get(
        f"/messages?limit={limit}",
        headers={"Authorization": "Bearer test-secret"}
    )

    assert response.status_code == 422


def test_message_history_returns_saved_messages(client, monkeypatch):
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

        auth_response = websocket.receive_json()
        assert auth_response["type"] == "system"

        websocket.send_json({
            "type": "message",
            "text": "Testing shared message history"
        })

        message_response = websocket.receive_json()

        assert message_response["type"] == "agent_message"

    response = client.get(
        "/messages",
        headers={"Authorization": "Bearer test-secret"}
    )

    assert response.status_code == 200

    data = response.json()

    assert data["requested_by"] == "CHATGPT-01"
    assert data["count"] == 1
    assert data["messages"][0]["content"] == (
        "Testing shared message history"
    )
