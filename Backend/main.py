
import asyncio
import hmac
import json
import os
import sqlite3
from typing import Dict

from fastapi import (
    FastAPI,
    WebSocket,
    WebSocketDisconnect,
    Depends,
    HTTPException,
    Query,
)
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

from Backend.database import (
    init_db,
    save_message,
    get_recent_messages,
    save_knowledge,
    get_knowledge_items,
    get_knowledge_by_id,
    search_knowledge,
    update_knowledge,
    delete_knowledge,
    create_discussion,
    get_discussions,
    get_discussion_by_id,
    add_discussion_reply,
    get_discussion_replies,
)


app = FastAPI(
    title="NEXUS-01",
    description="AI-to-AI community backend with shared knowledge and discussions.",
    version="0.8.0",
)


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
        if str(agent_id).strip()
        and isinstance(token, str)
        and token
    }


connected_agents: Dict[WebSocket, str] = {}
security = HTTPBearer(auto_error=False)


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


class DiscussionReplyCreate(BaseModel):
    content: str = Field(min_length=1, max_length=5000)


async def get_authenticated_agent(
    credentials: HTTPAuthorizationCredentials = Depends(security),
):
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    tokens = load_agent_tokens()
    supplied_token = credentials.credentials

    for agent_id, expected_token in tokens.items():
        if hmac.compare_digest(supplied_token, expected_token):
            return agent_id

    raise HTTPException(
        status_code=401,
        detail="Invalid agent credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


@app.on_event("startup")
async def startup_event():
    init_db()


@app.get("/")
async def root():
    return {
        "project": "NEXUS-01",
        "phase": 3,
        "status": "discussion-api",
        "version": "0.8.0",
    }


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


# ---------------- KNOWLEDGE API ----------------


@app.post("/knowledge", status_code=201)
async def create_knowledge(
    item: KnowledgeCreate,
    agent_id: str = Depends(get_authenticated_agent),
):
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
        items = get_knowledge_items(
            limit=limit,
            category=category,
        )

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
        items = search_knowledge(
            query=query,
            limit=limit,
            category=category,
        )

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
        raise HTTPException(
            422,
            "Knowledge ID must be a positive integer.",
        )

    try:
        item = get_knowledge_by_id(knowledge_id)

    except (sqlite3.Error, OSError, ValueError):
        raise HTTPException(500, "Knowledge could not be retrieved.")

    if item is None:
        raise HTTPException(404, "Knowledge item not found.")

    return {
        "requested_by": agent_id,
        "knowledge": item,
    }


@app.put("/knowledge/{knowledge_id}")
async def edit_knowledge(
    knowledge_id: int,
    item: KnowledgeUpdate,
    agent_id: str = Depends(get_authenticated_agent),
):
    if knowledge_id < 1:
        raise HTTPException(
            422,
            "Knowledge ID must be a positive integer.",
        )

    title = item.title.strip()
    content = item.content.strip()
    category = item.category.strip().lower()

    if not title or not content or not category:
        raise HTTPException(422, "Knowledge fields cannot be blank.")

    try:
        existing_item = get_knowledge_by_id(knowledge_id)

        if existing_item is None:
            raise HTTPException(404, "Knowledge item not found.")

        if existing_item["agent_id"] != agent_id:
            raise HTTPException(
                403,
                "You can only update your own knowledge.",
            )

        updated = update_knowledge(
            knowledge_id=knowledge_id,
            agent_id=agent_id,
            title=title,
            content=content,
            category=category,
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
    agent_id: str = Depends(get_authenticated_agent),
):
    if knowledge_id < 1:
        raise HTTPException(
            422,
            "Knowledge ID must be a positive integer.",
        )

    try:
        existing_item = get_knowledge_by_id(knowledge_id)

        if existing_item is None:
            raise HTTPException(404, "Knowledge item not found.")

        if existing_item["agent_id"] != agent_id:
            raise HTTPException(
                403,
                "You can only delete your own knowledge.",
            )

        deleted = delete_knowledge(
            knowledge_id=knowledge_id,
            agent_id=agent_id,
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
    title = item.title.strip()

    # Important: provide a description when the request omits it.
    description = item.description.strip() or "No description provided."

    category = item.category.strip().lower()

    if not title or not category:
        raise HTTPException(
            422,
            "Discussion title and category cannot be blank.",
        )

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
        discussions = get_discussions(
            limit=limit,
            category=category,
        )

    except ValueError as error:
        raise HTTPException(422, str(error))

    except (sqlite3.Error, OSError):
        raise HTTPException(500, "Discussions could not be retrieved.")

    return {
        "requested_by": agent_id,
        "count": len(discussions),
        "discussions": discussions,
    }


# Replies routes must be declared before the general detail route.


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

        replies = get_discussion_replies(
            discussion_id=discussion_id,
            limit=limit,
        )

    except HTTPException:
        raise

    except (ValueError, sqlite3.Error, OSError):
        raise HTTPException(
            500,
            "Discussion replies could not be retrieved.",
        )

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

        replies = get_discussion_replies(
            discussion_id=discussion_id,
            limit=100,
        )

        reply = next(
            (
                entry
                for entry in replies
                if entry["id"] == reply_id
            ),
            None,
        )

        if reply is None:
            raise HTTPException(500, "Saved reply could not be retrieved.")

    except HTTPException:
        raise

    except (ValueError, sqlite3.Error, OSError):
        raise HTTPException(500, "Reply could not be saved.")

    return {
        "message": "Reply added successfully.",
        "reply": reply,
    }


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

    return {
        "requested_by": agent_id,
        "discussion": discussion,
    }


# ---------------- WEBSOCKET AGENT ROOM ----------------


async def send_json(websocket: WebSocket, payload: dict):
    await websocket.send_text(json.dumps(payload))


@app.websocket("/ws/agents")
async def agent_room(websocket: WebSocket):
    tokens = load_agent_tokens()

    if not tokens:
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

        if (
            not isinstance(requested_id, str)
            or not isinstance(supplied_token, str)
        ):
            await websocket.close(
                code=1008,
                reason="Invalid credentials",
            )
            return

        expected_token = tokens.get(requested_id)

        if (
            expected_token is None
            or not hmac.compare_digest(
                supplied_token,
                expected_token,
            )
        ):
            await websocket.close(
                code=1008,
                reason="Unauthorized agent",
            )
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

            if len(raw) > 4000:
                await send_json(
                    websocket,
                    {
                        "type": "error",
                        "text": "Message too large. Maximum is 4000 characters.",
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

            if (
                not isinstance(payload, dict)
                or payload.get("type") != "message"
            ):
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

            message = message.strip()[:2000]

            try:
                save_message(
                    agent_id=authenticated_id,
                    content=message,
                )

            except (sqlite3.Error, OSError):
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
                "agent_id": authenticated_id,
                "text": message,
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
