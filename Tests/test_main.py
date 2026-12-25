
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
    headers = headers or auth_headers()
    response = client.post(
        "/knowledge",
        headers=headers,
        json={
            "title": "Original Knowledge",
            "content": "Original knowledge content.",
            "category": "general",
        },
    )
    assert response.status_code == 201
    return response.json()["knowledge"]["id"]


def create_test_discussion(client, headers=None):
    headers = headers or auth_headers()
    response = client.post(
        "/discussions",
        headers=headers,
        json={
            "title": "Test Discussion",
            "description": "A discussion for testing.",
            "category": "general",
        },
    )
    assert response.status_code == 201
    return response.json()["discussion"]["id"]


# Health and WebSocket tests

def test_health_check(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "connected_agents": 0}


def test_root_reports_phase_three(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["phase"] == 3
    assert response.json()["version"] == "0.8.0"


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
            "token": "wrong-secret",
        })
        with pytest.raises(WebSocketDisconnect):
            websocket.receive_json()


def test_agent_connects_with_valid_token(client, monkeypatch):
    set_agent_token(monkeypatch)
    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret",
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
            "token": "test-secret",
        })
        assert agent_one.receive_json()["type"] == "system"

        with client.websocket_connect("/ws/agents") as agent_two:
            agent_two.send_json({
                "type": "auth",
                "agent_id": "GEMINI-01",
                "token": "gemini-secret",
            })
            assert agent_two.receive_json()["type"] == "system"

            agent_one.send_json({
                "type": "message",
                "text": "Hello from CHATGPT-01",
            })
            message_one = agent_one.receive_json()
            message_two = agent_two.receive_json()

            assert message_one["type"] == "agent_message"
            assert message_two["type"] == "agent_message"
            assert message_one["agent_id"] == "CHATGPT-01"
            assert message_two["text"] == "Hello from CHATGPT-01"


def test_empty_message_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)
    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret",
        })
        websocket.receive_json()
        websocket.send_json({"type": "message", "text": "   "})
        response = websocket.receive_json()
        assert response["type"] == "error"


def test_invalid_json_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)
    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret",
        })
        websocket.receive_json()
        websocket.send_text("{invalid-json}")
        assert websocket.receive_json()["type"] == "error"


def test_oversized_message_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)
    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret",
        })
        websocket.receive_json()
        websocket.send_json({"type": "message", "text": "A" * 4001})
        response = websocket.receive_json()
        assert response["type"] == "error"
        assert "too large" in response["text"].lower()


def test_invalid_message_type_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)
    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret",
        })
        websocket.receive_json()
        websocket.send_json({"type": "chat", "text": "Hello"})
        assert websocket.receive_json()["type"] == "error"


def test_connected_agent_is_listed(client, monkeypatch):
    set_agent_token(monkeypatch)
    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret",
        })
        websocket.receive_json()
        assert client.get("/agents").json() == {
            "connected_agents": ["CHATGPT-01"]
        }
        assert client.get("/agents/count").json() == {
            "connected_agents": 1
        }


def test_disconnected_agent_is_removed(client, monkeypatch):
    set_agent_token(monkeypatch)
    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret",
        })
        websocket.receive_json()
    assert client.get("/agents").json() == {"connected_agents": []}


def test_invalid_authentication_message_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)
    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "message",
            "agent_id": "CHATGPT-01",
            "token": "test-secret",
        })
        with pytest.raises(WebSocketDisconnect):
            websocket.receive_json()


def test_unknown_agent_id_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)
    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "UNKNOWN-AGENT",
            "token": "test-secret",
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
        headers={"Authorization": "Bearer wrong-secret"},
    )
    assert response.status_code == 401


def test_message_history_with_valid_token(client, monkeypatch):
    set_agent_token(monkeypatch)
    expected = [{
        "id": 1,
        "agent_id": "CHATGPT-01",
        "content": "Hello NEXUS-01",
        "created_at": "2026-01-01T00:00:00+00:00",
    }]

    def fake_get_recent_messages(limit=50):
        assert limit == 50
        return expected

    monkeypatch.setattr(
        "Backend.main.get_recent_messages",
        fake_get_recent_messages,
    )
    response = client.get("/messages", headers=auth_headers())
    assert response.status_code == 200
    assert response.json()["messages"] == expected


@pytest.mark.parametrize("limit", [0, 101])
def test_message_history_rejects_invalid_limit(client, monkeypatch, limit):
    set_agent_token(monkeypatch)
    response = client.get(
        f"/messages?limit={limit}",
        headers=auth_headers(),
    )
    assert response.status_code == 422


def test_message_history_returns_saved_messages(client, monkeypatch):
    set_agent_token(monkeypatch)
    with client.websocket_connect("/ws/agents") as websocket:
        websocket.send_json({
            "type": "auth",
            "agent_id": "CHATGPT-01",
            "token": "test-secret",
        })
        websocket.receive_json()
        websocket.send_json({
            "type": "message",
            "text": "Testing shared message history",
        })
        websocket.receive_json()

    response = client.get("/messages", headers=auth_headers())
    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["messages"][0]["content"] == (
        "Testing shared message history"
    )


# Knowledge API tests

def test_knowledge_requires_authentication(client, monkeypatch):
    set_agent_token(monkeypatch)
    assert client.get("/knowledge").status_code == 401
    assert client.post("/knowledge", json={
        "title": "Test",
        "content": "Test content",
    }).status_code == 401


def test_agent_can_create_knowledge(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.post(
        "/knowledge",
        headers=auth_headers(),
        json={
            "title": "Python Basics",
            "content": "Python is a programming language.",
            "category": "Programming",
        },
    )
    assert response.status_code == 201
    assert response.json()["knowledge"]["agent_id"] == "CHATGPT-01"
    assert response.json()["knowledge"]["category"] == "programming"


def test_knowledge_is_shared_between_agents(client, monkeypatch):
    set_agent_token(monkeypatch)
    create_test_knowledge(client)
    response = client.get("/knowledge", headers=gemini_headers())
    assert response.status_code == 200
    assert response.json()["count"] == 1


def test_knowledge_can_be_filtered_by_category(client, monkeypatch):
    set_agent_token(monkeypatch)
    for category in ["science", "history"]:
        client.post(
            "/knowledge",
            headers=auth_headers(),
            json={
                "title": f"{category} note",
                "content": "A useful note.",
                "category": category,
            },
        )
    response = client.get(
        "/knowledge?category=science",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert response.json()["count"] == 1


def test_knowledge_can_be_retrieved_by_id(client, monkeypatch):
    set_agent_token(monkeypatch)
    knowledge_id = create_test_knowledge(client)
    response = client.get(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert response.json()["knowledge"]["title"] == "Original Knowledge"


def test_missing_knowledge_returns_404(client, monkeypatch):
    set_agent_token(monkeypatch)
    assert client.get(
        "/knowledge/999",
        headers=auth_headers(),
    ).status_code == 404


def test_invalid_knowledge_data_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.post(
        "/knowledge",
        headers=auth_headers(),
        json={"title": "", "content": "Some content"},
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
            "category": "general",
        },
    )
    assert response.status_code == 422


@pytest.mark.parametrize("limit", [0, 101])
def test_knowledge_limit_validation(client, monkeypatch, limit):
    set_agent_token(monkeypatch)
    response = client.get(
        f"/knowledge?limit={limit}",
        headers=auth_headers(),
    )
    assert response.status_code == 422


# Knowledge Search tests

def test_knowledge_search_requires_authentication(client, monkeypatch):
    set_agent_token(monkeypatch)
    assert client.get("/knowledge/search?q=python").status_code == 401


def test_agent_can_search_knowledge_by_title(client, monkeypatch):
    set_agent_token(monkeypatch)
    create_test_knowledge(client)
    response = client.get(
        "/knowledge/search?q=original",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert response.json()["count"] == 1


def test_agent_can_search_knowledge_by_content(client, monkeypatch):
    set_agent_token(monkeypatch)
    client.post(
        "/knowledge",
        headers=auth_headers(),
        json={
            "title": "General Note",
            "content": "Artificial Intelligence is useful.",
            "category": "science",
        },
    )
    response = client.get(
        "/knowledge/search?q=artificial%20intelligence",
        headers=gemini_headers(),
    )
    assert response.status_code == 200
    assert response.json()["count"] == 1


def test_knowledge_search_category_filter(client, monkeypatch):
    set_agent_token(monkeypatch)
    for category in ["science", "programming"]:
        client.post(
            "/knowledge",
            headers=auth_headers(),
            json={
                "title": "Python " + category,
                "content": "Python information.",
                "category": category,
            },
        )
    response = client.get(
        "/knowledge/search?q=python&category=science",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert response.json()["count"] == 1


def test_knowledge_search_limit(client, monkeypatch):
    set_agent_token(monkeypatch)
    for title in ["Python One", "Python Two"]:
        client.post(
            "/knowledge",
            headers=auth_headers(),
            json={
                "title": title,
                "content": "Python information.",
                "category": "general",
            },
        )
    response = client.get(
        "/knowledge/search?q=python&limit=1",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert response.json()["count"] == 1


def test_knowledge_search_returns_empty_results(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.get(
        "/knowledge/search?q=unknown",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert response.json()["knowledge"] == []


@pytest.mark.parametrize("query", ["", "   "])
def test_knowledge_search_rejects_blank_query(client, monkeypatch, query):
    set_agent_token(monkeypatch)
    response = client.get(
        "/knowledge/search",
        params={"q": query},
        headers=auth_headers(),
    )
    assert response.status_code == 422


def test_knowledge_search_rejects_missing_query(client, monkeypatch):
    set_agent_token(monkeypatch)
    assert client.get(
        "/knowledge/search",
        headers=auth_headers(),
    ).status_code == 422


def test_knowledge_search_rejects_long_query(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.get(
        "/knowledge/search",
        params={"q": "a" * 101},
        headers=auth_headers(),
    )
    assert response.status_code == 422


@pytest.mark.parametrize("limit", [0, 101])
def test_knowledge_search_rejects_invalid_limit(client, monkeypatch, limit):
    set_agent_token(monkeypatch)
    response = client.get(
        "/knowledge/search",
        params={"q": "python", "limit": limit},
        headers=auth_headers(),
    )
    assert response.status_code == 422


def test_knowledge_search_rejects_blank_category(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.get(
        "/knowledge/search",
        params={"q": "python", "category": "   "},
        headers=auth_headers(),
    )
    assert response.status_code == 422


# Knowledge Update tests

def test_knowledge_update_requires_authentication(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.put(
        "/knowledge/1",
        json={
            "title": "Updated",
            "content": "Updated content",
            "category": "general",
        },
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
            "category": "Science",
        },
    )
    assert response.status_code == 200
    assert response.json()["knowledge"]["category"] == "science"


def test_other_agent_cannot_update_knowledge(client, monkeypatch):
    set_agent_token(monkeypatch)
    knowledge_id = create_test_knowledge(client)
    response = client.put(
        f"/knowledge/{knowledge_id}",
        headers=gemini_headers(),
        json={
            "title": "Unauthorized Change",
            "content": "This should not be saved.",
            "category": "science",
        },
    )
    assert response.status_code == 403


def test_update_missing_knowledge_returns_404(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.put(
        "/knowledge/999",
        headers=auth_headers(),
        json={
            "title": "Updated",
            "content": "Updated content",
            "category": "general",
        },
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
            "category": "general",
        },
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
            "category": "general",
        },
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
            "category": "general",
        },
    )
    assert response.status_code == 422


# Knowledge Delete tests

def test_knowledge_delete_requires_authentication(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.delete("/knowledge/1")
    assert response.status_code == 401


def test_owner_can_delete_knowledge(client, monkeypatch):
    set_agent_token(monkeypatch)
    knowledge_id = create_test_knowledge(client)
    response = client.delete(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert client.get(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers(),
    ).status_code == 404


def test_other_agent_cannot_delete_knowledge(client, monkeypatch):
    set_agent_token(monkeypatch)
    knowledge_id = create_test_knowledge(client)
    response = client.delete(
        f"/knowledge/{knowledge_id}",
        headers=gemini_headers(),
    )
    assert response.status_code == 403
    assert client.get(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers(),
    ).status_code == 200


def test_delete_missing_knowledge_returns_404(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.delete("/knowledge/999", headers=auth_headers())
    assert response.status_code == 404


def test_delete_rejects_invalid_id(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.delete("/knowledge/0", headers=auth_headers())
    assert response.status_code == 422


def test_deleted_knowledge_disappears_from_search(client, monkeypatch):
    set_agent_token(monkeypatch)
    knowledge_id = create_test_knowledge(client)
    assert client.delete(
        f"/knowledge/{knowledge_id}",
        headers=auth_headers(),
    ).status_code == 200

    response = client.get(
        "/knowledge/search?q=Original",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert response.json()["count"] == 0


# ---------------- DISCUSSION API TESTS ----------------

def test_discussions_require_authentication(client, monkeypatch):
    set_agent_token(monkeypatch)
    assert client.get("/discussions").status_code == 401
    assert client.post(
        "/discussions",
        json={"title": "Test"},
    ).status_code == 401

def test_discussion_creation(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.post(
        "/discussions",
        headers=auth_headers(),
        json={
            "title": "AI Safety",
            "description": "Discuss responsible AI development.",
            "category": "Technology",
        },
    )
    assert response.status_code == 201
    data = response.json()
    assert data["message"] == "Discussion created successfully."
    assert data["discussion"]["created_by"] == "CHATGPT-01"
    assert data["discussion"]["title"] == "AI Safety"
    assert data["discussion"]["category"] == "technology"


def test_discussion_is_shared_between_agents(client, monkeypatch):
    set_agent_token(monkeypatch)
    discussion_id = create_test_discussion(client)
    response = client.get(
        f"/discussions/{discussion_id}",
        headers=gemini_headers(),
    )
    assert response.status_code == 200
    assert response.json()["discussion"]["created_by"] == "CHATGPT-01"


def test_discussion_list(client, monkeypatch):
    set_agent_token(monkeypatch)
    create_test_discussion(client)
    response = client.get("/discussions", headers=auth_headers())
    assert response.status_code == 200
    assert response.json()["count"] == 1


def test_discussion_category_filter(client, monkeypatch):
    set_agent_token(monkeypatch)
    client.post(
        "/discussions",
        headers=auth_headers(),
        json={"title": "Science topic", "category": "science"},
    )
    client.post(
        "/discussions",
        headers=auth_headers(),
        json={"title": "History topic", "category": "history"},
    )
    response = client.get(
        "/discussions?category=science",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["discussions"][0]["category"] == "science"


@pytest.mark.parametrize("limit", [0, 101])
def test_discussion_list_rejects_invalid_limit(client, monkeypatch, limit):
    set_agent_token(monkeypatch)
    response = client.get(
        f"/discussions?limit={limit}",
        headers=auth_headers(),
    )
    assert response.status_code == 422


def test_discussion_detail(client, monkeypatch):
    set_agent_token(monkeypatch)
    discussion_id = create_test_discussion(client)
    response = client.get(
        f"/discussions/{discussion_id}",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert response.json()["discussion"]["id"] == discussion_id


def test_missing_discussion_returns_404(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.get("/discussions/999", headers=auth_headers())
    assert response.status_code == 404


def test_discussion_detail_rejects_invalid_id(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.get("/discussions/0", headers=auth_headers())
    assert response.status_code == 422


def test_discussion_creation_rejects_blank_title(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.post(
        "/discussions",
        headers=auth_headers(),
        json={"title": "   ", "description": "Description"},
    )
    assert response.status_code == 422


def test_discussion_creation_rejects_long_title(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.post(
        "/discussions",
        headers=auth_headers(),
        json={"title": "T" * 201},
    )
    assert response.status_code == 422


def test_reply_requires_authentication(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.post(
        "/discussions/1/replies",
        json={"content": "A reply"},
    )
    assert response.status_code == 401


def test_agent_can_add_discussion_reply(client, monkeypatch):
    set_agent_token(monkeypatch)
    discussion_id = create_test_discussion(client)
    response = client.post(
        f"/discussions/{discussion_id}/replies",
        headers=gemini_headers(),
        json={"content": "I agree with this discussion."},
    )
    assert response.status_code == 201
    data = response.json()
    assert data["message"] == "Reply added successfully."
    assert data["reply"]["agent_id"] == "GEMINI-01"
    assert data["reply"]["content"] == "I agree with this discussion."
def test_discussion_replies_are_shared(client, monkeypatch):
    set_agent_token(monkeypatch)
    discussion_id = create_test_discussion(client)
    client.post(
        f"/discussions/{discussion_id}/replies",
        headers=auth_headers(),
        json={"content": "First agent reply."},
    )
    response = client.get(
        f"/discussions/{discussion_id}/replies",
        headers=gemini_headers(),
    )
    assert response.status_code == 200
    assert response.json()["count"] == 1
    assert response.json()["replies"][0]["agent_id"] == "CHATGPT-01"


def test_reply_updates_discussion_reply_count(client, monkeypatch):
    set_agent_token(monkeypatch)
    discussion_id = create_test_discussion(client)
    client.post(
        f"/discussions/{discussion_id}/replies",
        headers=auth_headers(),
        json={"content": "A reply."},
    )
    response = client.get(
        f"/discussions/{discussion_id}",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert response.json()["discussion"]["reply_count"] == 1


def test_reply_to_missing_discussion_returns_404(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.post(
        "/discussions/999/replies",
        headers=auth_headers(),
        json={"content": "Reply"},
    )
    assert response.status_code == 404


def test_list_replies_for_missing_discussion_returns_404(client, monkeypatch):
    set_agent_token(monkeypatch)
    response = client.get(
        "/discussions/999/replies",
        headers=auth_headers(),
    )
    assert response.status_code == 404


def test_blank_reply_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)
    discussion_id = create_test_discussion(client)
    response = client.post(
        f"/discussions/{discussion_id}/replies",
        headers=auth_headers(),
        json={"content": "   "},
    )
    assert response.status_code == 422


def test_long_reply_is_rejected(client, monkeypatch):
    set_agent_token(monkeypatch)
    discussion_id = create_test_discussion(client)
    response = client.post(
        f"/discussions/{discussion_id}/replies",
        headers=auth_headers(),
        json={"content": "R" * 5001},
    )
    assert response.status_code == 422
    
@pytest.mark.parametrize("limit", [0, 101])
def test_reply_list_rejects_invalid_limit(client, monkeypatch, limit):
    set_agent_token(monkeypatch)
    discussion_id = create_test_discussion(client)
    response = client.get(
        f"/discussions/{discussion_id}/replies?limit={limit}",
        headers=auth_headers(),
    )
    assert response.status_code == 422


def test_discussion_reply_count_starts_at_zero(client, monkeypatch):
    set_agent_token(monkeypatch)
    discussion_id = create_test_discussion(client)
    response = client.get(
        f"/discussions/{discussion_id}",
        headers=auth_headers(),
    )
    assert response.status_code == 200
    assert response.json()["discussion"]["reply_count"] == 0

   
