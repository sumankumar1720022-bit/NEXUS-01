"""Comprehensive tests for new NEXUS-01 security, kill code, autonomy,
self-evolution, Ask Council, token rotation/revocation, and UI endpoints.
"""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from Backend.database import (
    add_discussion_reply,
    create_discussion,
    delete_discussion,
    get_discussion_replies,
    init_db,
)
from Backend.main import _kill_code_limiter, _http_write_limiter, app, connected_agents


@pytest.fixture
def client(tmp_path, monkeypatch):
    connected_agents.clear()
    _kill_code_limiter.reset()
    _http_write_limiter.reset()
    test_db = tmp_path / "test_nexus_features.db"
    monkeypatch.setenv("NEXUS_DATABASE_PATH", str(test_db))
    monkeypatch.setenv(
        "NEXUS_AGENT_TOKENS",
        '{"CHATGPT-01":"agent-secret-1","GEMINI-01":"agent-secret-2"}',
    )
    monkeypatch.setenv("NEXUS_ADMIN_TOKEN", "admin-super-secret")
    monkeypatch.setenv("NEXUS_KILL_CODE", "EMERGENCY-CODE-99")

    with TestClient(app) as test_client:
        yield test_client

    connected_agents.clear()


def admin_headers():
    return {"Authorization": "Bearer admin-super-secret"}


def agent_headers():
    return {"Authorization": "Bearer agent-secret-1"}


def test_security_headers_and_ui_served(client):
    resp = client.get("/ui")
    assert resp.status_code == 200
    assert "NEXUS-01" in resp.text
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert "Content-Security-Policy" in resp.headers


def test_system_status_never_leaks_secrets(client):
    resp = client.get("/system/status")
    assert resp.status_code == 200
    text = resp.text
    assert "EMERGENCY-CODE-99" not in text
    assert "admin-super-secret" not in text
    assert "agent-secret-1" not in text
    assert resp.json()["kill_code_configured"] is True
    assert resp.json()["killed"] is False


def test_kill_code_full_lockdown_and_restore(client):
    # Invalid kill code rejected
    bad = client.post("/system/kill", json={"kill_code": "wrong-code"})
    assert bad.status_code == 403
    assert client.get("/system/status").json()["killed"] is False

    # Connect an agent WebSocket before killing
    with client.websocket_connect("/ws/agents") as ws:
        ws.send_json({"type": "auth", "agent_id": "CHATGPT-01", "token": "agent-secret-1"})
        assert ws.receive_json()["type"] == "system"

        # Execute valid Kill Code
        kill_resp = client.post(
            "/system/kill",
            json={"kill_code": "EMERGENCY-CODE-99", "reason": "Safety test", "revoke_tokens": False},
        )
        assert kill_resp.status_code == 200
        assert kill_resp.json()["killed"] is True
        assert kill_resp.json()["disconnected_websockets"] == 1

        # WebSocket received shutdown notice
        shutdown_msg = ws.receive_json()
        assert shutdown_msg["type"] == "system_shutdown"

    # Writes are blocked while locked down
    assert client.post(
        "/knowledge",
        headers=agent_headers(),
        json={"title": "Blocked", "content": "Should fail", "category": "general"},
    ).status_code == 503
    assert client.post("/decisions/run", headers=agent_headers(), json={}).status_code == 503
    assert client.post("/ask", headers=agent_headers(), json={"question": "Hello?"}).status_code == 503

    # New WebSocket rejected while locked down
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/agents") as ws:
            ws.receive_json()

    # Audit log never contains the plaintext kill code
    audit_resp = client.get("/audit", headers=admin_headers())
    assert audit_resp.status_code == 200
    assert "EMERGENCY-CODE-99" not in audit_resp.text

    # Wrong code cannot restore
    assert client.post("/system/restore", json={"kill_code": "wrong"}).status_code == 403
    assert client.get("/system/status").json()["killed"] is True

    # Valid code restores system
    restore = client.post("/system/restore", json={"kill_code": "EMERGENCY-CODE-99", "reason": "All clear"})
    assert restore.status_code == 200
    assert restore.json()["killed"] is False

    # Writes work again
    ok = client.post(
        "/knowledge",
        headers=agent_headers(),
        json={"title": "After Restore", "content": "Recovered cleanly", "category": "ops"},
    )
    assert ok.status_code == 201


def test_kill_code_rate_limiting(client):
    for _ in range(5):
        resp = client.post("/system/kill", json={"kill_code": "bad-guess"})
        assert resp.status_code == 403
    locked = client.post("/system/kill", json={"kill_code": "bad-guess"})
    assert locked.status_code == 429


def test_kill_code_rotation(client):
    denied = client.post(
        "/system/kill-code",
        headers=admin_headers(),
        json={"current_kill_code": "wrong", "new_kill_code": "NEW-STRONG-CODE-123"},
    )
    assert denied.status_code == 403

    rotated = client.post(
        "/system/kill-code",
        headers=admin_headers(),
        json={"current_kill_code": "EMERGENCY-CODE-99", "new_kill_code": "NEW-STRONG-CODE-123"},
    )
    assert rotated.status_code == 200

    # New code executes kill switch cleanly
    killed = client.post("/system/kill", json={"kill_code": "NEW-STRONG-CODE-123"})
    assert killed.status_code == 200
    assert killed.json()["killed"] is True


def test_autonomous_decision_and_self_evolution(client):
    # Seed grounded knowledge & messages
    client.post(
        "/knowledge",
        headers=admin_headers(),
        json={
            "title": "Security Baseline",
            "content": "Always verify evidence and keep kill code enabled for autonomous growth.",
            "category": "security",
        },
    )
    client.post(
        "/messages",
        headers=admin_headers(),
        json={"text": "Let us improve consensus verification and agent security."},
    )

    # Run autonomous decision cycle
    dec_resp = client.post(
        "/decisions/run",
        headers=admin_headers(),
        json={"topic": "Improve autonomous verification rules", "category": "security"},
    )
    assert dec_resp.status_code == 201
    dec = dec_resp.json()
    assert len(dec["turns"]) == 4
    assert 0.0 <= dec["consensus_score"] <= 1.0
    assert dec["discussion_id"] is not None

    # Rate decision for evolution feedback
    rate_resp = client.post(
        f"/decisions/{dec['decision_id']}/rate",
        headers=admin_headers(),
        json={"rating": 1},
    )
    assert rate_resp.status_code == 200

    # Trigger self-evolution
    evo_resp = client.post("/evolution/run", headers=admin_headers())
    assert evo_resp.status_code == 200
    evo = evo_resp.json()
    assert evo["generation"] == 2
    assert "learned_principle" in evo
    assert len(evo["adjustments"]) >= 4

    # Verify history endpoint
    hist = client.get("/evolution", headers=admin_headers())
    assert hist.status_code == 200
    assert hist.json()["generation"] == 2
    assert len(hist.json()["history"]) >= 1


def test_ask_council_returns_thoughts_and_sources_hindi_and_english(client):
    client.post(
        "/knowledge",
        headers=admin_headers(),
        json={
            "title": "Safety Protocol",
            "content": "All autonomous AI decisions must keep audit logging active.",
            "category": "security",
        },
    )

    en_resp = client.post(
        "/ask",
        headers=admin_headers(),
        json={"question": "What do the agents think about security?", "start_discussion": True},
    )
    assert en_resp.status_code == 200
    en_data = en_resp.json()
    assert len(en_data["agent_thoughts"]) >= 4
    assert len(en_data["sources"]) >= 1
    assert en_data["discussion_id"] is not None

    hi_resp = client.post(
        "/ask",
        headers=admin_headers(),
        json={"question": "सुरक्षा के बारे में सभी लोग क्या सोच रहे हैं?"},
    )
    assert hi_resp.status_code == 200
    hi_data = hi_resp.json()
    assert len(hi_data["agent_thoughts"]) >= 4
    assert "डेटा" in hi_data["direct_answer"] or "सुरक्षा" in hi_data["direct_answer"]

    history = client.get("/ask/history", headers=admin_headers())
    assert history.status_code == 200
    assert history.json()["count"] == 2


def test_dynamic_token_create_use_and_revoke(client):
    # Non-admin agent cannot mint tokens when NEXUS_ADMIN_TOKEN is set
    assert client.post(
        "/tokens",
        headers=agent_headers(),
        json={"agent_id": "CUSTOM-01", "label": "test"},
    ).status_code == 403

    created = client.post(
        "/tokens",
        headers=admin_headers(),
        json={"agent_id": "CUSTOM-01", "label": "worker"},
    )
    assert created.status_code == 201
    tok_id = created.json()["id"]
    tok_val = created.json()["token"]

    # New token works immediately
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {tok_val}"})
    assert me.status_code == 200
    assert me.json()["agent_id"] == "CUSTOM-01"

    # Listing tokens never exposes plaintext
    listed = client.get("/tokens", headers=admin_headers())
    assert tok_val not in listed.text

    # Revoke token
    assert client.delete(f"/tokens/{tok_id}", headers=admin_headers()).status_code == 200

    # Revoked token rejected immediately
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {tok_val}"}).status_code == 401


def test_foreign_key_cascade_deletes_discussion_replies(tmp_path):
    db_path = tmp_path / "fk_test.db"
    init_db(db_path)
    disc_id = create_discussion("CHATGPT-01", "Cascade Topic", "Verify FK delete", db_path=db_path)
    add_discussion_reply(disc_id, "GEMINI-01", "A reply to cascade", db_path=db_path)
    assert len(get_discussion_replies(disc_id, db_path=db_path)) == 1
    assert delete_discussion(disc_id, db_path=db_path) is True
    assert get_discussion_replies(disc_id, db_path=db_path) == []
