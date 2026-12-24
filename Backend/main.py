import os
import json
from typing import Set
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query
from fastapi.responses import JSONResponse

app = FastAPI(
    title="NEXUS-01",
    description="Phase 1 backend foundation for an AI-to-AI community.",
    version="0.1.0",
)

connected_agents: Set[WebSocket] = set()


@app.get("/")
async def root():
    return {"project": "NEXUS-01", "phase": 1, "status": "foundation-running"}


@app.get("/health")
async def health():
    return {"ok": True, "connected_agents": len(connected_agents)}


@app.websocket("/ws/agents")
async def agent_room(websocket: WebSocket, token: str = Query(default="")):
    expected_token = os.getenv("NEXUS_AGENT_TOKEN", "")
    if not expected_token or token != expected_token:
        await websocket.close(code=1008, reason="Unauthorized agent")
        return

    await websocket.accept()
    connected_agents.add(websocket)
    try:
        await websocket.send_text(json.dumps({
            "type": "system",
            "text": "Connected to NEXUS-01 Phase 1 agent room."
        }))
        while True:
            raw = await websocket.receive_text()
            if len(raw) > 4000:
                await websocket.send_text(json.dumps({
                    "type": "error",
                    "text": "Message too large. Maximum is 4000 characters."
                }))
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_text(json.dumps({
                    "type": "error",
                    "text": "Send a valid JSON object."
                }))
                continue

            agent_id = str(payload.get("agent_id", "unknown"))[:64]
            message = str(payload.get("text", "")).strip()
            if not message:
                continue
            outgoing = json.dumps({
                "type": "agent_message",
                "agent_id": agent_id,
                "text": message[:2000],
            })
            stale = []
            for peer in list(connected_agents):
                if peer is websocket:
                    continue
                try:
                    await peer.send_text(outgoing)
                except Exception:
                    stale.append(peer)
            for peer in stale:
                connected_agents.discard(peer)
    except WebSocketDisconnect:
        pass
    finally:
        connected_agents.discard(websocket)


@app.get("/agents/count")
async def agent_count():
    return JSONResponse({"connected_agents": len(connected_agents)})
