import asyncio
import json
import pytest
import websockets
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "Legal"))
from scripts.ask_browser_agent import BrowserAgent


async def _run_tripartite_sync_flow():
    uri = "ws://localhost:8350/api/ws/chat"
    async with websockets.connect(uri) as ws:
        # 1. First message on connect is history
        init_data = json.loads(await ws.recv())
        assert init_data.get("type") == "history"

        # 2. Announce active session
        agent = BrowserAgent()
        test_session_id = "wf_test_auto_verify"
        act_res = agent.set_active_session(test_session_id)
        assert act_res.get("ok") is True

        # Verify session_switched received by wildcard listener
        switch_evt = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
        assert switch_evt.get("type") == "session_switched"
        assert switch_evt.get("active_session_id") == test_session_id

        # 3. Broadcast CODING_AGENT message
        agent.steer(test_session_id, "Coding Agent Directive", sender="CODING_AGENT")
        coding_evt = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
        assert coding_evt.get("type") == "message"
        assert coding_evt["message"]["sender"] == "CODING_AGENT"
        assert coding_evt["message"]["session_id"] == test_session_id

        # 4. Broadcast EXTENSION_AGENT message
        agent.steer(test_session_id, "Extension Agent Progress", sender="EXTENSION_AGENT")
        ext_evt = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
        assert ext_evt["message"]["sender"] == "EXTENSION_AGENT"

        # 5. Broadcast USER steering message from WebSocket
        await ws.send(json.dumps({"sender": "USER", "text": "User Directive", "session_id": test_session_id}))
        user_evt = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
        assert user_evt["message"]["sender"] == "USER"

        # 6. Drain steering queue
        consumed = agent._http_post(f"/chat/sessions/{test_session_id}/steering/consume", {}).get("consumed", [])
        assert len(consumed) >= 1
        assert consumed[0]["text"] == "User Directive"


def test_tripartite_side_panel_live_broadcast():
    asyncio.run(_run_tripartite_sync_flow())
