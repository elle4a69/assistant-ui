import asyncio
import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Literal, Optional, Set, Any
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, HTTPException
from pydantic import BaseModel, Field, ConfigDict

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).resolve().parent / "tripartite_chat.db"

ActorType = Literal["CODING_AGENT", "EXTENSION_AGENT", "USER", "SYSTEM"]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db():
    try:
        conn = sqlite3.connect(str(DB_PATH))
        with conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS tripartite_messages (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    text TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    metadata TEXT
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_session_ts 
                ON tripartite_messages(session_id, timestamp)
            """)
        conn.close()
    except Exception as e:
        logger.error(f"Failed to initialize SQLite tripartite DB: {e}")


init_db()


class ChatMessageIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "sender": "USER",
                "text": "Please navigate to the invoice dashboard and export this month's PDF records.",
                "metadata": {
                    "priority": "high",
                    "channel": "slack_bridge",
                    "target_agent": "EXTENSION_AGENT",
                },
            }
        }
    )
    sender: str = Field(
        default="USER",
        description="Originating actor for the chat message. Accepted aliases: 'USER' / 'HUMAN', 'CODING_AGENT' / 'DEVELOPER', 'EXTENSION_AGENT' / 'PILOT', or 'SYSTEM'.",
        examples=["USER"],
    )
    text: str = Field(
        ...,
        min_length=1,
        description="Message content, command directive, or status report being broadcast into the session.",
        examples=["Please navigate to the invoice dashboard and export this month's PDF records."],
    )
    metadata: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Arbitrary structured metadata accompanying the message (e.g. action payloads, priority, telemetry tags).",
        examples=[{"priority": "high", "topic": "billing"}],
    )


class ActiveSessionIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "session_id": "sess_pilot_88492a"
            }
        }
    )
    session_id: str = Field(
        ...,
        min_length=1,
        description="Target session identifier to set as the active context across all tripartite clients.",
        examples=["sess_pilot_88492a"],
    )


class TripartiteMessageOut(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "c1f7a634-118e-4a6c-9473-b771e8473a21",
                "session_id": "sess_pilot_88492a",
                "sender": "EXTENSION_AGENT",
                "text": "Navigated to https://example.com/invoices. Discovered 14 invoice rows.",
                "timestamp": "2026-11-15T04:45:00.000Z",
                "metadata": {"elements_found": 14, "action": "navigate"},
            }
        }
    )
    id: str = Field(..., description="Unique UUID identifier of the message", examples=["c1f7a634-118e-4a6c-9473-b771e8473a21"])
    session_id: str = Field(..., description="Session identifier this message belongs to", examples=["sess_pilot_88492a"])
    sender: str = Field(..., description="Normalized actor identifier ('USER', 'CODING_AGENT', 'EXTENSION_AGENT', 'SYSTEM')", examples=["EXTENSION_AGENT"])
    text: str = Field(..., description="Text content of the message", examples=["Navigated to https://example.com/invoices."])
    timestamp: str = Field(..., description="ISO 8601 UTC timestamp of message creation", examples=["2026-11-15T04:45:00.000Z"])
    metadata: Optional[Dict[str, Any]] = Field(default=None, description="Attached metadata or action parameters", examples=[{"action": "navigate"}])


class SessionHistoryResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "session_id": "sess_pilot_88492a",
                "active_session_id": "sess_pilot_88492a",
                "messages": [
                    {
                        "id": "c1f7a634-118e-4a6c-9473-b771e8473a21",
                        "session_id": "sess_pilot_88492a",
                        "sender": "USER",
                        "text": "Log in to the dashboard",
                        "timestamp": "2026-11-15T04:40:00.000Z",
                        "metadata": {},
                    }
                ],
            }
        }
    )
    session_id: str = Field(..., description="Target session identifier queried", examples=["sess_pilot_88492a"])
    active_session_id: Optional[str] = Field(None, description="Currently active global session identifier", examples=["sess_pilot_88492a"])
    messages: List[TripartiteMessageOut] = Field(..., description="Chronological array of all messages recorded in this session")


class SteeringResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "session_id": "sess_pilot_88492a",
                "pending": [
                    {
                        "id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
                        "session_id": "sess_pilot_88492a",
                        "sender": "USER",
                        "text": "Stop clicking the submit button; change the email field first.",
                        "timestamp": "2026-11-15T04:46:10.000Z",
                        "metadata": {},
                    }
                ],
            }
        }
    )
    session_id: str = Field(..., description="Session identifier", examples=["sess_pilot_88492a"])
    pending: List[TripartiteMessageOut] = Field(..., description="Array of queued steering directives from the user")


class ConsumeSteeringResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "session_id": "sess_pilot_88492a",
                "consumed": [
                    {
                        "id": "9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d",
                        "session_id": "sess_pilot_88492a",
                        "sender": "USER",
                        "text": "Stop clicking the submit button; change the email field first.",
                        "timestamp": "2026-11-15T04:46:10.000Z",
                        "metadata": {},
                    }
                ],
            }
        }
    )
    session_id: str = Field(..., description="Session identifier", examples=["sess_pilot_88492a"])
    consumed: List[TripartiteMessageOut] = Field(..., description="Array of steering directives drained from the queue")


class ActiveSessionResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "active_session_id": "sess_pilot_88492a"
            }
        }
    )
    active_session_id: Optional[str] = Field(None, description="Current globally focused session identifier", examples=["sess_pilot_88492a"])


class TripartiteSessionHub:
    def __init__(self):
        self._connections: Dict[str, Set[WebSocket]] = {}
        self._wildcard_connections: Set[WebSocket] = set()
        self._history: Dict[str, List[dict]] = {}
        self._steering_queues: Dict[str, List[dict]] = {}
        self._active_session_id: Optional[str] = None
        self._lock = asyncio.Lock()

    def get_active_session_id(self) -> Optional[str]:
        return self._active_session_id

    def set_active_session_id(self, session_id: str):
        if session_id:
            self._active_session_id = session_id

    def _load_history_from_db(self, session_id: str) -> List[dict]:
        try:
            conn = sqlite3.connect(str(DB_PATH))
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, session_id, sender, text, timestamp, metadata FROM tripartite_messages WHERE session_id = ? ORDER BY timestamp ASC",
                (session_id,),
            )
            rows = cursor.fetchall()
            messages = []
            for r in rows:
                meta = None
                if r["metadata"]:
                    try:
                        meta = json.loads(r["metadata"])
                    except Exception:
                        meta = {}
                messages.append({
                    "id": r["id"],
                    "session_id": r["session_id"],
                    "sender": r["sender"],
                    "text": r["text"],
                    "timestamp": r["timestamp"],
                    "metadata": meta,
                })
            conn.close()
            return messages
        except Exception as e:
            logger.error(f"Error loading chat history from DB for {session_id}: {e}")
            return []

    def _save_message_to_db(self, msg: dict):
        try:
            conn = sqlite3.connect(str(DB_PATH))
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO tripartite_messages (id, session_id, sender, text, timestamp, metadata)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        msg["id"],
                        msg["session_id"],
                        msg["sender"],
                        msg["text"],
                        msg["timestamp"],
                        json.dumps(msg.get("metadata") or {}) if msg.get("metadata") else None,
                    ),
                )
            conn.close()
        except Exception as e:
            logger.error(f"Error saving message to DB: {e}")

    def get_history(self, session_id: str) -> List[dict]:
        if session_id not in self._history:
            self._history[session_id] = self._load_history_from_db(session_id)
        return list(self._history[session_id])

    async def register(self, session_id: str, ws: WebSocket):
        async with self._lock:
            if session_id in ("*", "active", "current", "global", "all"):
                self._wildcard_connections.add(ws)
            else:
                if session_id not in self._connections:
                    self._connections[session_id] = set()
                self._connections[session_id].add(ws)

    async def unregister(self, session_id: str, ws: WebSocket):
        async with self._lock:
            if ws in self._wildcard_connections:
                self._wildcard_connections.discard(ws)
            if session_id in self._connections:
                self._connections[session_id].discard(ws)
                if not self._connections[session_id]:
                    del self._connections[session_id]

    async def broadcast(
        self,
        session_id: str,
        sender: str,
        text: str,
        metadata: Optional[dict] = None,
    ) -> dict:
        norm_sender = sender.upper().strip()
        if norm_sender in ("CODING", "CODER", "DEVELOPER"):
            norm_sender = "CODING_AGENT"
        elif norm_sender in ("EXTENSION", "PILOT", "BROWSER"):
            norm_sender = "EXTENSION_AGENT"
        elif norm_sender in ("HUMAN", "ME"):
            norm_sender = "USER"
        elif norm_sender not in ("CODING_AGENT", "EXTENSION_AGENT", "USER", "SYSTEM"):
            norm_sender = "SYSTEM"

        msg = {
            "id": str(uuid.uuid4()),
            "session_id": session_id,
            "sender": norm_sender,
            "text": text,
            "timestamp": now_iso(),
            "metadata": metadata or {},
        }

        # Persist to DB and update in-memory cache
        self._save_message_to_db(msg)
        if session_id not in self._history:
            self._history[session_id] = self._load_history_from_db(session_id)
        self._history[session_id].append(msg)
        self.set_active_session_id(session_id)

        # If user message, queue into steering queue
        if norm_sender == "USER":
            if session_id not in self._steering_queues:
                self._steering_queues[session_id] = []
            self._steering_queues[session_id].append(msg)

        # Broadcast via WebSocket
        payload = json.dumps({"type": "message", "message": msg})
        recipients = set(self._connections.get(session_id, set())) | set(self._wildcard_connections)

        dead_sockets = set()
        for ws in recipients:
            try:
                await ws.send_text(payload)
            except Exception:
                dead_sockets.add(ws)

        if dead_sockets:
            async with self._lock:
                for ws in dead_sockets:
                    if session_id in self._connections:
                        self._connections[session_id].discard(ws)
                    self._wildcard_connections.discard(ws)

        return msg

    def peek_steering_messages(self, session_id: str) -> List[dict]:
        return list(self._steering_queues.get(session_id, []))

    def drain_steering_messages(self, session_id: str) -> List[dict]:
        q = self._steering_queues.get(session_id, [])
        self._steering_queues[session_id] = []
        return q


hub = TripartiteSessionHub()


def create_hub_router() -> APIRouter:
    router = APIRouter(prefix="", tags=["Tripartite Chat & Steering"])

    @router.websocket("/ws/chat")
    async def global_chat_ws(websocket: WebSocket):
        """Global WebSocket endpoint for real-time tripartite collaboration across all active sessions.

        Connect here to receive real-time broadcasts of all conversation, agent thoughts, and steering events
        across the currently focused session. Send JSON payloads containing {"session_id": "...", "sender": "USER", "text": "..."}.
        """
        await websocket.accept()
        await hub.register("active", websocket)
        try:
            active_sid = hub.get_active_session_id() or "current"
            history = hub.get_history(active_sid) if (active_sid and active_sid not in ("*", "current", "active", "global", "all")) else []
            await websocket.send_text(json.dumps({
                "type": "history",
                "session_id": active_sid,
                "active_session_id": hub.get_active_session_id(),
                "messages": history,
            }))

            while True:
                data = await websocket.receive_text()
                try:
                    payload = json.loads(data)
                except Exception:
                    payload = {"text": data, "sender": "USER"}

                target_session = payload.get("session_id") or hub.get_active_session_id() or "default"
                if target_session in ("current", "active", "*", "global", "all"):
                    target_session = hub.get_active_session_id() or "default"

                sender = payload.get("sender", "USER")
                text = payload.get("text", "")
                metadata = payload.get("metadata", {})
                if text.strip():
                    await hub.broadcast(target_session, sender, text, metadata)
        except WebSocketDisconnect:
            pass
        except Exception as e:
            logger.warning(f"Global WebSocket error: {e}")
        finally:
            await hub.unregister("active", websocket)

    @router.websocket("/ws/sessions/{session_id}/chat")
    async def session_chat_ws(websocket: WebSocket, session_id: str):
        """Session-scoped WebSocket endpoint for multi-agent interaction isolated to `session_id`.

        Subscribes to all events, agent actions, and human interventions belonging specifically
        to the specified session identifier.
        """
        await websocket.accept()
        actual_session = session_id
        if session_id in ("current", "active", "*", "global", "all"):
            actual_session = hub.get_active_session_id() or session_id

        await hub.register(session_id, websocket)
        try:
            history = hub.get_history(actual_session) if actual_session not in ("*", "current", "active", "global", "all") else []
            await websocket.send_text(json.dumps({
                "type": "history",
                "session_id": actual_session,
                "active_session_id": hub.get_active_session_id(),
                "messages": history,
            }))

            while True:
                data = await websocket.receive_text()
                try:
                    payload = json.loads(data)
                except Exception:
                    payload = {"text": data, "sender": "USER"}

                target_session = payload.get("session_id") or actual_session
                if target_session in ("current", "active", "*", "global", "all"):
                    target_session = hub.get_active_session_id() or "default"

                sender = payload.get("sender", "USER")
                text = payload.get("text", "")
                metadata = payload.get("metadata", {})
                if text.strip():
                    await hub.broadcast(target_session, sender, text, metadata)
        except WebSocketDisconnect:
            pass
        except Exception as e:
            logger.warning(f"WebSocket error on session {session_id}: {e}")
        finally:
            await hub.unregister(session_id, websocket)

    @router.get(
        "/chat/sessions/{session_id}/history",
        summary="Retrieve Session Chat History",
        description="Returns the complete chronological log of messages exchanged between the Human User, Coding Agent, and Extension Pilot within the specified `session_id`. Stored in SQLite for instant retrieval.",
        response_description="Array of messages with sender attribution and metadata.",
        response_model=SessionHistoryResponse,
    )
    async def get_session_history(session_id: str):
        """Retrieve all recorded messages for a specific session ordered by timestamp ascending."""
        target = session_id
        if session_id in ("current", "active", "*", "global", "all"):
            target = hub.get_active_session_id() or session_id
        return {
            "session_id": target,
            "active_session_id": hub.get_active_session_id(),
            "messages": hub.get_history(target),
        }

    @router.post(
        "/chat/sessions/{session_id}/messages",
        summary="Broadcast Chat Message to Session",
        description="Injects a message into the specified session from any actor (`USER`, `CODING_AGENT`, `EXTENSION_AGENT`, or `SYSTEM`). Automatically persists the message to SQLite and broadcasts it in real-time over connected WebSockets.",
        response_description="Confirmation and the persisted message object.",
    )
    async def post_session_message(session_id: str, payload: ChatMessageIn):
        """Broadcast and persist a new message to the tripartite session."""
        target = session_id
        if session_id in ("current", "active", "*", "global", "all"):
            target = hub.get_active_session_id() or "default"
        msg = await hub.broadcast(target, payload.sender, payload.text, payload.metadata)
        return {"ok": True, "message": msg}

    @router.get(
        "/chat/sessions/{session_id}/steering",
        summary="Peek Pending Steering Directives",
        description="Inspects unconsumed steering instructions sent by the user for an in-flight autonomous agent run. Allows agents to preview upcoming steering changes without acknowledging or removing them.",
        response_description="List of pending steering messages awaiting consumption.",
        response_model=SteeringResponse,
    )
    async def get_steering_messages(session_id: str):
        """Inspect pending user steering directives without consuming them from the queue."""
        target = session_id
        if session_id in ("current", "active", "*", "global", "all"):
            target = hub.get_active_session_id() or session_id
        return {
            "session_id": target,
            "pending": hub.peek_steering_messages(target),
        }

    @router.post(
        "/chat/sessions/{session_id}/steering/consume",
        summary="Drain and Consume Steering Directives",
        description="Retrieves all queued user steering messages for the agent run and purges them from the queue, confirming that the agent has acknowledged and incorporated the human's direction.",
        response_description="Array of consumed steering messages that were cleared from the queue.",
        response_model=ConsumeSteeringResponse,
    )
    async def consume_steering_messages(session_id: str):
        """Drain and consume pending steering instructions from the queue."""
        target = session_id
        if session_id in ("current", "active", "*", "global", "all"):
            target = hub.get_active_session_id() or session_id
        return {
            "session_id": target,
            "consumed": hub.drain_steering_messages(target),
        }

    @router.get(
        "/chat/active-session",
        summary="Get Active Global Session ID",
        description="Retrieves the session ID currently marked as globally active and focused across connected panels and extension instances.",
        response_description="Current active session ID.",
        response_model=ActiveSessionResponse,
    )
    async def get_active_session():
        """Retrieve the identifier of the currently focused global session."""
        return {"active_session_id": hub.get_active_session_id()}

    @router.post(
        "/chat/active-session",
        summary="Set Active Global Session ID",
        description="Switches the globally active session focus to `session_id`, notifying all connected WebSocket listeners so their user interfaces switch views in sync.",
        response_description="Confirmation and the updated active session ID.",
    )
    async def set_active_session(payload: ActiveSessionIn):
        """Set the globally active session and broadcast switch notification to all clients."""
        hub.set_active_session_id(payload.session_id)
        history = hub.get_history(payload.session_id)
        sync_payload = json.dumps({
            "type": "session_switched",
            "active_session_id": payload.session_id,
            "session_id": payload.session_id,
            "messages": history,
        })
        async with hub._lock:
            recipients = list(hub._wildcard_connections)
        for ws in recipients:
            try:
                await ws.send_text(sync_payload)
            except Exception:
                pass
        return {"ok": True, "active_session_id": payload.session_id}

    return router
