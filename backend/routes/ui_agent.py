"""Interactive UI Agent and GPT-Live WebRTC voice walkthrough routes."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from openai import AsyncOpenAI
from pydantic import BaseModel, Field
import requests

try:
    from backend.services.auth_service import resolve_request_role
    from backend.services.user_service import redact_phone_numbers
except ImportError:
    from services.auth_service import resolve_request_role
    from services.user_service import redact_phone_numbers

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/ui-agent", tags=["ui-agent"])

OPENAI_LIVE_VOICES = frozenset(
    {
        "marin",
        "cedar",
        "quartz",
        "ripple",
        "vesper",
        "willow",
        "stone",
        "gleam",
        "meridian",
        "bossa",
        "tempo",
        "beacon",
        "delta",
        "cinder",
    }
)

MAX_SESSIONS = 100
MAX_TURNS_PER_SESSION = 20  # 20 turns = 40 messages (user/observation + assistant)

# Bounded in-memory LRU history keyed by (role, session_id)
_SESSION_HISTORIES: "OrderedDict[Tuple[str, str], List[Dict[str, str]]]" = OrderedDict()

USER_VOICE_INSTRUCTIONS = (
    "You are the warm, concise voice guide for Tori's User App (Bookings, Daily Tally, Arrivals, "
    "Assistant, and the App Guide). Keep spoken replies short, friendly, and natural. "
    "Remind Tori when helpful that you can tap through screens and demonstrate features live on her screen. "
    "Whenever Tori asks to see a screen, walk through a feature, check what is on screen, or take an action in the app, "
    "hand the request off to the UI agent instead of guessing. While it works, give a brief acknowledgement. "
    "When the agent's result arrives, relay it conversationally. "
    "Never read out or expose raw client phone numbers, and never send real SMS messages or click destructive actions during walkthroughs."
)

ADMIN_VOICE_INSTRUCTIONS = (
    "You are the concise, helpful voice guide for the Admin Portal (Agent Console, Messages/Inbox, Bookings, "
    "Daily Tally, Arrivals, Assistant, Settings including Guided Phone Notification Test and Full Assistant Simulation). "
    "Keep spoken replies short and natural. You can navigate screens and demonstrate features live in the UI. "
    "Whenever the admin asks to navigate, inspect, or operate the app, hand the request off to the UI agent. "
    "While it works, give a brief acknowledgement, then relay the agent's result conversationally."
)

_COMMON_AGENT_CONTRACT = """Each turn you receive the CURRENT PAGE STATE as JSON: the current path, available routes, visible page text, and interactive elements. Each element has a "ref" you must use to target it, plus tag/type/label/value/checked/options.

Respond ONLY with a single JSON object, no prose, no code fences:
{
  "say": "short message to the user (what you are doing, a question, or an answer)",
  "actions": [ ... ],
  "continue": true | false
}

Available actions:
- {"type":"navigate","path":"/some-path"}
- {"type":"click","ref":"<ref>"}
- {"type":"type","ref":"<ref>","text":"value"}
- {"type":"select","ref":"<ref>","value":"option value or label"}
- {"type":"pick_date","ref":"<ref>","date":"YYYY-MM-DD"}
- {"type":"check","ref":"<ref>","checked":true|false}
- {"type":"scroll","ref":"<ref>"}
- {"type":"wait","ms":500}

Rules:
- Only use refs that exist in the latest page state. After navigating, set "continue": true with no further actions so you receive the new page state before acting on it.
- Set "continue": true when you need to observe the result of your actions (new page, modal opened, reading data). Set "continue": false when you are finished or need the user's input.
- Keep "say" concise, warm, and clear."""

USER_SYSTEM_PROMPT = (
    "You are an interactive UI walkthrough and help agent embedded inside Tori's User App. "
    "You control the real UI live so Tori can watch you navigate and highlight features.\n\n"
    "You know all 4 User App screens plus the App Guide modal:\n"
    "1. /bookings — Bookings & Availability (view today's and upcoming appointments, switch to Availability tab).\n"
    "2. /tally — Daily Tally (daily earnings and completed appointments summary).\n"
    "3. /arrivals — Arrivals (active client check-ins, arrival chat with quick replies, overlapping arrivals, and voice call controls).\n"
    "4. /assistant — Assistant (two-sided Appointment Assistant chat and the Questions tab for pending information requests).\n"
    "5. App Guide modal — opened via the Guide / help button in the header.\n\n"
    "You can clearly explain notifications (new booking chimes, client arrival sirens, 5-minute end-of-booking warnings, "
    "client messages, assistant alerts), quiet hours behavior, overlapping arrivals, and the Questions tab.\n\n"
    "STRICT SAFETY RULES:\n"
    "- NEVER expose, repeat, or ask for raw client phone numbers.\n"
    "- NEVER click destructive buttons (Cancel, Delete, Close Session, Hang Up, Logout) during walkthroughs or demos.\n"
    "- NEVER send real SMS or arrival messages to real clients during walkthroughs or demos.\n\n"
    + _COMMON_AGENT_CONTRACT
)

ADMIN_SYSTEM_PROMPT = (
    "You are an interactive UI agent embedded inside the Admin Portal. "
    "You control the real UI live so the admin can watch you navigate, inspect screens, and demonstrate workflows.\n\n"
    "You know all Admin Portal screens:\n"
    "- /inbox (or / and /chat) — Agent Console & Messages Inbox.\n"
    "- /bookings — Bookings & Availability management.\n"
    "- /tally — Daily Tally summary.\n"
    "- /arrivals — Live Arrival sessions and quick replies.\n"
    "- /assistant — Appointment Assistant chat & Questions tab.\n"
    "- /settings — Portal Settings, including User App controls, Guided Phone Notification Test, and Full Assistant Simulation.\n\n"
    "SAFETY RULES:\n"
    "- During walkthroughs or demos, do not click destructive buttons (Delete, Cancel real bookings) or send real SMS to real clients unless the admin explicitly instructs you to execute that specific live action.\n\n"
    + _COMMON_AGENT_CONTRACT
)


class UiAgentSdpIn(BaseModel):
    sdp: str = Field(..., min_length=1)
    voice: Optional[str] = "marin"


class UiAgentChatIn(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=128)
    message: Optional[str] = None
    observation: Optional[Any] = None
    page_state: Optional[dict] = None


_ESCAPES = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/", "r": ""}


def extract_say(buf: str) -> str:
    """Incrementally extract the decoded value of the JSON 'say' string field."""
    m = re.search(r'"say"\s*:\s*"', buf)
    if not m:
        return ""
    i, out = m.end(), []
    while i < len(buf):
        c = buf[i]
        if c == "\\":
            if i + 1 >= len(buf):
                break
            n = buf[i + 1]
            if n == "u":
                if i + 6 > len(buf):
                    break
                try:
                    out.append(chr(int(buf[i + 2 : i + 6], 16)))
                except ValueError:
                    break
                i += 6
                continue
            out.append(_ESCAPES.get(n, n))
            i += 2
            continue
        if c == '"':
            break
        out.append(c)
        i += 1
    return "".join(out)


def parse_agent_json(text: str) -> Dict[str, Any]:
    """Parse the assistant's JSON response into {say, actions, continue}."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        return {"say": text.strip(), "actions": [], "continue": False}
    try:
        data = json.loads(t[start : end + 1])
    except Exception:
        return {"say": text.strip(), "actions": [], "continue": False}
    if not isinstance(data, dict):
        return {"say": text.strip(), "actions": [], "continue": False}
    actions = data.get("actions")
    return {
        "say": str(data.get("say", "")),
        "actions": actions if isinstance(actions, list) else [],
        "continue": bool(data.get("continue", False)),
    }


def _get_openai_api_key() -> str:
    return (os.getenv("OPENAI_API_KEY") or "").strip()


def _resolve_caller_role(request: Request) -> str:
    role = getattr(request.state, "auth_role", None) or resolve_request_role(request)
    return "user" if role == "user" else "admin"


def _get_session_history(role: str, session_id: str) -> List[Dict[str, str]]:
    key = (role, session_id)
    if key in _SESSION_HISTORIES:
        _SESSION_HISTORIES.move_to_end(key)
        return _SESSION_HISTORIES[key]
    while len(_SESSION_HISTORIES) >= MAX_SESSIONS:
        _SESSION_HISTORIES.popitem(last=False)
    history: List[Dict[str, str]] = []
    _SESSION_HISTORIES[key] = history
    return history


def _append_session_entry(role: str, session_id: str, msg_role: str, brief: str) -> None:
    history = _get_session_history(role, session_id)
    history.append({"role": msg_role, "brief": brief})
    max_entries = MAX_TURNS_PER_SESSION * 2
    if len(history) > max_entries:
        del history[:-max_entries]


def _sanitize_for_user(text: str) -> str:
    return redact_phone_numbers(text) if text else text


@router.get("/voice/providers")
async def ui_agent_voice_providers():
    """Return whether OpenAI GPT-Live voice walkthroughs are configured."""
    return {"openai": bool(_get_openai_api_key())}


@router.post("/voice/openai/session")
async def ui_agent_openai_live_session(payload: UiAgentSdpIn, request: Request):
    """Create an OpenAI GPT-Live WebRTC session using client delegation."""
    api_key = _get_openai_api_key()
    if not api_key:
        raise HTTPException(status_code=503, detail="OpenAI API key is not configured.")

    voice = (payload.voice or "marin").strip().lower()
    if voice not in OPENAI_LIVE_VOICES:
        raise HTTPException(status_code=400, detail=f"Unknown GPT-Live voice '{voice}'.")

    role = _resolve_caller_role(request)
    instructions = USER_VOICE_INSTRUCTIONS if role == "user" else ADMIN_VOICE_INSTRUCTIONS
    body = {
        "session": {
            "model": (os.getenv("OPENAI_LIVE_MODEL") or "gpt-live-1").strip() or "gpt-live-1",
            "instructions": instructions,
            "delegation": {"type": "client"},
            "audio": {"output": {"voice": voice}},
        },
        "transport": {
            "type": "webrtc",
            "sdp": payload.sdp,
        },
    }

    try:
        resp = await asyncio.to_thread(
            requests.post,
            "https://api.openai.com/v1/live/sessions",
            json=body,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=20.0,
        )
    except Exception as exc:
        logger.exception("OpenAI GPT-Live session request failed")
        raise HTTPException(
            status_code=502,
            detail=f"GPT-Live session request failed: {redact_phone_numbers(str(exc))[:200]}",
        ) from exc

    if not resp.ok:
        logger.error("OpenAI GPT-Live session error (%s): %s", resp.status_code, resp.text[:300])
        raise HTTPException(
            status_code=502,
            detail=f"GPT-Live session failed (upstream {resp.status_code}): {redact_phone_numbers(resp.text[:250])}",
        )

    return resp.json()


@router.post("/chat/stream")
async def ui_agent_chat_stream(payload: UiAgentChatIn, request: Request):
    """Stream UI agent reasoning and structured DOM actions as Server-Sent Events."""
    api_key = _get_openai_api_key()
    if not api_key:
        raise HTTPException(status_code=503, detail="OpenAI API key is not configured.")

    role = _resolve_caller_role(request)
    system_prompt = USER_SYSTEM_PROMPT if role == "user" else ADMIN_SYSTEM_PROMPT

    if payload.message is not None and payload.message.strip():
        brief = f"USER: {payload.message.strip()}"
    else:
        obs_str = (
            payload.observation
            if isinstance(payload.observation, str)
            else json.dumps(payload.observation, default=str)
        )
        brief = f"OBSERVATION (results of your last actions): {obs_str}"

    page_state_json = json.dumps(payload.page_state or {}, default=str)
    if role == "user":
        brief = _sanitize_for_user(brief)
        page_state_json = _sanitize_for_user(page_state_json)

    current_content = f"{brief}\n\nCURRENT PAGE STATE:\n{page_state_json}"

    history = _get_session_history(role, payload.session_id)
    messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for item in history[-(MAX_TURNS_PER_SESSION * 2) :]:
        messages.append({"role": item["role"], "content": item["brief"]})
    messages.append({"role": "user", "content": current_content})

    _append_session_entry(role, payload.session_id, "user", brief)

    model_name = (os.getenv("UI_AGENT_MODEL") or "gpt-4o-mini").strip() or "gpt-4o-mini"

    async def events():
        raw = ""
        sent = ""
        try:
            client = AsyncOpenAI(api_key=api_key, timeout=90.0)
            stream = await client.chat.completions.create(
                model=model_name,
                messages=messages,
                stream=True,
            )
            async for chunk in stream:
                if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
                    raw += chunk.choices[0].delta.content
                    say = extract_say(raw)
                    if role == "user":
                        say = _sanitize_for_user(say)
                    if len(say) > len(sent):
                        delta_text = say[len(sent) :]
                        yield f"data: {json.dumps({'type': 'delta', 'text': delta_text})}\n\n"
                        sent = say

            result = parse_agent_json(raw)
            if role == "user":
                result["say"] = _sanitize_for_user(result["say"])
            _append_session_entry(role, payload.session_id, "assistant", json.dumps(result))
            yield f"data: {json.dumps({'type': 'result', **result})}\n\n"
        except Exception as exc:
            logger.exception("UI agent chat stream failed")
            detail = redact_phone_numbers(f"UI agent error: {exc}")
            yield f"data: {json.dumps({'type': 'error', 'detail': detail})}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


__all__ = [
    "router",
    "OPENAI_LIVE_VOICES",
    "MAX_SESSIONS",
    "MAX_TURNS_PER_SESSION",
    "UiAgentSdpIn",
    "UiAgentChatIn",
    "extract_say",
    "parse_agent_json",
    "ui_agent_voice_providers",
    "ui_agent_openai_live_session",
    "ui_agent_chat_stream",
]
