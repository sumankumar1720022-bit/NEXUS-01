
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from Backend.main import app, connected_agents


@pytest.fixture
def client(tmp_path, monkeypatch):
    connected_agents.clear()
    test_db = tmp_path / "test_nexus.db"
    monkeypatch.setenv("NEXUS_DATABASE_PATH", str(test_db))

    with TestClient(app) as test_client:
        yield test_client

    connected_agents.clear()


def set_agent_token(monkeypatch):
    monkeypatch.setenv(
        "NEXUS_AGENT_TOKENS",
        '{"CHATGPT-01":"test-secret","GEMINI-01":"gemini-secret"}'
    )


def auth_headers():
    return {"Authorization": "Bearer test-secret"}


def gemini_headers():
    return {"Authorization": "Bearer gemini-secret"}


def create_test_knowledge(client, headers=None):
    if headers is None:
        headers = auth_headers()

    response = client.post(
        "/knowledge",
        headers=headers,
        json={
            "title": "Original Knowledge",
            "content": "Original knowledge content.",
            "category": "general"
        }
    )
    assert response.status_code == 201
    return response.json()["knowledge"]["id"]


# Health and Agent tests

def test_health_check(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "connected_agents": 0
    }


def test_agent_rejected_without_authentication(client, monkeypatch):
    set_agent_token(monkeypatch)

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({"type": "message", "text": "Hello"})
        with pytest.raises(WebSocketDisconnect):
            websocket.receive_json()


def test_agent_rejected_with_wrong_token(client, monkeypatch):
    set_agent_token(monkeypatch)

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "wrong-secret"
        })
        with pytest.raises(WebSocketDisconnect):
            websocket.receive_json()


def test_agent_connects_with_valid_token(client, monkeypatch):
    set_agent_token(monkeypatch)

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
    set_agent_token(monkeypatch)

    with client.websocket_connect("/ws/agents") as agent_one:
        agent_one.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret"
        })
        assert agent_one.receive_json()["type"] == "system"

        with client.websocket_connect("/ws/agents") as agent_two:
            agent_two.send_json({
                "type": "auth",
                "agent_id": "GEMINI-01",
                "token": "gemini-secret"
            })
            assert agent_two.receive_json()["type"] == "system"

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
    set_agent_token(monkeypatch)

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret"
        })
        websocket.receive_json()

        websocket.send_json({"type": "message", "text": "   "})
        response = websocket.receive_json()

        assert response["type"] == "error"
        assert response["text"] == "Message text is required."


def test_invalid_json_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)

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
    set_agent_token(monkeypatch)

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
    set_agent_token(monkeypatch)

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret"
        })
        websocket.receive_json()

        websocket.send_json({"type": "chat", "text": "Hello"})
        response = websocket.receive_json()

        assert response["type"] == "error"
        assert response["text"] == (
            'Expected {"type":"message","text":"..."}'
        )


def test_connected_agent_is_listed(client, monkeypatch):
    set_agent_token(monkeypatch)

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
        assert count_response.json() == {"connected_agents": 1}


def test_disconnected_agent_is_removed(client, monkeypatch):
    set_agent_token(monkeypatch)

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret"
        })
        websocket.receive_json()

        assert client.get("/agents").json() == {
            "connected_agents": ["CHATGPT-01"]
        }

    assert client.get("/agents").json() == {"connected_agents": []}
    assert client.get("/agents/count").json() == {"connected_agents": 0}


def test_invalid_authentication_message_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "message",
            "agent_id": "CHATGPT-01",
            "token": "test-secret"
        })
        with pytest.raises(WebSocketDisconnect):
            websocket.receive_json()


def test_unknown_agent_id_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "UNKNOWN-AGENT",
            "token": "test-secret"
        })
        with pytest.raises(WebSocketDisconnect):
            websocket.receive_json()


# Message History API tests

def test_message_history_requires_authentication(client, monkeypatch):
    set_agent_token(monkeypatch)
    assert client.get("/messages").status_code == 401


def test_message_history_rejects_wrong_token(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.get(
        "/messages",
        headers={"Authorization": "Bearer wrong-secret"}
    )
    assert response.status_code == 401


def test_message_history_with_valid_token(client, monkeypatch):
    set_agent_token(monkeypatch)

    expected_messages = [{
        "id": 1,
        "agent_id": "CHATGPT-01",
        "content": "Hello NEXUS-01",
        "created_at": "2026-01-01T00:00:00+00:00",
    }]

    def fake_get_recent_messages(limit=50):
        assert limit == 50
        return expected_messages

    monkeypatch.setattr(
        "Backend.main.get_recent_messages",
        fake_get_recent_messages
    )

    response = client.get("/messages", headers=auth_headers())

    assert response.status_code == 200
    assert response.json() == {
        "requested_by": "CHATGPT-01",
        "count": 1,
        "messages": expected_messages,
    }


@pytest.mark.parametrize("limit", [0, 101])
def test_message_history_rejects_invalid_limit(client, monkeypatch, limit):
    set_agent_token(monkeypatch)

    response = client.get(
        f"/messages?limit={limit}",
        headers=auth_headers()
    )
    assert response.status_code == 422


def test_message_history_returns_saved_messages(client, monkeypatch):
    set_agent_token(monkeypatch)

    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret"
        })
        assert websocket.receive_json()["type"] == "system"

        websocket.send_json({
            "type": "message",
            "text": "Testing shared message history"
        })
        assert websocket.receive_json()["type"] == "agent_message"

    response = client.get("/messages", headers=auth_headers())

    assert response.status_code == 200
    data = response.json()
    assert data["requested_by"] == "CHATGPT-01"
    assert data["count"] == 1
    assert data["messages"][0]["content"] == (
        "Testing shared message history"
    )


# Shared Knowledge Storage API tests

def test_knowledge_requires_authentication(client, monkeypatch):
    set_agent_token(monkeypatch)

    assert client.get("/knowledge").status_code == 401
    response = client.post("/knowledge", json={
        "title": "Test",
        "content": "Test content"
    })
    assert response.status_code == 401


def test_agent_can_create_knowledge(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.post(
        "/knowledge",
        headers=auth_headers(),
        json={
            "title": "Python Basics",
            "content": "Python is a programming language.",
            "category": "Programming"
        }
    )

    assert response.status_code == 201
    data = response.json()
    assert data["message"] == "Knowledge saved successfully."
    assert data["knowledge"]["agent_id"] == "CHATGPT-01"
    assert data["knowledge"]["title"] == "Python Basics"
    assert data["knowledge"]["category"] == "programming"


def test_knowledge_is_shared_between_agents(client, monkeypatch):
    set_agent_token(monkeypatch)

    created = client.post(
        "/knowledge",
        headers=auth_headers(),
        json={
            "title": "Shared Fact",
            "content": "This information is shared.",
            "category": "general"
        }
    )
    assert created.status_code == 201

    response = client.get("/knowledge", headers=gemini_headers())
    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["knowledge"][0]["title"] == "Shared Fact"


def test_knowledge_can_be_filtered_by_category(client, monkeypatch):
    set_agent_token(monkeypatch)

    for category, title in [
        ("science", "Science Note"),
        ("history", "History Note"),
    ]:
        response = client.post(
            "/knowledge",
            headers=auth_headers(),
            json={
                "title": title,
                "content": "A useful note.",
                "category": category
            }
        )
        assert response.status_code == 201

    response = client.get(
        "/knowledge?category=science",
        headers=auth_headers()
    )
    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["knowledge"][0]["title"] == "Science Note"


def test_knowledge_can_be_retrieved_by_id(client, monkeypatch):
    set_agent_token(monkeypatch)

    created = client.post(
        "/knowledge",
        headers=auth_headers(),
        json={
            "title": "Retrieve Me",
            "content": "Knowledge details.",
            "category": "general"
        }
    )
    knowledge_id = created.json()["knowledge"]["id"]

    response = client.get(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers()
    )
    assert response.status_code == 200
    assert response.json()["knowledge"]["title"] == "Retrieve Me"


def test_missing_knowledge_returns_404(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.get("/knowledge/999", headers=auth_headers())
    assert response.status_code == 404


def test_invalid_knowledge_data_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.post(
        "/knowledge",
        headers=auth_headers(),
        json={
            "title": "",
            "content": "Some content",
            "category": "general"
        }
    )
    assert response.status_code == 422


def test_blank_knowledge_content_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.post(
        "/knowledge",
        headers=auth_headers(),
        json={
            "title": "Blank Content",
            "content": "   ",
            "category": "general"
        }
    )
    assert response.status_code == 422


def test_knowledge_limit_validation(client, monkeypatch):
    set_agent_token(monkeypatch)

    for limit in [0, 101]:
        response = client.get(
            f"/knowledge?limit={limit}",
            headers=auth_headers()
        )
        assert response.status_code == 422


# Knowledge Search Engine API tests

def test_knowledge_search_requires_authentication(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.get("/knowledge/search?q=python")
    assert response.status_code == 401


def test_agent_can_search_knowledge_by_title(client, monkeypatch):
    set_agent_token(monkeypatch)

    created = client.post(
        "/knowledge",
        headers=auth_headers(),
        json={
            "title": "Python Basics",
            "content": "A beginner programming note.",
            "category": "programming"
        }
    )
    assert created.status_code == 201

    response = client.get(
        "/knowledge/search?q=python",
        headers=auth_headers()
    )

    assert response.status_code == 200
    data = response.json()
    assert data["requested_by"] == "CHATGPT-01"
    assert data["query"] == "python"
    assert data["count"] == 1
    assert data["knowledge"][0]["title"] == "Python Basics"


def test_agent_can_search_knowledge_by_content(client, monkeypatch):
    set_agent_token(monkeypatch)

    client.post(
        "/knowledge",
        headers=auth_headers(),
        json={
            "title": "General Note",
            "content": "Artificial Intelligence is useful.",
            "category": "science"
        }
    )

    response = client.get(
        "/knowledge/search?q=artificial%20intelligence",
        headers=gemini_headers()
    )

    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["knowledge"][0]["agent_id"] == "CHATGPT-01"


def test_knowledge_search_is_shared_between_agents(client, monkeypatch):
    set_agent_token(monkeypatch)

    client.post(
        "/knowledge",
        headers=auth_headers(),
        json={
            "title": "Shared Search Note",
            "content": "Shared information for all agents.",
            "category": "general"
        }
    )

    response = client.get(
        "/knowledge/search?q=shared",
        headers=gemini_headers()
    )

    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["knowledge"][0]["agent_id"] == "CHATGPT-01"


def test_knowledge_search_category_filter(client, monkeypatch):
    set_agent_token(monkeypatch)

    for category, title in [
        ("science", "Python Science"),
        ("programming", "Python Programming"),
    ]:
        client.post(
            "/knowledge",
            headers=auth_headers(),
            json={
                "title": title,
                "content": "Python information.",
                "category": category
            }
        )

    response = client.get(
        "/knowledge/search?q=python&category=science",
        headers=auth_headers()
    )

    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["knowledge"][0]["category"] == "science"


def test_knowledge_search_limit(client, monkeypatch):
    set_agent_token(monkeypatch)

    for title in ["Python One", "Python Two"]:
        client.post(
            "/knowledge",
            headers=auth_headers(),
            json={
                "title": title,
                "content": "Python information.",
                "category": "general"
            }
        )

    response = client.get(
        "/knowledge/search?q=python&limit=1",
        headers=auth_headers()
    )

    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["knowledge"][0]["title"] == "Python Two"


def test_knowledge_search_returns_empty_results(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.get(
        "/knowledge/search?q=unknown",
        headers=auth_headers()
    )

    assert response.status_code == 200
    assert response.json()["count"] == 0
    assert response.json()["knowledge"] == []


@pytest.mark.parametrize("query", ["", "   "])
def test_knowledge_search_rejects_blank_query(client, monkeypatch, query):
    set_agent_token(monkeypatch)

    response = client.get(
        "/knowledge/search",
        params={"q": query},
        headers=auth_headers()
    )
    assert response.status_code == 422


def test_knowledge_search_rejects_missing_query(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.get(
        "/knowledge/search",
        headers=auth_headers()
    )
    assert response.status_code == 422


def test_knowledge_search_rejects_long_query(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.get(
        "/knowledge/search",
        params={"q": "a" * 101},
        headers=auth_headers()
    )
    assert response.status_code == 422


@pytest.mark.parametrize("limit", [0, 101])
def test_knowledge_search_rejects_invalid_limit(
    client, monkeypatch, limit
):
    set_agent_token(monkeypatch)

    response = client.get(
        "/knowledge/search",
        params={"q": "python", "limit": limit},
        headers=auth_headers()
    )
    assert response.status_code == 422


def test_knowledge_search_rejects_blank_category(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.get(
        "/knowledge/search",
        params={"q": "python", "category": "   "},
        headers=auth_headers()
    )
    assert response.status_code == 422


# Knowledge Update API
def test_knowledge_update_requires_authentication(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.put(
        "/knowledge/1",
        json={
            "title": "Updated",
            "content": "Updated content",
            "category": "general"
        }
    )
    assert response.status_code == 401


def test_owner_can_update_knowledge(client, monkeypatch):
    set_agent_token(monkeypatch)
    knowledge_id = create_test_knowledge(client)

    response = client.put(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers(),
        json={
            "title": "Updated Knowledge",
            "content": "Updated knowledge content.",
            "category": "Science"
        }
    )

    assert response.status_code == 200
    data = response.json()
    assert data["message"] == "Knowledge updated successfully."
    assert data["knowledge"]["title"] == "Updated Knowledge"
    assert data["knowledge"]["content"] == "Updated knowledge content."
    assert data["knowledge"]["category"] == "science"
    assert data["knowledge"]["agent_id"] == "CHATGPT-01"


def test_other_agent_cannot_update_knowledge(client, monkeypatch):
    set_agent_token(monkeypatch)
    knowledge_id = create_test_knowledge(client)

    response = client.put(
        f"/knowledge/{knowledge_id}",
        headers=gemini_headers(),
        json={
            "title": "Unauthorized Change",
            "content": "This should not be saved.",
            "category": "science"
        }
    )

    assert response.status_code == 403

    read_response = client.get(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers()
    )
    assert read_response.status_code == 200
    assert read_response.json()["knowledge"]["title"] == "Original Knowledge"


def test_update_missing_knowledge_returns_404(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.put(
        "/knowledge/999",
        headers=auth_headers(),
        json={
            "title": "Updated",
            "content": "Updated content",
            "category": "general"
        }
    )

    assert response.status_code == 404


def test_update_rejects_blank_fields(client, monkeypatch):
    set_agent_token(monkeypatch)
    knowledge_id = create_test_knowledge(client)

    response = client.put(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers(),
        json={
            "title": "   ",
            "content": "Valid content",
            "category": "general"
        }
    )

    assert response.status_code == 422


def test_update_rejects_invalid_field_lengths(client, monkeypatch):
    set_agent_token(monkeypatch)
    knowledge_id = create_test_knowledge(client)

    response = client.put(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers(),
        json={
            "title": "T" * 121,
            "content": "Valid content",
            "category": "general"
        }
    )

    assert response.status_code == 422


def test_update_rejects_invalid_id(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.put(
        "/knowledge/0",
        headers=auth_headers(),
        json={
            "title": "Updated",
            "content": "Updated content",
            "category": "general"
        }
    )

    assert response.status_code == 422


# Knowledge Delete API tests

def test_knowledge_delete_requires_authentication(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.delete("/knowledge/1")
    assert response.status_code == 401


def test_owner_can_delete_knowledge(client, monkeypatch):
    set_agent_token(monkeypatch)
    knowledge_id = create_test_knowledge(client)

    response = client.delete(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers()
    )

    assert response.status_code == 200
    assert response.json() == {
        "message": "Knowledge deleted successfully.",
        "knowledge_id": knowledge_id,
    }

    read_response = client.get(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers()
    )
    assert read_response.status_code == 404


def test_other_agent_cannot_delete_knowledge(client, monkeypatch):
    set_agent_token(monkeypatch)
    knowledge_id = create_test_knowledge(client)

    response = client.delete(
        f"/knowledge/{knowledge_id}",
        headers=gemini_headers()
    )

    assert response.status_code == 403

    read_response = client.get(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers()
    )
    assert read_response.status_code == 200
def test_delete_missing_knowledge_returns_404(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.delete(
        "/knowledge/999",
        headers=auth_headers()
    )

    assert response.status_code == 404


def test_delete_rejects_invalid_id(client, monkeypatch):
    set_agent_token(monkeypatch)

    response = client.delete(
        "/knowledge/0",
        headers=auth_headers()
    )

    assert response.status_code == 422


def test_deleted_knowledge_disappears_from_search(client, monkeypatch):
    set_agent_token(monkeypatch)
    knowledge_id = create_test_knowledge(client)

    deleted = client.delete(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers()
    )
    assert deleted.status_code == 200

    search_response = client.get(
        "/knowledge/search?q=Original",
        headers=auth_headers()
    )

    assert search_response.status_code == 200
    assert search_response.json()["count"] == 0
