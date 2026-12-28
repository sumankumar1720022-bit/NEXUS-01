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
from Backend.main import (
    _auth_fail_limiter,
    _http_write_limiter,
    _kill_code_limiter,
    app,
    connected_agents,
)
from Backend.security import clear_github_token_cache


@pytest.fixture
def client(tmp_path, monkeypatch):
    connected_agents.clear()
    _kill_code_limiter.reset()
    _http_write_limiter.reset()
    _auth_fail_limiter.reset()
    clear_github_token_cache()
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
    clear_github_token_cache()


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


def test_kill_code_rotation_invalidates_env_code(client):
    rotated = client.post(
        "/system/kill-code",
        headers=admin_headers(),
        json={"current_kill_code": "EMERGENCY-CODE-99", "new_kill_code": "ROTATED-CODE-2026"},
    )
    assert rotated.status_code == 200

    # Old env NEXUS_KILL_CODE must no longer work after rotation
    old_attempt = client.post("/system/kill", json={"kill_code": "EMERGENCY-CODE-99"})
    assert old_attempt.status_code == 403
    assert client.get("/system/status").json()["killed"] is False

    # New rotated code works for both kill and restore
    killed = client.post("/system/kill", json={"kill_code": "ROTATED-CODE-2026"})
    assert killed.status_code == 200
    assert killed.json()["killed"] is True

    # Old env code must also be rejected on restore
    assert client.post("/system/restore", json={"kill_code": "EMERGENCY-CODE-99"}).status_code == 403
    assert client.get("/system/status").json()["killed"] is True

    restored = client.post("/system/restore", json={"kill_code": "ROTATED-CODE-2026"})
    assert restored.status_code == 200
    assert restored.json()["killed"] is False


def test_websocket_broadcasts_persisted_message_id(client):
    with client.websocket_connect("/ws/agents") as ws:
        ws.send_json({"type": "auth", "agent_id": "CHATGPT-01", "token": "agent-secret-1"})
        assert ws.receive_json()["type"] == "system"

        ws.send_json({"type": "message", "text": "Hello with persisted id"})
        broadcast = ws.receive_json()
        assert broadcast["type"] == "agent_message"
        assert isinstance(broadcast.get("id"), int)
        assert broadcast["id"] >= 1
        assert broadcast["agent_id"] == "CHATGPT-01"
        assert broadcast["text"] == "Hello with persisted id"

    history = client.get("/messages", headers=agent_headers())
    assert history.status_code == 200
    assert any(m["id"] == broadcast["id"] for m in history.json()["messages"])


def test_admin_can_update_and_delete_other_agent_knowledge(client):
    created = client.post(
        "/knowledge",
        headers=agent_headers(),
        json={"title": "Agent Note", "content": "Original content", "category": "ops"},
    )
    assert created.status_code == 201
    kid = created.json()["knowledge"]["id"]

    # Another non-admin agent is still blocked
    other_headers = {"Authorization": "Bearer agent-secret-2"}
    assert client.put(
        f"/knowledge/{kid}",
        headers=other_headers,
        json={"title": "Hijack", "content": "Nope", "category": "ops"},
    ).status_code == 403
    assert client.delete(f"/knowledge/{kid}", headers=other_headers).status_code == 403

    # Operator Admin can update and delete any knowledge item
    upd = client.put(
        f"/knowledge/{kid}",
        headers=admin_headers(),
        json={"title": "Admin Revised", "content": "Updated by operator", "category": "security"},
    )
    assert upd.status_code == 200
    assert upd.json()["knowledge"]["title"] == "Admin Revised"

    deleted = client.delete(f"/knowledge/{kid}", headers=admin_headers())
    assert deleted.status_code == 200
    assert client.get(f"/knowledge/{kid}", headers=admin_headers()).status_code == 404


def test_ask_council_supports_hinglish(client):
    client.post(
        "/knowledge",
        headers=admin_headers(),
        json={
            "title": "Suraksha Guidelines",
            "content": "Kill code aur audit log hamesha active rehna chahiye.",
            "category": "security",
        },
    )
    resp = client.post(
        "/ask",
        headers=admin_headers(),
        json={"question": "Suraksha ke bare mein sab log kya soch rahe hain?"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["language"] == "hinglish"
    assert len(data["agent_thoughts"]) >= 4
    assert "data" in data["direct_answer"].lower()
    assert any("suraksha" in t["thought"].lower() or "hisaab" in t["thought"].lower() for t in data["agent_thoughts"])


def test_self_healing_recovers_corrupted_state(client):
    from Backend.database import get_connection

    # Inject recoverable anomalies directly into SQLite
    with get_connection() as conn:
        conn.execute("UPDATE agents SET fitness_score = 9.9, decision_weight = 0.01 WHERE agent_id = 'GEMINI-01'")
        conn.execute(
            "INSERT INTO decisions (topic, category, context, initiated_by, status, outcome, created_at) "
            "VALUES ('Stuck Topic', 'ops', '', 'NEXUS-CORE', 'deliberating', '', '2026-01-01T00:00:00Z')"
        )
        conn.execute("DELETE FROM system_state WHERE key = 'max_debate_turns'")

    heal = client.post("/system/self-heal", headers=admin_headers())
    assert heal.status_code == 200
    report = heal.json()
    assert report["status"] == "healed"
    assert report["issues_found"] >= 3
    assert report["issues_fixed"] >= 3
    assert report["details"]["integrity_ok"] is True

    # Subsequent check is cleanly healthy
    again = client.post("/system/self-heal", headers=admin_headers())
    assert again.status_code == 200
    assert again.json()["status"] == "healthy"
    assert again.json()["issues_found"] == 0

    # Healing history recorded
    events = client.get("/system/healing", headers=admin_headers())
    assert events.status_code == 200
    assert events.json()["count"] >= 2


def test_autonomous_goals_crud(client):
    created = client.post(
        "/goals",
        headers=admin_headers(),
        json={"title": "Strengthen offline reasoning", "description": "Improve evidence citations", "priority": 1},
    )
    assert created.status_code == 201
    goal_id = created.json()["goal"]["id"]
    assert created.json()["goal"]["status"] == "active"

    listed = client.get("/goals", headers=admin_headers())
    assert listed.status_code == 200
    assert any(g["id"] == goal_id for g in listed.json()["goals"])

    patched = client.patch(
        f"/goals/{goal_id}",
        headers=admin_headers(),
        json={"progress": 100},
    )
    assert patched.status_code == 200
    assert patched.json()["goal"]["status"] == "completed"
    assert patched.json()["goal"]["progress"] == 100

    deleted = client.delete(f"/goals/{goal_id}", headers=admin_headers())
    assert deleted.status_code == 200
    assert all(g["id"] != goal_id for g in client.get("/goals", headers=admin_headers()).json()["goals"])


def test_full_ai_cycle_advances_goal_and_heals(client):
    resp = client.post("/autonomy/cycle", headers=admin_headers(), json={"force_evolve": True})
    assert resp.status_code == 201
    data = resp.json()
    assert data["goal_auto_created"] is True
    assert data["goal"]["progress"] >= 25
    assert data["decision"]["decision_id"] >= 1
    assert data["healing"]["status"] in ("healthy", "healed")
    assert data["evolution"] is not None
    assert data["evolution"]["generation"] >= 2


def test_pwa_routes_and_apk_download(client):
    m1 = client.get("/manifest.webmanifest")
    assert m1.status_code == 200
    assert m1.json()["short_name"] == "NEXUS-01"
    assert "manifest+json" in m1.headers.get("content-type", "")

    m2 = client.get("/manifest.json")
    assert m2.status_code == 200

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert "CACHE_NAME" in sw.text

    icon192 = client.get("/icons/icon-192.png")
    assert icon192.status_code == 200
    assert icon192.content[:8] == b"\x89PNG\r\n\x1a\n"

    icon512 = client.get("/icons/icon-512.png")
    assert icon512.status_code == 200
    assert icon512.content[:8] == b"\x89PNG\r\n\x1a\n"

    # Reject path traversal on icon endpoint
    assert client.get("/icons/..%2Fapp.js").status_code in (400, 404)

    apk = client.get("/downloads/nexus-01.apk")
    assert apk.status_code == 200
    assert apk.content[:2] == b"PK"
    assert "android.package-archive" in apk.headers.get("content-type", "")


def test_token_normalization_accepts_common_copy_paste_artifacts(client):
    for raw in [
        '  admin-super-secret  ',
        '"admin-super-secret"',
        "'admin-super-secret'",
        'NEXUS_ADMIN_TOKEN=admin-super-secret',
        'Bearer admin-super-secret',
    ]:
        resp = client.get("/auth/me", headers={"Authorization": f"Bearer {raw}"})
        assert resp.status_code == 200, f"Failed for {raw!r}: {resp.text}"
        data = resp.json()
        assert data["is_admin"] is True
        assert data["agent_id"] == "OPERATOR"
        assert resp.headers.get("cache-control") == "no-store"


def test_live_env_file_reload_accepts_updated_admin_token(client, tmp_path, monkeypatch):
    from Backend.security import record_initial_env_mtime

    env_file = tmp_path / ".env"
    env_file.write_text("NEXUS_ADMIN_TOKEN=old-file-token\n", encoding="utf-8-sig")
    monkeypatch.setenv("NEXUS_ENV_FILE", str(env_file))
    record_initial_env_mtime(env_file)

    # Simulate editing .env after server startup with a new mtime
    import os
    env_file.write_text('export NEXUS_ADMIN_TOKEN="rotated-live-token"\n', encoding="utf-8-sig")
    stat = env_file.stat()
    os.utime(env_file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000))

    resp = client.get("/auth/me", headers={"Authorization": "Bearer rotated-live-token"})
    assert resp.status_code == 200
    assert resp.json()["is_admin"] is True
    assert resp.json()["auth_method"] == "admin_env"


def test_github_admin_token_verification_and_ws_access(client, monkeypatch):
    fake_owner_pat = "ghp_" + "A" * 36
    fake_other_pat = "github_pat_" + "B" * 30
    fake_bad_pat = "ghp_" + "C" * 36
    calls = []

    def fake_gh_get(url, token, timeout=8.0):
        calls.append(url)
        if token == fake_owner_pat:
            return 200, {"login": "sumankumar1720022-bit"}
        if token == fake_other_pat:
            if url.endswith("/user"):
                return 200, {"login": "random-stranger"}
            return 200, {"owner": {"login": "sumankumar1720022-bit"}, "permissions": {"admin": False}}
        if token == fake_bad_pat:
            return 401, {"message": "Bad credentials"}
        raise OSError("network unreachable")

    monkeypatch.setenv("NEXUS_GITHUB_REPO", "sumankumar1720022-bit/NEXUS-01")
    monkeypatch.setattr("Backend.security._github_api_get_json", fake_gh_get)

    # /system/status exposes repo link without secrets
    st = client.get("/system/status")
    assert st.status_code == 200
    assert st.json()["github_auth_enabled"] is True
    assert st.json()["github_repo"] == "sumankumar1720022-bit/NEXUS-01"
    assert fake_owner_pat not in st.text

    # Valid owner GitHub token grants Admin access & writes secret-free audit log
    ok = client.get("/auth/me?refresh=1", headers={"Authorization": f"Bearer {fake_owner_pat}"})
    assert ok.status_code == 200
    assert ok.json()["is_admin"] is True
    assert ok.json()["agent_id"] == "OPERATOR"
    assert ok.json()["auth_method"] == "github"
    assert ok.json()["github_user"] == "sumankumar1720022-bit"

    # Admin-only endpoints work with GitHub-verified token
    audit = client.get("/audit", headers={"Authorization": f"Bearer {fake_owner_pat}"})
    assert audit.status_code == 200
    assert fake_owner_pat not in audit.text
    assert any(l["event_type"] == "github_admin_login" for l in audit.json()["logs"])

    # WebSocket Live Room accepts GitHub-verified OPERATOR token
    with client.websocket_connect("/ws/agents") as ws:
        ws.send_json({"type": "auth", "agent_id": "OPERATOR", "token": fake_owner_pat})
        assert ws.receive_json()["type"] == "system"

    # Unauthorized GitHub account is denied with 403
    denied = client.get("/auth/me?refresh=1", headers={"Authorization": f"Bearer {fake_other_pat}"})
    assert denied.status_code == 403
    assert "random-stranger" in denied.json()["detail"]

    # Expired/invalid GitHub token returns 401 with helpful message
    bad = client.get("/auth/me?refresh=1", headers={"Authorization": f"Bearer {fake_bad_pat}"})
    assert bad.status_code == 401
    assert "GitHub rejected" in bad.json()["detail"]

    # Unreachable GitHub returns 503
    unreachable = client.get("/auth/me?refresh=1", headers={"Authorization": "Bearer ghp_" + "D" * 36})
    assert unreachable.status_code == 503
    assert "Could not reach GitHub" in unreachable.json()["detail"]

    # Non-GitHub local tokens must never trigger GitHub API calls
    calls_before = len(calls)
    local_bad = client.get("/auth/me", headers={"Authorization": "Bearer nx_not_valid_local"})
    assert local_bad.status_code == 401
    assert len(calls) == calls_before


def test_chatgpt_style_chat_sessions_and_autonomous_replies(client):
    # Unauthenticated requests rejected
    assert client.post("/chat", json={"message": "Hello"}).status_code == 401
    assert client.get("/chat/sessions").status_code == 401

    # Greeting + auto-session creation in Council mode
    r1 = client.post(
        "/chat",
        headers=admin_headers(),
        json={"message": "Hello!", "model_id": "COUNCIL", "use_memory": True},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    sid = d1["session"]["id"]
    assert d1["user_message"]["role"] == "user"
    assert d1["assistant_message"]["role"] == "assistant"
    assert d1["reply"]["agent_id"] == "NEXUS-COUNCIL"
    assert len(d1["reply"]["agent_thoughts"]) >= 4

    # Safe arithmetic calculation inside the same session
    r2 = client.post(
        "/chat",
        headers=admin_headers(),
        json={"message": "What is 25 * 4 + 10?", "session_id": sid, "model_id": "GEMINI-01"},
    )
    assert r2.status_code == 200
    assert "110" in r2.json()["reply"]["content"]
    assert r2.json()["reply"]["agent_id"] == "GEMINI-01"

    # Hinglish status query
    r3 = client.post(
        "/chat",
        headers=admin_headers(),
        json={"message": "Aaj ka system status aur goals kya hain?", "session_id": sid, "model_id": "CLAUDE-01"},
    )
    assert r3.status_code == 200
    assert r3.json()["reply"]["language"] == "hinglish"
    assert "NEXUS-01" in r3.json()["reply"]["content"]

    # Session history contains all 6 persisted messages (3 user + 3 assistant)
    hist = client.get(f"/chat/sessions/{sid}", headers=admin_headers())
    assert hist.status_code == 200
    assert len(hist.json()["messages"]) == 6

    # Non-admin agent cannot read or delete another owner's chat session
    assert client.get(f"/chat/sessions/{sid}", headers=agent_headers()).status_code == 403
    assert client.delete(f"/chat/sessions/{sid}", headers=agent_headers()).status_code == 403

    # Kill Code blocks /chat writes with 503
    assert client.post("/system/kill", json={"kill_code": "EMERGENCY-CODE-99"}).status_code == 200
    assert client.post("/chat", headers=admin_headers(), json={"message": "Blocked?"}).status_code == 503
    assert client.post("/system/restore", json={"kill_code": "EMERGENCY-CODE-99"}).status_code == 200

    # Owner/admin can delete session (cascade deletes messages)
    assert client.delete(f"/chat/sessions/{sid}", headers=admin_headers()).status_code == 200
    assert client.get(f"/chat/sessions/{sid}", headers=admin_headers()).status_code == 404


def test_live_room_optional_auto_reply_http_and_ws(client):
    # HTTP POST /messages with auto_reply=true produces an autonomous AI reply
    resp = client.post(
        "/messages",
        headers=admin_headers(),
        json={"text": "@claude Is security active?", "auto_reply": True},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["auto_reply"]["agent_id"] == "CLAUDE-01"
    assert data["auto_reply"]["auto_reply"] is True

    # WebSocket with auto_reply=true broadcasts user message + AI reply
    with client.websocket_connect("/ws/agents") as ws:
        ws.send_json({"type": "auth", "agent_id": "CHATGPT-01", "token": "agent-secret-1"})
        assert ws.receive_json()["type"] == "system"

        ws.send_json({"type": "message", "text": "2 + 2?", "auto_reply": True})
        user_evt = ws.receive_json()
        assert user_evt["agent_id"] == "CHATGPT-01"
        ai_evt = ws.receive_json()
        assert ai_evt["auto_reply"] is True
        assert "4" in ai_evt["text"]


def test_chat_math_helper_blocks_unsafe_expressions():
    from Backend.autonomy import _try_safe_math

    assert "42" in (_try_safe_math("6 * 7") or "")
    assert "1,024" in (_try_safe_math("2^10") or "")
    assert _try_safe_math("1 / 0") is None
    assert _try_safe_math("__import__('os').system('ls')") is None
    assert _try_safe_math("9999999**999") is None

