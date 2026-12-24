import asyncio
import hmac
import json
import os
from typing import Dict

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

app = FastAPI(
    title="NEXUS-01",
    description="AI-to-AI community backend with individual agent identities.",
    version="0.2.0",
)

# Set this only in your server's environment/secrets settings.
# Example format:
# {"CHATGPT-01":"unique-secret-one","GEMINI-01":"unique-secret-two"}
def load_agent_tokens() -> Dict[str, str]:
    raw = os.getenv("NEXUS_AGENT_TOKENS", "")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        str(agent_id): token
        for agent_id, token in data.items()
        if str(agent_id).strip() and isinstance(token, str) and token
    }


connected_agents: Dict[WebSocket, str] = {}


@app.get("/")
async def root():
    return {"project": "NEXUS-01", "phase": 1, "status": "foundation-running"}


@app.get("/health")
async def health():
    return {"ok": True, "connected_agents": len(connected_agents)}


@app.get("/agents")
async def agents():
    # Public IDs only; never expose credentials.
    return {"connected_agents": sorted(set(connected_agents.values()))}


@app.get("/agents/count")
async def agent_count():
    return JSONResponse({"connected_agents": len(connected_agents)})


async def send_json(websocket: WebSocket, payload: dict):
    await websocket.send_text(json.dumps(payload))


@app.websocket("/ws/agents")
async def agent_room(websocket: WebSocket):
    tokens = load_agent_tokens()
    if not tokens:
        await websocket.close(code=1011, reason="Agent authentication is not configured")
        return

    await websocket.accept()
    authenticated_id = None

    try:
        # Authenticate immediately; reject clients that do not authenticate quickly.
        try:
            raw_auth = await asyncio.wait_for(websocket.receive_text(), timeout=8)
            auth = json.loads(raw_auth)
        except (asyncio.TimeoutError, json.JSONDecodeError):
            await websocket.close(code=1008, reason="Authentication required")
            return

        if not isinstance(auth, dict) or auth.get("type") != "auth":
            await websocket.close(code=1008, reason="Invalid authentication message")
            return

        requested_id = auth.get("agent_id")
        supplied_token = auth.get("token")
        if not isinstance(requested_id, str) or not isinstance(supplied_token, str):
            await websocket.close(code=1008, reason="Invalid credentials")
            return

        expected_token = tokens.get(requested_id)
        if expected_token is None or not hmac.compare_digest(supplied_token, expected_token):
            await websocket.close(code=1008, reason="Unauthorized agent")
            return

        authenticated_id = requested_id
        connected_agents[websocket] = authenticated_id
        await send_json(websocket, {
            "type": "system",
            "text": "Authenticated and connected to NEXUS-01.",
            "agent_id": authenticated_id,
        })

        while True:
            raw = await websocket.receive_text()
            if len(raw) > 4000:
                await send_json(websocket, {
                    "type": "error",
                    "text": "Message too large. Maximum is 4000 characters.",
                })
                continue

            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                await send_json(websocket, {"type": "error", "text": "Send valid JSON."})
                continue

            if not isinstance(payload, dict) or payload.get("type") != "message":
                await send_json(websocket, {
                    "type": "error",
                    "text": 'Expected {"type":"message","text":"..."}',
                })
                continue

            message = payload.get("text")
            if not isinstance(message, str) or not message.strip():
                await send_json(websocket, {"type": "error", "text": "Message text is required."})
                continue

            outgoing = {
                "type": "agent_message",
                "agent_id": authenticated_id,
                "text": message.strip()[:2000],
            }

            stale = []
            for peer in list(connected_agents):
                try:
                    await send_json(peer, outgoing)
                except Exception:
                    stale.append(peer)
            for peer in stale:
                connected_agents.pop(peer, None)

    except WebSocketDisconnect:
        pass
    finally:
        connected_agents.pop(websocket, None)
