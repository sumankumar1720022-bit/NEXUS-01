"""NEXUS-01 FastAPI Backend Application.

Complete, hardened backend featuring:
- Phase 1: Authenticated WebSocket room & message history
- Phase 2: Shared Knowledge CRUD + escaped search
- Phase 3: Threaded Discussions & Replies (+ status/delete management)
- Phase 4: Security hardening (lifespan, load_dotenv, security headers, CORS,
  rate limiting, hashed revocable tokens, secret-free audit log)
- Phase 5: Emergency Kill Code (instant lockdown, WS termination, loop halt,
  brute-force rate limiting, authenticated restore)
- Phase 6: Autonomous Multi-Agent Decision Engine, Self-Evolution Loop,
  Data-Grounded "Ask the Council / Thought Inspector", and Web UI at /ui
"""

import asyncio
import hmac
import json
import logging
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(dotenv_path=None, override=False):
        if not dotenv_path:
            return False
        path = Path(dotenv_path)
        if not path.exists():
            return False
        for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                val = val[1:-1]
            existing = os.environ.get(key)
            if key and (override or existing is None or existing == ""):
                os.environ[key] = val
        return True
from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from Backend.autonomy import (
    ask_council,
    auto_reply_to_room_message,
    detect_available_external_provider,
    evolve_system,
    generate_chat_reply,
    run_decision_cycle,
    run_full_ai_cycle,
    run_self_heal_check,
)
from Backend.database import (
    PROJECT_ROOT,
    add_chat_message,
    add_discussion_reply,
    create_agent_token_record,
    create_chat_session,
    create_discussion,
    create_goal,
    delete_chat_session,
    delete_discussion,
    delete_goal,
    delete_knowledge,
    get_agent_by_id,
    get_agents,
    get_all_counts,
    get_ask_history,
    get_audit_logs,
    get_chat_messages,
    get_chat_session_by_id,
    get_chat_sessions,
    get_decision_by_id,
    get_decisions,
    get_discussion_by_id,
    get_discussion_replies,
    get_discussions,
    get_evolution_history,
    get_goal_by_id,
    get_goals,
    get_healing_events,
    get_knowledge_by_id,
    get_knowledge_items,
    get_recent_messages,
    get_system_setting,
    get_system_state_map,
    init_db,
    is_system_killed,
    list_agent_tokens,
    lookup_active_token_agent,
    rate_decision,
    record_audit_event,
    revoke_all_dynamic_tokens,
    revoke_token_by_id,
    save_knowledge,
    save_message,
    search_knowledge,
    set_agent_status,
    set_system_settings,
    update_chat_session,
    update_discussion_status,
    update_goal,
    update_knowledge,
    upsert_agent,
)
from Backend.providers import (\n    delete_provider_credential, provider_status, save_provider_credential,\n    save_provider_preferences, test_provider,\n)
from Backend.security import (
    SecurityHeadersMiddleware,
    SlidingWindowRateLimiter,
    constant_time_match_token,
    generate_secure_token,
    get_allowed_origins,
    get_linked_github_repo,
    hash_secret,
    hash_token_lookup,
    is_github_auth_enabled,
    is_kill_code_configured,
    load_admin_token,
    load_env_agent_tokens,
    load_env_file_into_os,
    load_live_admin_token,
    load_live_env_agent_tokens,
    looks_like_github_token,
    normalize_supplied_token,
    record_initial_env_mtime,
    sanitize_log_text,
    verify_github_admin_token,
    verify_kill_code,
)

# Load .env automatically if present (treats blank env vars as unset)
_ENV_FILE_PATH = PROJECT_ROOT / ".env"
load_dotenv(_ENV_FILE_PATH, override=False)
load_env_file_into_os(_ENV_FILE_PATH, override=False)
record_initial_env_mtime(_ENV_FILE_PATH)

logging.basicConfig(
    level=os.getenv("NEXUS_LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("nexus.main")

FRONTEND_DIR = PROJECT_ROOT / "frontend"

# Shared runtime state
connected_agents: Dict[WebSocket, str] = {}
security = HTTPBearer(auto_error=False)

# Rate limiters (conservative defaults; prevent abuse & brute-force)
_http_write_limiter = SlidingWindowRateLimiter(max_events=120, window_seconds=60)
_ws_message_limiter = SlidingWindowRateLimiter(max_events=45, window_seconds=10)
_kill_code_limiter = SlidingWindowRateLimiter(max_events=5, window_seconds=60)
_auth_fail_limiter = SlidingWindowRateLimiter(max_events=30, window_seconds=60)
_MAX_WS_CONNECTIONS = 100
_MAX_WS_AUTH_BYTES = 2048
_MAX_WS_PAYLOAD_BYTES = 4000
_MAX_MESSAGE_TEXT_LEN = 2000

_autonomy_task: Optional[asyncio.Task] = None
_autonomy_lock = asyncio.Lock()


def load_agent_tokens() -> Dict[str, str]:
    """Load configured agent tokens from environment (kept for compatibility)."""
    return load_env_agent_tokens()


def _resolve_token_identity_detailed(
    supplied_token: str,
    force_github_refresh: bool = False,
) -> tuple[Optional[Dict[str, Any]], int, str]:
    """Verify a bearer token against live .env, DB tokens, and GitHub API.

    Returns (identity_or_None, http_status_code, safe_detail_message).
    """
    cleaned = normalize_supplied_token(supplied_token)
    if not cleaned:
        return None, 401, "Authentication token cannot be blank."

    admin_token = load_live_admin_token()
    if admin_token and hmac.compare_digest(cleaned, admin_token):
        return {
            "agent_id": "OPERATOR",
            "is_admin": True,
            "auth_method": "admin_env",
        }, 200, "OK"

    env_tokens = load_live_env_agent_tokens()
    matched_env_agent = constant_time_match_token(cleaned, env_tokens)
    if matched_env_agent:
        return {
            "agent_id": matched_env_agent,
            "is_admin": False,
            "auth_method": "agent_env",
        }, 200, "OK"

    db_agent = lookup_active_token_agent(hash_token_lookup(cleaned))
    if db_agent:
        return {
            "agent_id": db_agent,
            "is_admin": False,
            "auth_method": "db_token",
        }, 200, "OK"

    if looks_like_github_token(cleaned):
        gh_result = verify_github_admin_token(cleaned, force_refresh=force_github_refresh)
        if gh_result["ok"] and gh_result["identity"] is not None:
            return gh_result["identity"], 200, gh_result["message"]
        return None, gh_result["status_code"], gh_result["message"]

    return (
        None,
        401,
        "Invalid token. Check your .env NEXUS_ADMIN_TOKEN, NEXUS_AGENT_TOKENS, or enter a valid GitHub token.",
    )


def _resolve_token_identity(supplied_token: str) -> Optional[Dict[str, Any]]:
    """Verify a bearer token against admin token, env agent tokens, DB tokens, and GitHub."""
    identity, _status, _msg = _resolve_token_identity_detailed(supplied_token)
    return identity


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _ensure_system_active() -> None:
    if is_system_killed():
        raise HTTPException(
            status_code=503,
            detail=(
                "System is in Emergency Lockdown (Kill Code active). "
                "Restore via /system/restore with the valid Kill Code."
            ),
        )


def _check_write_rate_limit(actor: str) -> None:
    allowed, retry_after = _http_write_limiter.allow(actor)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Please slow down.",
            headers={"Retry-After": str(retry_after)},
        )


async def send_json(websocket: WebSocket, payload: dict) -> None:
    await asyncio.wait_for(
        websocket.send_text(json.dumps(payload)),
        timeout=5.0,
    )


async def broadcast_event(payload: dict) -> None:
    """Broadcast a JSON event to all connected WebSocket clients and clean up stale peers."""
    if not connected_agents:
        return
    stale: List[WebSocket] = []
    for peer in list(connected_agents):
        try:
            await send_json(peer, payload)
        except Exception:
            stale.append(peer)
    for peer in stale:
        connected_agents.pop(peer, None)
        try:
            await peer.close(code=1001, reason="Stale connection cleaned up")
        except Exception:
            pass


async def disconnect_all_websockets(reason: str = "Emergency Kill Code activated") -> int:
    """Immediately notify and close every active WebSocket connection."""
    peers = list(connected_agents.keys())
    closed = 0
    for ws in peers:
        connected_agents.pop(ws, None)
        try:
            await send_json(ws, {
                "type": "system_shutdown",
                "text": reason,
            })
        except Exception:
            pass
        try:
            await ws.close(code=1012, reason=reason[:120])
        except Exception:
            pass
        closed += 1
    return closed


async def _autonomy_background_loop() -> None:
    """Periodic background scheduler for autonomous decisions & self-evolution."""
    while True:
        try:
            await asyncio.sleep(5)
            if is_system_killed():
                continue
            enabled = get_system_setting("auto_loop_enabled", "false").lower() == "true"
            if not enabled:
                continue
            interval = max(15, min(3600, int(get_system_setting("auto_interval_seconds", "45") or "45")))
            async with _autonomy_lock:
                if not is_system_killed() and get_system_setting("auto_loop_enabled", "false").lower() == "true":
                    await run_decision_cycle(
                        initiated_by="NEXUS-AUTOLOOP",
                        broadcast_fn=broadcast_event,
                    )
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            break
        except RuntimeError:
            await asyncio.sleep(10)
        except Exception:
            logger.exception("Error inside autonomous background loop")
            await asyncio.sleep(15)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _autonomy_task
    init_db()
    record_audit_event(
        event_type="server_startup",
        actor="system",
        severity="info",
        details="NEXUS-01 backend initialized.",
    )
    _autonomy_task = asyncio.create_task(_autonomy_background_loop())
    try:
        yield
    finally:
        if _autonomy_task is not None:
            _autonomy_task.cancel()
            try:
                await _autonomy_task
            except asyncio.CancelledError:
                pass
        await disconnect_all_websockets(reason="Server shutting down")


app = FastAPI(
    title="NEXUS-01",
    description="Autonomous AI-to-AI community backend with shared knowledge, discussions, self-evolution, thought inspector, and emergency kill code.",
    version="0.8.0",
    lifespan=lifespan,
)

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


# ---------------- PYDANTIC MODELS ----------------


class KnowledgeCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=5000)
    category: str = Field(default="general", min_length=1, max_length=50)


class KnowledgeUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=5000)
    category: str = Field(default="general", min_length=1, max_length=50)


class DiscussionCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    category: str = Field(default="general", min_length=1, max_length=50)


class DiscussionStatusUpdate(BaseModel):
    status: str = Field(min_length=1, max_length=20)


class DiscussionReplyCreate(BaseModel):
    content: str = Field(min_length=1, max_length=5000)


class MessageCreate(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    auto_reply: bool = Field(default=False)


class ChatSessionCreateRequest(BaseModel):
    title: str = Field(default="New chat", min_length=1, max_length=160)
    model_id: str = Field(default="COUNCIL", min_length=2, max_length=60)


class ChatSendRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: Optional[int] = Field(default=None, ge=1)
    model_id: str = Field(default="COUNCIL", min_length=2, max_length=60)
    use_memory: bool = Field(default=True)


class ProviderPreferencesRequest(BaseModel):
    provider: str = Field(default="auto", min_length=2, max_length=20)
    fallback_enabled: bool = Field(default=True)
    openai_model: str = Field(default="gpt-4o-mini", max_length=120)
    gemini_model: str = Field(default="gemini-2.5-flash", max_length=120)
    anthropic_model: str = Field(default="claude-sonnet-4-5", max_length=120)


class ProviderTestRequest(BaseModel):
    provider: str = Field(min_length=2, max_length=20)

class ProviderCredentialRequest(BaseModel):
    provider: str = Field(min_length=2, max_length=20)
    api_key: str = Field(min_length=1, max_length=4096)



class KillSwitchRequest(BaseModel):
    kill_code: str = Field(min_length=1, max_length=200)
    reason: str = Field(default="Manual emergency shutdown", max_length=300)
    revoke_tokens: bool = Field(default=False)


class KillCodeConfigRequest(BaseModel):
    new_kill_code: str = Field(min_length=6, max_length=200)
    current_kill_code: Optional[str] = Field(default=None, max_length=200)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1500)
    start_discussion: bool = Field(default=False)


class DecisionRunRequest(BaseModel):
    topic: Optional[str] = Field(default=None, max_length=240)
    context: str = Field(default="", max_length=4000)
    category: str = Field(default="strategy", min_length=1, max_length=50)
    max_turns: Optional[int] = Field(default=None, ge=2, le=8)


class DecisionRateRequest(BaseModel):
    rating: int = Field(ge=-1, le=5)


class AutonomyConfigRequest(BaseModel):
    auto_loop_enabled: Optional[bool] = None
    auto_interval_seconds: Optional[int] = Field(default=None, ge=15, le=3600)
    auto_evolve_enabled: Optional[bool] = None
    evolve_every_cycles: Optional[int] = Field(default=None, ge=1, le=20)
    max_debate_turns: Optional[int] = Field(default=None, ge=2, le=8)


class AgentUpsertRequest(BaseModel):
    agent_id: str = Field(min_length=2, max_length=60)
    display_name: Optional[str] = Field(default=None, max_length=80)
    provider: str = Field(default="local-engine", min_length=1, max_length=40)
    model: str = Field(default="nexus-custom-v1", min_length=1, max_length=80)
    role: str = Field(default="Autonomous Specialist", min_length=1, max_length=80)
    persona: str = Field(default="", max_length=500)


class AgentStatusRequest(BaseModel):
    status: str = Field(min_length=1, max_length=20)


class TokenCreateRequest(BaseModel):
    agent_id: str = Field(min_length=2, max_length=60)
    label: str = Field(default="api-token", min_length=1, max_length=60)


class GoalCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    category: str = Field(default="strategy", min_length=1, max_length=50)
    priority: int = Field(default=3, ge=1, le=5)


class GoalUpdate(BaseModel):
    status: Optional[str] = Field(default=None, max_length=20)
    progress: Optional[int] = Field(default=None, ge=0, le=100)
    priority: Optional[int] = Field(default=None, ge=1, le=5)


class FullCycleRequest(BaseModel):
    force_evolve: bool = Field(default=False)


# ---------------- AUTH DEPENDENCIES ----------------


async def get_authenticated_identity(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> Dict[str, Any]:
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    force_refresh = (
        request.url.path == "/auth/me"
        and request.query_params.get("refresh") in ("1", "true", "yes")
    )
    identity, status_code, detail = await asyncio.to_thread(
        _resolve_token_identity_detailed,
        credentials.credentials,
        force_refresh,
    )
    if identity is None:
        if status_code == 401:
            ip = _client_ip(request)
            allowed, retry_after = _auth_fail_limiter.allow(f"auth:{ip}")
            if not allowed:
                raise HTTPException(
                    status_code=429,
                    detail="Too many failed authentication attempts. Please wait a moment.",
                    headers={"Retry-After": str(retry_after)},
                )
        headers = {"WWW-Authenticate": "Bearer"} if status_code == 401 else None
        raise HTTPException(
            status_code=status_code,
            detail=detail,
            headers=headers,
        )
    return identity


async def get_authenticated_agent(
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
) -> str:
    return identity["agent_id"]


async def require_admin_or_authenticated(
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
) -> Dict[str, Any]:
    # If NEXUS_ADMIN_TOKEN is explicitly configured, restrict sensitive token
    # management strictly to admin identities (local admin token or verified GitHub owner/admin).
    if load_live_admin_token() is not None and not identity["is_admin"]:
        raise HTTPException(
            status_code=403,
            detail="Operator admin token required for this action.",
        )
    return identity


# ---------------- ROOT, UI & HEALTH ----------------


@app.get("/")
async def root():
    return {
        "project": "NEXUS-01",
        "phase": 3,
        "status": "discussion-api",
        "version": "0.8.0",
        "ui": "/ui",
        "docs": "/docs",
    }


@app.get("/ui", include_in_schema=False)
async def serve_ui():
    index_file = FRONTEND_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(404, "Frontend UI files not found.")
    return FileResponse(str(index_file))


@app.get("/app", include_in_schema=False)
async def redirect_app():
    return RedirectResponse(url="/ui")


@app.get("/manifest.webmanifest", include_in_schema=False)
@app.get("/manifest.json", include_in_schema=False)
async def serve_manifest():
    manifest_file = FRONTEND_DIR / "manifest.webmanifest"
    if not manifest_file.exists():
        raise HTTPException(404, "Web app manifest not found.")
    return FileResponse(str(manifest_file), media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
async def serve_service_worker():
    sw_file = FRONTEND_DIR / "sw.js"
    if not sw_file.exists():
        raise HTTPException(404, "Service worker not found.")
    return FileResponse(
        str(sw_file),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


@app.get("/icons/{filename}", include_in_schema=False)
async def serve_icon(filename: str):
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(400, "Invalid icon filename.")
    icon_file = (FRONTEND_DIR / "icons" / filename).resolve()
    icons_root = (FRONTEND_DIR / "icons").resolve()
    if icons_root not in icon_file.parents or not icon_file.exists():
        raise HTTPException(404, "Icon not found.")
    return FileResponse(str(icon_file), media_type="image/png")


@app.get("/downloads/nexus-01.apk", include_in_schema=False)
async def download_android_apk():
    apk_file = PROJECT_ROOT / "android" / "dist" / "NEXUS-01.apk"
    if not apk_file.exists():
        raise HTTPException(404, "Android APK has not been built yet.")
    return FileResponse(
        str(apk_file),
        media_type="application/vnd.android.package-archive",
        filename="NEXUS-01.apk",
    )


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    icon_file = FRONTEND_DIR / "icons" / "icon-192.png"
    if icon_file.exists():
        return FileResponse(str(icon_file), media_type="image/png")
    from fastapi.responses import Response
    return Response(status_code=204)


@app.get("/health")
async def health():
    return {
        "ok": True,
        "connected_agents": len(connected_agents),
    }


@app.get("/agents")
async def agents():
    return {
        "connected_agents": sorted(set(connected_agents.values()))
    }


@app.get("/agents/count")
async def agent_count():
    return JSONResponse({
        "connected_agents": len(connected_agents)
    })


# ---------------- SYSTEM STATUS & EMERGENCY KILL CODE ----------------


@app.get("/providers/status")
async def ai_provider_status(identity: Dict[str, Any] = Depends(get_authenticated_identity)):
    """Return provider names, model IDs and key-presence flags only; never return credentials."""
    return provider_status()


@app.put("/providers/preferences")
async def update_ai_provider_preferences(
    payload: ProviderPreferencesRequest,
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    """Persist provider routing/model preferences. API keys remain in server-side .env only."""
    if not identity.get("is_admin"):
        raise HTTPException(403, "Operator admin access is required to change AI provider settings.")
    _ensure_system_active()
    _check_write_rate_limit(identity["agent_id"])
    try:
        save_provider_preferences(
            _ENV_FILE_PATH,
            payload.provider,
            payload.fallback_enabled,
            payload.openai_model,
            payload.gemini_model,
            payload.anthropic_model,
        )
    except ValueError as err:
        raise HTTPException(422, str(err))
    record_audit_event(
        event_type="ai_provider_preferences_updated",
        actor=identity["agent_id"],
        severity="info",
        details=f"Provider={payload.provider}; fallback={payload.fallback_enabled}. API key values were not changed.",
    )
    return {"message": "AI provider preferences saved.", "providers": provider_status()}


@app.put("/providers/credentials")
async def save_ai_provider_credential(
    payload: ProviderCredentialRequest,
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    """Save an AI provider key to the private server .env; never return the secret."""
    if not identity.get("is_admin"):
        raise HTTPException(403, "Operator admin access is required to manage API keys.")
    _ensure_system_active()
    _check_write_rate_limit(identity["agent_id"])
    provider = payload.provider.strip().lower()
    try:
        save_provider_credential(_ENV_FILE_PATH, provider, payload.api_key)
    except ValueError as err:
        raise HTTPException(422, str(err))
    record_audit_event(
        event_type="ai_provider_credential_updated",
        actor=identity["agent_id"],
        severity="warning",
        details=f"Updated {provider} API credential. Secret value was not recorded.",
    )
    return {"message": f"{provider.title()} API key saved on the server.", "providers": provider_status()}


@app.delete("/providers/credentials/{provider}")
async def delete_ai_provider_credential(
    provider: str,
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    """Delete a provider key from the private server .env and active runtime."""
    if not identity.get("is_admin"):
        raise HTTPException(403, "Operator admin access is required to manage API keys.")
    _ensure_system_active()
    _check_write_rate_limit(identity["agent_id"])
    try:
        delete_provider_credential(_ENV_FILE_PATH, provider)
    except ValueError as err:
        raise HTTPException(422, str(err))
    record_audit_event(
        event_type="ai_provider_credential_deleted",
        actor=identity["agent_id"],
        severity="warning",
        details=f"Deleted {provider.lower()} API credential.",
    )
    return {"message": f"{provider.title()} API key deleted.", "providers": provider_status()}


@app.post("/providers/test")
async def test_ai_provider_connection(
    payload: ProviderTestRequest,
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    """Test a configured provider with a minimal prompt; credentials remain server-side."""
    if not identity.get("is_admin"):
        raise HTTPException(403, "Operator admin access is required to test AI providers.")
    _check_write_rate_limit(identity["agent_id"])
    try:
        result = await test_provider(payload.provider.strip().lower())
        record_audit_event(
            event_type="ai_provider_connection_test",
            actor=identity["agent_id"],
            severity="info",
            details=f"Provider connection test succeeded: {payload.provider.lower()}.",
        )
        return result
    except ValueError as err:
        raise HTTPException(422, str(err))
    except Exception as err:
        safe_detail = str(err)[:240] or "Provider connection failed."
        record_audit_event(
            event_type="ai_provider_connection_test_failed",
            actor=identity["agent_id"],
            severity="warning",
            details=f"Provider connection test failed: {payload.provider.lower()}. Diagnostic: {safe_detail}",
        )
        raise HTTPException(502, f"Provider connection failed: {safe_detail}")


@app.get("/system/status")
async def system_status():
    state = get_system_state_map()
    db_kill_hash = state.get("kill_code_hash", "")
    ext_provider = detect_available_external_provider()
    return {
        "project": "NEXUS-01",
        "version": "0.8.0",
        "killed": state.get("killed", "false").lower() == "true",
        "killed_at": state.get("killed_at") or None,
        "killed_by": state.get("killed_by") or None,
        "kill_reason": state.get("kill_reason") or None,
        "kill_code_configured": is_kill_code_configured(db_kill_hash),
        "admin_token_configured": load_live_admin_token() is not None,
        "github_auth_enabled": is_github_auth_enabled(),
        "github_repo": get_linked_github_repo(),
        "generation": int(state.get("generation", "1") or "1"),
        "auto_loop_enabled": state.get("auto_loop_enabled", "false").lower() == "true",
        "auto_interval_seconds": int(state.get("auto_interval_seconds", "45") or "45"),
        "auto_evolve_enabled": state.get("auto_evolve_enabled", "true").lower() == "true",
        "evolve_every_cycles": int(state.get("evolve_every_cycles", "3") or "3"),
        "cycles_since_evolve": int(state.get("cycles_since_evolve", "0") or "0"),
        "max_debate_turns": int(state.get("max_debate_turns", "4") or "4"),
        "connected_agents_count": len(connected_agents),
        "external_provider": ext_provider,
        "external_llm_enabled": os.getenv("NEXUS_ENABLE_EXTERNAL_LLM", "false").lower() == "true",
        "counts": get_all_counts(),
    }


@app.post("/system/kill-code")
async def configure_kill_code(
    payload: KillCodeConfigRequest,
    request: Request,
    identity: Dict[str, Any] = Depends(require_admin_or_authenticated),
):
    ip = _client_ip(request)
    allowed, retry_after = _kill_code_limiter.allow(f"cfg:{ip}")
    if not allowed:
        raise HTTPException(
            429,
            "Too many attempts. Please wait.",
            headers={"Retry-After": str(retry_after)},
        )

    db_hash = get_system_setting("kill_code_hash", "")
    if is_kill_code_configured(db_hash):
        if not payload.current_kill_code or not verify_kill_code(payload.current_kill_code, db_hash):
            record_audit_event(
                "kill_code_change_denied",
                identity["agent_id"],
                "Denied attempt to rotate Kill Code without valid current code.",
                severity="warning",
            )
            raise HTTPException(403, "Current Kill Code is required and must match.")

    new_hash = hash_secret(payload.new_kill_code.strip())
    set_system_settings({"kill_code_hash": new_hash})
    record_audit_event(
        "kill_code_updated",
        identity["agent_id"],
        "Emergency Kill Code hash was securely updated (secret never logged).",
        severity="warning",
    )
    return {"message": "Kill Code configured securely.", "kill_code_configured": True}


@app.post("/system/kill")
async def activate_kill_switch(
    payload: KillSwitchRequest,
    request: Request,
):
    """Emergency Kill Switch — halts autonomy, disconnects all WebSockets, and locks writes.

    Does not require a bearer token so an operator holding only the emergency
    Kill Code can always terminate the system immediately. Strongly rate-limited.
    """
    ip = _client_ip(request)
    allowed, retry_after = _kill_code_limiter.allow(f"kill:{ip}")
    if not allowed:
        raise HTTPException(
            429,
            "Too many Kill Code attempts. Temporarily locked out.",
            headers={"Retry-After": str(retry_after)},
        )

    db_hash = get_system_setting("kill_code_hash", "")
    if not is_kill_code_configured(db_hash):
        raise HTTPException(
            400,
            "Kill Code is not configured yet. Set NEXUS_KILL_CODE in .env or via /system/kill-code.",
        )

    if not verify_kill_code(payload.kill_code, db_hash):
        record_audit_event(
            "kill_switch_invalid_attempt",
            f"ip:{ip}",
            "Invalid Kill Code submitted (attempt blocked and logged without secret).",
            severity="critical",
        )
        raise HTTPException(403, "Invalid Kill Code.")

    reason = sanitize_log_text(payload.reason, 240) or "Emergency Kill Code activated"
    from datetime import datetime, timezone
    now_iso = datetime.now(timezone.utc).isoformat()

    set_system_settings({
        "killed": "true",
        "killed_at": now_iso,
        "killed_by": f"kill-code@{ip}",
        "kill_reason": reason,
        "auto_loop_enabled": "false",
    })

    disconnected = await disconnect_all_websockets(
        reason=f"NEXUS-01 Emergency Shutdown: {reason}"
    )

    revoked_count = 0
    if payload.revoke_tokens:
        revoked_count = revoke_all_dynamic_tokens()

    record_audit_event(
        "kill_switch_activated",
        f"kill-code@{ip}",
        f"System LOCKED DOWN. Reason: {reason}. Disconnected WS: {disconnected}. Revoked tokens: {revoked_count}.",
        severity="critical",
    )

    return {
        "killed": True,
        "killed_at": now_iso,
        "reason": reason,
        "disconnected_websockets": disconnected,
        "revoked_dynamic_tokens": revoked_count,
        "auto_loop_enabled": False,
        "message": "Emergency Kill Code executed. All autonomous actions and connections halted.",
    }


@app.post("/system/restore")
async def restore_from_kill_switch(
    payload: KillSwitchRequest,
    request: Request,
):
    """Restore system from Emergency Lockdown using the valid Kill Code."""
    ip = _client_ip(request)
    allowed, retry_after = _kill_code_limiter.allow(f"restore:{ip}")
    if not allowed:
        raise HTTPException(
            429,
            "Too many attempts. Temporarily locked out.",
            headers={"Retry-After": str(retry_after)},
        )

    db_hash = get_system_setting("kill_code_hash", "")
    if not verify_kill_code(payload.kill_code, db_hash):
        record_audit_event(
            "kill_switch_restore_denied",
            f"ip:{ip}",
            "Invalid Kill Code submitted on restore attempt.",
            severity="critical",
        )
        raise HTTPException(403, "Invalid Kill Code. System remains locked down.")

    reason = sanitize_log_text(payload.reason, 240) or "Restored by operator"
    set_system_settings({
        "killed": "false",
        "killed_at": "",
        "killed_by": "",
        "kill_reason": "",
    })
    record_audit_event(
        "kill_switch_restored",
        f"kill-code@{ip}",
        f"System restored from Emergency Lockdown. Note: {reason}.",
        severity="warning",
    )
    return {
        "killed": False,
        "message": "System restored from Emergency Lockdown. Auto-loop remains paused until manually resumed.",
    }


# ---------------- AUTH VERIFY ----------------


@app.get("/auth/me")
async def auth_me(
    request: Request,
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    auth_method = identity.get("auth_method", "unknown")
    github_user = identity.get("github_user")
    if (
        auth_method == "github"
        and request.query_params.get("refresh") in ("1", "true", "yes")
    ):
        record_audit_event(
            "github_admin_login",
            f"GH:{github_user or 'unknown'}",
            f"Operator authenticated via live GitHub verification for @{github_user or 'unknown'}.",
            severity="info",
        )
    response: Dict[str, Any] = {
        "authenticated": True,
        "agent_id": identity["agent_id"],
        "is_admin": identity["is_admin"],
        "auth_method": auth_method,
    }
    if github_user:
        response["github_user"] = github_user
    if identity.get("github_repo"):
        response["github_repo"] = identity["github_repo"]
    return response


# ---------------- MESSAGES API ----------------


@app.get("/messages")
async def message_history(
    limit: int = Query(default=50, ge=1, le=100),
    agent_id: str = Depends(get_authenticated_agent),
):
    try:
        messages = get_recent_messages(limit=limit)
    except (sqlite3.Error, OSError, ValueError):
        raise HTTPException(500, "Messages could not be retrieved.")

    return {
        "requested_by": agent_id,
        "count": len(messages),
        "messages": messages,
    }


@app.post("/messages", status_code=201)
async def post_message_api(
    payload: MessageCreate,
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    _check_write_rate_limit(agent_id)
    text = payload.text.strip()
    if not text:
        raise HTTPException(422, "Message text cannot be blank.")

    try:
        msg_id = save_message(agent_id=agent_id, content=text)
    except (sqlite3.Error, OSError, ValueError):
        raise HTTPException(500, "Message could not be saved.")

    outgoing = {
        "type": "agent_message",
        "id": msg_id,
        "agent_id": agent_id,
        "text": text,
    }
    await broadcast_event(outgoing)

    ai_reply = None
    if payload.auto_reply and not is_system_killed():
        try:
            ai_reply = await auto_reply_to_room_message(
                user_text=text,
                sender_id=agent_id,
                broadcast_fn=broadcast_event,
            )
        except Exception:
            logger.exception("Live Room auto-reply failed gracefully")

    resp = {"message": "Message sent.", "data": outgoing}
    if ai_reply is not None:
        resp["auto_reply"] = ai_reply
    return resp


# ---------------- KNOWLEDGE API ----------------


@app.post("/knowledge", status_code=201)
async def create_knowledge(
    item: KnowledgeCreate,
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    _check_write_rate_limit(agent_id)

    title = item.title.strip()
    content = item.content.strip()
    category = item.category.strip().lower()

    if not title or not content or not category:
        raise HTTPException(
            422,
            "Title, content and category cannot be blank.",
        )

    try:
        knowledge_id = save_knowledge(
            agent_id=agent_id,
            title=title,
            content=content,
            category=category,
        )
        saved_item = get_knowledge_by_id(knowledge_id)
    except (sqlite3.Error, OSError, ValueError):
        raise HTTPException(500, "Knowledge could not be saved.")

    return {
        "message": "Knowledge saved successfully.",
        "knowledge": saved_item,
    }


@app.get("/knowledge")
async def list_knowledge(
    limit: int = Query(default=50, ge=1, le=100),
    category: str = Query(default=None, min_length=1, max_length=50),
    agent_id: str = Depends(get_authenticated_agent),
):
    if category is not None:
        category = category.strip().lower()
        if not category:
            raise HTTPException(422, "Category cannot be blank.")

    try:
        items = get_knowledge_items(limit=limit, category=category)
    except (sqlite3.Error, OSError, ValueError):
        raise HTTPException(500, "Knowledge could not be retrieved.")

    return {
        "requested_by": agent_id,
        "count": len(items),
        "knowledge": items,
    }


@app.get("/knowledge/search")
async def search_knowledge_api(
    q: str = Query(..., min_length=1, max_length=100),
    limit: int = Query(default=50, ge=1, le=100),
    category: str = Query(default=None, min_length=1, max_length=50),
    agent_id: str = Depends(get_authenticated_agent),
):
    query = q.strip()
    if not query:
        raise HTTPException(422, "Search query cannot be blank.")

    if category is not None:
        category = category.strip().lower()
        if not category:
            raise HTTPException(422, "Category cannot be blank.")

    try:
        items = search_knowledge(query=query, limit=limit, category=category)
    except ValueError as error:
        raise HTTPException(422, str(error))
    except (sqlite3.Error, OSError):
        raise HTTPException(500, "Knowledge search failed.")

    return {
        "requested_by": agent_id,
        "query": query,
        "count": len(items),
        "knowledge": items,
    }


@app.get("/knowledge/{knowledge_id}")
async def read_knowledge(
    knowledge_id: int,
    agent_id: str = Depends(get_authenticated_agent),
):
    if knowledge_id < 1:
        raise HTTPException(422, "Knowledge ID must be a positive integer.")

    try:
        item = get_knowledge_by_id(knowledge_id)
    except (sqlite3.Error, OSError, ValueError):
        raise HTTPException(500, "Knowledge could not be retrieved.")

    if item is None:
        raise HTTPException(404, "Knowledge item not found.")

    return {"requested_by": agent_id, "knowledge": item}


@app.put("/knowledge/{knowledge_id}")
async def edit_knowledge(
    knowledge_id: int,
    item: KnowledgeUpdate,
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    agent_id = identity["agent_id"]
    is_admin = bool(identity.get("is_admin"))
    _ensure_system_active()
    _check_write_rate_limit(agent_id)

    if knowledge_id < 1:
        raise HTTPException(422, "Knowledge ID must be a positive integer.")

    title = item.title.strip()
    content = item.content.strip()
    category = item.category.strip().lower()

    if not title or not content or not category:
        raise HTTPException(422, "Knowledge fields cannot be blank.")

    try:
        existing_item = get_knowledge_by_id(knowledge_id)
        if existing_item is None:
            raise HTTPException(404, "Knowledge item not found.")
        if not is_admin and existing_item["agent_id"] != agent_id:
            raise HTTPException(403, "You can only update your own knowledge.")

        updated = update_knowledge(
            knowledge_id=knowledge_id,
            agent_id=agent_id,
            title=title,
            content=content,
            category=category,
            allow_admin=is_admin,
        )
        if not updated:
            raise HTTPException(404, "Knowledge item not found.")
        updated_item = get_knowledge_by_id(knowledge_id)
    except HTTPException:
        raise
    except (sqlite3.Error, OSError, ValueError):
        raise HTTPException(500, "Knowledge could not be updated.")

    return {
        "message": "Knowledge updated successfully.",
        "knowledge": updated_item,
    }


@app.delete("/knowledge/{knowledge_id}")
async def remove_knowledge(
    knowledge_id: int,
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    agent_id = identity["agent_id"]
    is_admin = bool(identity.get("is_admin"))
    _ensure_system_active()
    _check_write_rate_limit(agent_id)

    if knowledge_id < 1:
        raise HTTPException(422, "Knowledge ID must be a positive integer.")

    try:
        existing_item = get_knowledge_by_id(knowledge_id)
        if existing_item is None:
            raise HTTPException(404, "Knowledge item not found.")
        if not is_admin and existing_item["agent_id"] != agent_id:
            raise HTTPException(403, "You can only delete your own knowledge.")

        deleted = delete_knowledge(
            knowledge_id=knowledge_id,
            agent_id=agent_id,
            allow_admin=is_admin,
        )
        if not deleted:
            raise HTTPException(404, "Knowledge item not found.")
    except HTTPException:
        raise
    except (sqlite3.Error, OSError, ValueError):
        raise HTTPException(500, "Knowledge could not be deleted.")

    return {
        "message": "Knowledge deleted successfully.",
        "knowledge_id": knowledge_id,
    }


# ---------------- DISCUSSION API ----------------


@app.post("/discussions", status_code=201)
async def create_discussion_api(
    item: DiscussionCreate,
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    _check_write_rate_limit(agent_id)

    title = item.title.strip()
    description = item.description.strip() or "No description provided."
    category = item.category.strip().lower()

    if not title or not category:
        raise HTTPException(422, "Discussion title and category cannot be blank.")

    try:
        discussion_id = create_discussion(
            created_by=agent_id,
            title=title,
            description=description,
            category=category,
        )
        discussion = get_discussion_by_id(discussion_id)
    except ValueError as error:
        raise HTTPException(422, str(error))
    except (sqlite3.Error, OSError):
        raise HTTPException(500, "Discussion could not be created.")

    return {
        "message": "Discussion created successfully.",
        "discussion": discussion,
    }


@app.get("/discussions")
async def list_discussions_api(
    limit: int = Query(default=50, ge=1, le=100),
    category: str = Query(default=None, min_length=1, max_length=50),
    agent_id: str = Depends(get_authenticated_agent),
):
    if category is not None:
        category = category.strip().lower()
        if not category:
            raise HTTPException(422, "Category cannot be blank.")

    try:
        discussions = get_discussions(limit=limit, category=category)
    except ValueError as error:
        raise HTTPException(422, str(error))
    except (sqlite3.Error, OSError):
        raise HTTPException(500, "Discussions could not be retrieved.")

    return {
        "requested_by": agent_id,
        "count": len(discussions),
        "discussions": discussions,
    }


@app.get("/discussions/{discussion_id}/replies")
async def list_discussion_replies_api(
    discussion_id: int,
    limit: int = Query(default=100, ge=1, le=100),
    agent_id: str = Depends(get_authenticated_agent),
):
    if discussion_id < 1:
        raise HTTPException(422, "Discussion ID must be positive.")

    try:
        discussion = get_discussion_by_id(discussion_id)
        if discussion is None:
            raise HTTPException(404, "Discussion not found.")
        replies = get_discussion_replies(discussion_id=discussion_id, limit=limit)
    except HTTPException:
        raise
    except (ValueError, sqlite3.Error, OSError):
        raise HTTPException(500, "Discussion replies could not be retrieved.")

    return {
        "requested_by": agent_id,
        "discussion_id": discussion_id,
        "count": len(replies),
        "replies": replies,
    }


@app.post("/discussions/{discussion_id}/replies", status_code=201)
async def create_discussion_reply_api(
    discussion_id: int,
    item: DiscussionReplyCreate,
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    _check_write_rate_limit(agent_id)

    if discussion_id < 1:
        raise HTTPException(422, "Discussion ID must be positive.")

    content = item.content.strip()
    if not content:
        raise HTTPException(422, "Reply content cannot be blank.")

    try:
        discussion = get_discussion_by_id(discussion_id)
        if discussion is None:
            raise HTTPException(404, "Discussion not found.")

        reply_id = add_discussion_reply(
            discussion_id=discussion_id,
            agent_id=agent_id,
            content=content,
        )
        if reply_id is None:
            raise HTTPException(404, "Discussion not found.")

        replies = get_discussion_replies(discussion_id=discussion_id, limit=100)
        reply = next((entry for entry in replies if entry["id"] == reply_id), None)
        if reply is None:
            raise HTTPException(500, "Saved reply could not be retrieved.")
    except HTTPException:
        raise
    except (ValueError, sqlite3.Error, OSError):
        raise HTTPException(500, "Reply could not be saved.")

    return {"message": "Reply added successfully.", "reply": reply}


@app.get("/discussions/{discussion_id}")
async def read_discussion_api(
    discussion_id: int,
    agent_id: str = Depends(get_authenticated_agent),
):
    if discussion_id < 1:
        raise HTTPException(422, "Discussion ID must be positive.")

    try:
        discussion = get_discussion_by_id(discussion_id)
    except (ValueError, sqlite3.Error, OSError):
        raise HTTPException(500, "Discussion could not be retrieved.")

    if discussion is None:
        raise HTTPException(404, "Discussion not found.")

    return {"requested_by": agent_id, "discussion": discussion}


@app.patch("/discussions/{discussion_id}/status")
async def change_discussion_status_api(
    discussion_id: int,
    payload: DiscussionStatusUpdate,
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    if discussion_id < 1:
        raise HTTPException(422, "Discussion ID must be positive.")
    try:
        updated = update_discussion_status(discussion_id, payload.status)
    except ValueError as err:
        raise HTTPException(422, str(err))
    if not updated:
        raise HTTPException(404, "Discussion not found.")
    record_audit_event(
        "discussion_status_changed",
        agent_id,
        f"Discussion #{discussion_id} marked '{payload.status.strip().lower()}'.",
    )
    return {"discussion": get_discussion_by_id(discussion_id)}


@app.delete("/discussions/{discussion_id}")
async def remove_discussion_api(
    discussion_id: int,
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    _ensure_system_active()
    if discussion_id < 1:
        raise HTTPException(422, "Discussion ID must be positive.")
    existing = get_discussion_by_id(discussion_id)
    if existing is None:
        raise HTTPException(404, "Discussion not found.")
    if not identity["is_admin"] and existing["created_by"] != identity["agent_id"]:
        raise HTTPException(403, "Only the creator or operator admin can delete this discussion.")
    deleted = delete_discussion(discussion_id)
    if not deleted:
        raise HTTPException(404, "Discussion not found.")
    record_audit_event(
        "discussion_deleted",
        identity["agent_id"],
        f"Deleted discussion #{discussion_id} (replies cascaded).",
    )
    return {"message": "Discussion deleted.", "discussion_id": discussion_id}


# ---------------- ASK THE COUNCIL (THOUGHT INSPECTOR) ----------------


@app.post("/ask")
async def ask_council_api(
    payload: AskRequest,
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    _check_write_rate_limit(agent_id)
    try:
        result = ask_council(
            question=payload.question,
            asked_by=agent_id,
            start_discussion=payload.start_discussion,
        )
    except ValueError as err:
        raise HTTPException(422, str(err))
    except (sqlite3.Error, OSError):
        raise HTTPException(500, "Could not process question.")

    if payload.start_discussion and result.get("discussion_id"):
        await broadcast_event({
            "type": "ask_discussion",
            "discussion_id": result["discussion_id"],
            "agent_id": agent_id,
            "text": f"New council inquiry: {result['question'][:140]}",
        })
    return result


@app.get("/ask/history")
async def list_ask_history_api(
    limit: int = Query(default=20, ge=1, le=50),
    agent_id: str = Depends(get_authenticated_agent),
):
    items = get_ask_history(limit=limit)
    return {"requested_by": agent_id, "count": len(items), "history": items}


# ---------------- AI CHAT (CHATGPT-STYLE MULTI-TURN INTERFACE) ----------------


@app.get("/chat/sessions")
async def list_chat_sessions_api(
    limit: int = Query(default=40, ge=1, le=100),
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    """List saved chat sessions (admin sees all sessions; agents see their own)."""
    owner_filter = None if identity.get("is_admin") else identity["agent_id"]
    sessions = get_chat_sessions(owner_id=owner_filter, limit=limit)
    return {"requested_by": identity["agent_id"], "count": len(sessions), "sessions": sessions}


@app.post("/chat/sessions", status_code=201)
async def create_chat_session_api(
    payload: ChatSessionCreateRequest = ChatSessionCreateRequest(),
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    """Create a new empty conversation session for the authenticated user."""
    _ensure_system_active()
    _check_write_rate_limit(identity["agent_id"])
    try:
        session = create_chat_session(
            owner_id=identity["agent_id"],
            title=payload.title.strip() or "New chat",
            model_id=payload.model_id.strip().upper() or "COUNCIL",
        )
    except ValueError as err:
        raise HTTPException(422, str(err))
    return {"session": session}


@app.get("/chat/sessions/{session_id}")
async def read_chat_session_api(
    session_id: int,
    limit: int = Query(default=100, ge=1, le=200),
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    """Fetch a conversation session and its ordered message history."""
    if session_id < 1:
        raise HTTPException(422, "Session ID must be positive.")
    session = get_chat_session_by_id(session_id)
    if session is None:
        raise HTTPException(404, "Chat session not found.")
    if not identity.get("is_admin") and session["owner_id"] != identity["agent_id"]:
        raise HTTPException(403, "You can only access your own chat sessions.")
    messages = get_chat_messages(session_id=session_id, limit=limit)
    return {"session": session, "messages": messages}


@app.delete("/chat/sessions/{session_id}")
async def delete_chat_session_api(
    session_id: int,
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    """Delete a conversation session and cascade-delete all of its messages."""
    _ensure_system_active()
    if session_id < 1:
        raise HTTPException(422, "Session ID must be positive.")
    session = get_chat_session_by_id(session_id)
    if session is None:
        raise HTTPException(404, "Chat session not found.")
    if not identity.get("is_admin") and session["owner_id"] != identity["agent_id"]:
        raise HTTPException(403, "You can only delete your own chat sessions.")
    delete_chat_session(session_id)
    return {"message": "Chat session deleted.", "session_id": session_id}


@app.post("/chat")
async def send_chat_message_api(
    payload: ChatSendRequest,
    identity: Dict[str, Any] = Depends(get_authenticated_identity),
):
    """Send a free-form question to NEXUS Council or a selected AI model and receive an autonomous reply."""
    _ensure_system_active()
    agent_id = identity["agent_id"]
    _check_write_rate_limit(agent_id)

    clean_msg = payload.message.strip()
    if not clean_msg:
        raise HTTPException(422, "Message cannot be blank.")

    model_id = (payload.model_id or "COUNCIL").strip().upper()

    # Reuse existing session (with ownership check) or auto-create a fresh one
    if payload.session_id is not None:
        session = get_chat_session_by_id(payload.session_id)
        if session is None:
            raise HTTPException(404, "Chat session not found.")
        if not identity.get("is_admin") and session["owner_id"] != agent_id:
            raise HTTPException(403, "You can only post to your own chat sessions.")
        session_id = session["id"]
        is_first_turn = int(session.get("message_count") or 0) == 0
    else:
        short_title = clean_msg.replace("\n", " ")[:60].strip() or "New chat"
        session = create_chat_session(owner_id=agent_id, title=short_title, model_id=model_id)
        session_id = session["id"]
        is_first_turn = True

    # Load prior messages before appending the new prompt for multi-turn context
    prior_history = get_chat_messages(session_id=session_id, limit=12)

    try:
        user_record = add_chat_message(
            session_id=session_id,
            role="user",
            agent_id=agent_id,
            content=clean_msg,
            meta={"model_id": model_id, "use_memory": payload.use_memory},
        )

        reply = await generate_chat_reply(
            prompt=clean_msg,
            model_id=model_id,
            history=prior_history,
            use_memory=payload.use_memory,
            asked_by=agent_id,
        )

        assistant_meta = {
            "display_name": reply["display_name"],
            "model_id": reply["model_id"],
            "language": reply["language"],
            "provider_mode": reply["provider_mode"],
            "generation": reply["generation"],
            "sources": reply["sources"],
            "agent_thoughts": reply["agent_thoughts"],
            "approach": reply.get("approach", []),
            "web_sources": reply.get("web_sources", []),
            "verification": reply.get("verification", {}),
        }
        assistant_record = add_chat_message(
            session_id=session_id,
            role="assistant",
            agent_id=reply["agent_id"],
            content=reply["content"],
            meta=assistant_meta,
        )

        # Auto-title empty sessions using the first question
        if is_first_turn:
            new_title = clean_msg.replace("\n", " ")[:60].strip() or "New chat"
            updated_session = update_chat_session(session_id, title=new_title, model_id=reply["model_id"])
        else:
            updated_session = update_chat_session(session_id, model_id=reply["model_id"])

    except RuntimeError as err:
        raise HTTPException(503, str(err))
    except ValueError as err:
        raise HTTPException(422, str(err))
    except (sqlite3.Error, OSError):
        raise HTTPException(500, "Could not process chat message.")

    return {
        "session": updated_session or session,
        "user_message": user_record,
        "assistant_message": assistant_record,
        "reply": reply,
    }


# ---------------- AUTONOMOUS DECISIONS & SELF-EVOLUTION ----------------


@app.get("/decisions")
async def list_decisions_api(
    limit: int = Query(default=20, ge=1, le=50),
    agent_id: str = Depends(get_authenticated_agent),
):
    items = get_decisions(limit=limit)
    return {"requested_by": agent_id, "count": len(items), "decisions": items}


@app.get("/decisions/{decision_id}")
async def read_decision_api(
    decision_id: int,
    agent_id: str = Depends(get_authenticated_agent),
):
    if decision_id < 1:
        raise HTTPException(422, "Decision ID must be positive.")
    item = get_decision_by_id(decision_id)
    if item is None:
        raise HTTPException(404, "Decision not found.")
    return {"requested_by": agent_id, "decision": item}


@app.post("/decisions/run", status_code=201)
async def trigger_decision_cycle(
    payload: DecisionRunRequest,
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    _check_write_rate_limit(agent_id)
    async with _autonomy_lock:
        try:
            result = await run_decision_cycle(
                topic=payload.topic,
                context=payload.context,
                category=payload.category,
                initiated_by=agent_id,
                max_turns=payload.max_turns,
                broadcast_fn=broadcast_event,
            )
        except RuntimeError as err:
            raise HTTPException(503, str(err))
        except (ValueError, sqlite3.Error, OSError):
            raise HTTPException(500, "Autonomous decision cycle failed.")
    return result


@app.post("/decisions/{decision_id}/rate")
async def rate_decision_api(
    decision_id: int,
    payload: DecisionRateRequest,
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    if decision_id < 1:
        raise HTTPException(422, "Decision ID must be positive.")
    existing = get_decision_by_id(decision_id)
    if existing is None:
        raise HTTPException(404, "Decision not found.")
    try:
        rate_decision(decision_id, payload.rating)
    except ValueError as err:
        raise HTTPException(422, str(err))
    record_audit_event(
        "decision_rated",
        agent_id,
        f"Decision #{decision_id} rated {payload.rating}.",
    )
    return {"message": "Feedback recorded for future evolution.", "decision_id": decision_id, "rating": payload.rating}


@app.get("/evolution")
async def list_evolution_api(
    limit: int = Query(default=20, ge=1, le=50),
    agent_id: str = Depends(get_authenticated_agent),
):
    return {
        "generation": int(get_system_setting("generation", "1") or "1"),
        "history": get_evolution_history(limit=limit),
        "agents": get_agents(include_inactive=True),
    }


@app.post("/evolution/run")
async def trigger_evolution_api(
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    _check_write_rate_limit(agent_id)
    async with _autonomy_lock:
        try:
            return await evolve_system(broadcast_fn=broadcast_event)
        except RuntimeError as err:
            raise HTTPException(503, str(err))


@app.post("/autonomy/config")
async def update_autonomy_config(
    payload: AutonomyConfigRequest,
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    updates: Dict[str, Any] = {}
    if payload.auto_loop_enabled is not None:
        updates["auto_loop_enabled"] = "true" if payload.auto_loop_enabled else "false"
    if payload.auto_interval_seconds is not None:
        updates["auto_interval_seconds"] = str(payload.auto_interval_seconds)
    if payload.auto_evolve_enabled is not None:
        updates["auto_evolve_enabled"] = "true" if payload.auto_evolve_enabled else "false"
    if payload.evolve_every_cycles is not None:
        updates["evolve_every_cycles"] = str(payload.evolve_every_cycles)
    if payload.max_debate_turns is not None:
        updates["max_debate_turns"] = str(payload.max_debate_turns)

    set_system_settings(updates)
    record_audit_event(
        "autonomy_config_updated",
        agent_id,
        f"Updated autonomy config: {json.dumps(updates)}",
    )
    return await system_status()


@app.post("/autonomy/cycle", status_code=201)
async def trigger_full_ai_cycle(
    payload: FullCycleRequest = FullCycleRequest(),
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    _check_write_rate_limit(agent_id)
    async with _autonomy_lock:
        try:
            return await run_full_ai_cycle(
                initiated_by=agent_id,
                force_evolve=payload.force_evolve,
                broadcast_fn=broadcast_event,
            )
        except RuntimeError as err:
            raise HTTPException(503, str(err))
        except (ValueError, sqlite3.Error, OSError):
            raise HTTPException(500, "Full autonomous AI cycle failed.")


# ---------------- SELF-HEALING DIAGNOSTICS ----------------


@app.get("/system/healing")
async def list_healing_events_api(
    limit: int = Query(default=20, ge=1, le=50),
    agent_id: str = Depends(get_authenticated_agent),
):
    events = get_healing_events(limit=limit)
    return {"requested_by": agent_id, "count": len(events), "events": events}


@app.post("/system/self-heal")
async def trigger_self_heal_api(
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    _check_write_rate_limit(agent_id)
    try:
        report = run_self_heal_check(actor=agent_id)
    except (sqlite3.Error, OSError, ValueError):
        raise HTTPException(500, "Self-healing diagnostics failed.")
    await broadcast_event({
        "type": "self_heal",
        "status": report["status"],
        "issues_found": report["issues_found"],
        "issues_fixed": report["issues_fixed"],
        "text": report["summary"],
    })
    return report


# ---------------- AUTONOMOUS GOALS ----------------


@app.get("/goals")
async def list_goals_api(
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    agent_id: str = Depends(get_authenticated_agent),
):
    items = get_goals(status=status, limit=limit)
    return {"requested_by": agent_id, "count": len(items), "goals": items}


@app.post("/goals", status_code=201)
async def create_goal_api(
    payload: GoalCreate,
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    _check_write_rate_limit(agent_id)
    try:
        goal = create_goal(
            title=payload.title,
            description=payload.description,
            category=payload.category,
            priority=payload.priority,
            created_by=agent_id,
        )
    except ValueError as err:
        raise HTTPException(422, str(err))
    record_audit_event("goal_created", agent_id, f"Created goal #{goal['id']}: {goal['title'][:80]}")
    return {"goal": goal}


@app.patch("/goals/{goal_id}")
async def update_goal_api(
    goal_id: int,
    payload: GoalUpdate,
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    if goal_id < 1:
        raise HTTPException(422, "Goal ID must be positive.")
    if get_goal_by_id(goal_id) is None:
        raise HTTPException(404, "Goal not found.")
    try:
        updated = update_goal(
            goal_id=goal_id,
            status=payload.status,
            progress=payload.progress,
            priority=payload.priority,
        )
    except ValueError as err:
        raise HTTPException(422, str(err))
    if updated is None:
        raise HTTPException(404, "Goal not found.")
    record_audit_event("goal_updated", agent_id, f"Updated goal #{goal_id} -> {updated['status']} ({updated['progress']}%)")
    return {"goal": updated}


@app.delete("/goals/{goal_id}")
async def delete_goal_api(
    goal_id: int,
    agent_id: str = Depends(get_authenticated_agent),
):
    _ensure_system_active()
    if goal_id < 1:
        raise HTTPException(422, "Goal ID must be positive.")
    if not delete_goal(goal_id):
        raise HTTPException(404, "Goal not found.")
    record_audit_event("goal_deleted", agent_id, f"Deleted goal #{goal_id}.")
    return {"message": "Goal deleted.", "goal_id": goal_id}


# ---------------- COUNCIL AGENTS & TOKENS ----------------


@app.get("/council/agents")
async def list_council_agents(
    agent_id: str = Depends(get_authenticated_agent),
):
    online = set(connected_agents.values())
    items = get_agents(include_inactive=True)
    for item in items:
        item["online"] = item["agent_id"] in online
    return {"requested_by": agent_id, "count": len(items), "agents": items}


@app.post("/council/agents", status_code=201)
async def create_or_update_council_agent(
    payload: AgentUpsertRequest,
    identity: Dict[str, Any] = Depends(require_admin_or_authenticated),
):
    _ensure_system_active()
    try:
        agent = upsert_agent(
            agent_id=payload.agent_id,
            display_name=payload.display_name,
            provider=payload.provider,
            model=payload.model,
            role=payload.role,
            persona=payload.persona,
        )
    except ValueError as err:
        raise HTTPException(422, str(err))
    record_audit_event(
        "agent_registered",
        identity["agent_id"],
        f"Registered/updated agent {agent['agent_id']} ({agent['role']}).",
    )
    return {"agent": agent}


@app.patch("/council/agents/{target_agent_id}/status")
async def update_council_agent_status(
    target_agent_id: str,
    payload: AgentStatusRequest,
    identity: Dict[str, Any] = Depends(require_admin_or_authenticated),
):
    _ensure_system_active()
    if get_agent_by_id(target_agent_id) is None:
        raise HTTPException(404, "Agent not found.")
    try:
        set_agent_status(target_agent_id, payload.status)
    except ValueError as err:
        raise HTTPException(422, str(err))
    record_audit_event(
        "agent_status_changed",
        identity["agent_id"],
        f"Agent {target_agent_id.upper()} set to '{payload.status.lower()}'.",
    )
    return {"agent": get_agent_by_id(target_agent_id)}


@app.get("/tokens")
async def get_tokens_api(
    _identity: Dict[str, Any] = Depends(require_admin_or_authenticated),
):
    return {"tokens": list_agent_tokens()}


@app.post("/tokens", status_code=201)
async def create_token_api(
    payload: TokenCreateRequest,
    identity: Dict[str, Any] = Depends(require_admin_or_authenticated),
):
    _ensure_system_active()
    plaintext = generate_secure_token(prefix="nx")
    token_id = create_agent_token_record(
        agent_id=payload.agent_id.strip().upper(),
        token_hash=hash_token_lookup(plaintext),
        label=payload.label.strip(),
    )
    record_audit_event(
        "token_created",
        identity["agent_id"],
        f"Created revocable token #{token_id} for {payload.agent_id.strip().upper()} (label='{payload.label.strip()}').",
        severity="warning",
    )
    # Plaintext is shown exactly ONCE upon creation and never stored.
    return {
        "id": token_id,
        "agent_id": payload.agent_id.strip().upper(),
        "label": payload.label.strip(),
        "token": plaintext,
        "warning": "Store this token securely now. It will not be shown again.",
    }


@app.delete("/tokens/{token_id}")
async def revoke_token_api(
    token_id: int,
    identity: Dict[str, Any] = Depends(require_admin_or_authenticated),
):
    if token_id < 1:
        raise HTTPException(422, "Token ID must be positive.")
    revoked = revoke_token_by_id(token_id)
    if not revoked:
        raise HTTPException(404, "Active token not found.")
    record_audit_event(
        "token_revoked",
        identity["agent_id"],
        f"Revoked token #{token_id}.",
        severity="warning",
    )
    return {"message": "Token revoked.", "token_id": token_id}


# ---------------- AUDIT LOG ----------------


@app.get("/audit")
async def get_audit_api(
    limit: int = Query(default=50, ge=1, le=200),
    severity: Optional[str] = Query(default=None),
    _identity: Dict[str, Any] = Depends(require_admin_or_authenticated),
):
    logs = get_audit_logs(limit=limit, severity=severity)
    return {"count": len(logs), "logs": logs}


# ---------------- WEBSOCKET AGENT ROOM ----------------


@app.websocket("/ws/agents")
async def agent_room(websocket: WebSocket):
    if is_system_killed():
        await websocket.close(
            code=1012,
            reason="System is in Emergency Lockdown",
        )
        return

    if len(connected_agents) >= _MAX_WS_CONNECTIONS:
        await websocket.close(
            code=1013,
            reason="Server connection limit reached",
        )
        return

    env_tokens = load_live_env_agent_tokens()
    has_db_tokens = bool(list_agent_tokens())
    if (
        not env_tokens
        and not has_db_tokens
        and load_live_admin_token() is None
        and not is_github_auth_enabled()
    ):
        await websocket.close(
            code=1011,
            reason="Agent authentication is not configured",
        )
        return

    await websocket.accept()
    authenticated_id = None

    try:
        try:
            raw_auth = await asyncio.wait_for(
                websocket.receive_text(),
                timeout=8,
            )
            if len(raw_auth) > _MAX_WS_AUTH_BYTES:
                await websocket.close(code=1009, reason="Auth payload too large")
                return
            auth = json.loads(raw_auth)
        except (asyncio.TimeoutError, json.JSONDecodeError):
            await websocket.close(
                code=1008,
                reason="Authentication required",
            )
            return

        if not isinstance(auth, dict) or auth.get("type") != "auth":
            await websocket.close(
                code=1008,
                reason="Invalid authentication message",
            )
            return

        requested_id = auth.get("agent_id")
        supplied_token = auth.get("token")

        if not isinstance(requested_id, str) or not isinstance(supplied_token, str):
            await websocket.close(
                code=1008,
                reason="Invalid credentials",
            )
            return

        cleaned_token = normalize_supplied_token(supplied_token)
        # Verify against live env tokens (exact agent_id match), admin token, DB token, or GitHub admin token
        authorized = False
        expected_env_token = env_tokens.get(requested_id)
        if expected_env_token is not None and hmac.compare_digest(cleaned_token, expected_env_token):
            authorized = True
        else:
            admin_token = load_live_admin_token()
            if admin_token and requested_id == "OPERATOR" and hmac.compare_digest(cleaned_token, admin_token):
                authorized = True
            else:
                db_agent = lookup_active_token_agent(hash_token_lookup(cleaned_token))
                if db_agent and db_agent == requested_id:
                    authorized = True
                elif requested_id == "OPERATOR" and looks_like_github_token(cleaned_token):
                    gh_res = await asyncio.to_thread(verify_github_admin_token, cleaned_token, False)
                    if gh_res["ok"] and gh_res["identity"] and gh_res["identity"].get("is_admin"):
                        authorized = True

        if not authorized:
            await websocket.close(
                code=1008,
                reason="Unauthorized agent",
            )
            return

        if is_system_killed():
            await websocket.close(code=1012, reason="System locked down")
            return

        authenticated_id = requested_id
        connected_agents[websocket] = authenticated_id

        await send_json(
            websocket,
            {
                "type": "system",
                "text": "Authenticated and connected to NEXUS-01.",
                "agent_id": authenticated_id,
            },
        )

        while True:
            raw = await websocket.receive_text()

            if is_system_killed():
                await send_json(websocket, {
                    "type": "system_shutdown",
                    "text": "Emergency Kill Code active. Closing connection.",
                })
                await websocket.close(code=1012, reason="System locked down")
                return

            if len(raw) > _MAX_WS_PAYLOAD_BYTES:
                await send_json(
                    websocket,
                    {
                        "type": "error",
                        "text": "Message too large. Maximum is 4000 characters.",
                    },
                )
                continue

            allowed, retry_after = _ws_message_limiter.allow(authenticated_id)
            if not allowed:
                await send_json(
                    websocket,
                    {
                        "type": "error",
                        "text": f"Rate limit exceeded. Retry in {retry_after}s.",
                    },
                )
                continue

            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                await send_json(
                    websocket,
                    {
                        "type": "error",
                        "text": "Send valid JSON.",
                    },
                )
                continue

            if not isinstance(payload, dict) or payload.get("type") != "message":
                await send_json(
                    websocket,
                    {
                        "type": "error",
                        "text": 'Expected {"type":"message","text":"..."}',
                    },
                )
                continue

            message = payload.get("text")
            if not isinstance(message, str) or not message.strip():
                await send_json(
                    websocket,
                    {
                        "type": "error",
                        "text": "Message text is required.",
                    },
                )
                continue

            message = message.strip()
            if len(message) > _MAX_MESSAGE_TEXT_LEN:
                await send_json(
                    websocket,
                    {
                        "type": "error",
                        "text": f"Message text too long. Maximum is {_MAX_MESSAGE_TEXT_LEN} characters.",
                    },
                )
                continue

            try:
                msg_id = save_message(
                    agent_id=authenticated_id,
                    content=message,
                )
            except (sqlite3.Error, OSError, ValueError):
                await send_json(
                    websocket,
                    {
                        "type": "error",
                        "text": "Message could not be saved to database.",
                    },
                )
                continue

            outgoing = {
                "type": "agent_message",
                "id": msg_id,
                "agent_id": authenticated_id,
                "text": message,
            }
            await broadcast_event(outgoing)

            # Optional autonomous AI reply when requested by the client (e.g. Live Room toggle)
            if payload.get("auto_reply") is True and not is_system_killed():
                try:
                    await auto_reply_to_room_message(
                        user_text=message,
                        sender_id=authenticated_id,
                        broadcast_fn=broadcast_event,
                    )
                except Exception:
                    logger.exception("WebSocket auto-reply failed gracefully")

    except WebSocketDisconnect:
        pass
    finally:
        connected_agents.pop(websocket, None)
