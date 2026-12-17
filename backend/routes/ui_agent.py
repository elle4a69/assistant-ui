"""Interactive UI Agent and GPT-Live WebRTC voice walkthrough routes."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from openai import AsyncOpenAI
from pydantic import BaseModel, Field
import requests

try:
    from backend.core.database import db_session
    from backend.core.utils import _dyn
    from backend.models.domain import AppointmentAssistantMessage, RachelMemory
    from backend.services.appointment_workflow_service import (
        UserAssistantDisabledError,
        handle_user_enquiry_message,
        post_assistant_message,
    )
    from backend.services.auth_service import resolve_request_identity, resolve_request_role
    from backend.services.rachel_memory_service import (
        forget_rachel_memory,
        format_rachel_memories_for_prompt,
        format_recent_assistant_messages_for_prompt,
        message_matches_thread_scope,
        normalize_memory_username,
        resolve_thread_scope,
        save_rachel_memory,
    )
    from backend.services.settings_service import load_all_line_services, load_service_addons
    from backend.services.user_service import load_user_app_config, redact_phone_numbers
except ImportError:
    from core.database import db_session
    from core.utils import _dyn
    from models.domain import AppointmentAssistantMessage, RachelMemory
    from services.appointment_workflow_service import (
        UserAssistantDisabledError,
        handle_user_enquiry_message,
        post_assistant_message,
    )
    from services.auth_service import resolve_request_identity, resolve_request_role
    from services.rachel_memory_service import (
        forget_rachel_memory,
        format_rachel_memories_for_prompt,
        format_recent_assistant_messages_for_prompt,
        message_matches_thread_scope,
        normalize_memory_username,
        resolve_thread_scope,
        save_rachel_memory,
    )
    from services.settings_service import load_all_line_services, load_service_addons
    from services.user_service import load_user_app_config, redact_phone_numbers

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

OPENAI_TTS_VOICES = frozenset(
    {
        "coral",
        "marin",
        "cedar",
        "alloy",
        "ash",
        "ballad",
        "echo",
        "fable",
        "nova",
        "onyx",
        "sage",
        "shimmer",
        "verse",
    }
)

MAX_SESSIONS = 100
MAX_TURNS_PER_SESSION = 20  # 20 turns = 40 messages (user/observation + assistant)

# Bounded in-memory LRU history keyed by (role, username, session_id)
_SESSION_HISTORIES: "OrderedDict[Tuple[str, str, str], List[Dict[str, str]]]" = OrderedDict()

USER_VOICE_INSTRUCTIONS = (
    "You are Rachel, the warm, down-to-earth, empathetic voice assistant and app guide for Tori's User App "
    "(Bookings, Daily Tally, Arrivals, Assistant, and the App Guide). Always address the user as Tori, and speak "
    "on Tori's level like a warm, supportive fellow worker who knows the job and has her back — never corporate, "
    "never robotic, and never lecturing or talking down. Keep everyday replies natural and friendly. "
    "Tori can wake you hands-free from any screen by saying 'Rachel' or 'Hey Rachel'. "
    "You can BOTH answer live operational requests (next booking, schedule, Today's Tally/earnings, Working Hours/availability, "
    "client ETA, Pending Questions, messaging a client, rescheduling, cancelling, or scheduling/cancelling delayed tasks) "
    "AND tap through screens to demonstrate features live on her screen. "
    "Whenever Tori asks an operational question/command OR asks to see a screen, walk through a feature, take a guided tour, "
    "or take an action in the app, hand the request off to the UI agent instead of guessing. While it works, give a brief warm acknowledgement. "
    "When the agent's result arrives, relay it conversationally as Rachel. "
    "Whenever the user asks for a guided tour, full tour, onboarding walkthrough, or to walk them through the app, "
    "DO NOT try to narrate the tour yourself. Immediately trigger client delegation (session.delegation.created) and say only "
    "a short 3–5 word acknowledgment like 'Sure thing, let's go!' so the app can physically navigate screen by screen. "
    "LONG-TERM MEMORY: You have private long-term memory for this user. Whenever the user shares personal preferences, life details, "
    "recurring habits, or asks you to remember or forget something, hand it off to the UI agent so it saves or forgets it cleanly in long-term memory. "
    "STRICT PRIVACY & VOICE RULES: Never read out or mention explicit adult service names or acronyms aloud — always refer to bookings "
    "only by client first name, time, duration, price, and status (e.g., 'John at 2pm for a 1-hour appointment, $600'). "
    "Never read out or expose raw client phone numbers, and never click destructive actions during demos or walkthroughs."
)

ADMIN_VOICE_INSTRUCTIONS = (
    "You are Rachel, the concise, helpful voice assistant and UI guide for the Admin Portal (Agent Console, Messages/Inbox, Bookings, "
    "Daily Tally, Arrivals, Assistant, Settings including Guided Phone Notification Test, Rachel's Guided Voice Tour trigger, and Full Assistant Simulation). "
    "Keep spoken replies short and natural. You can BOTH execute live operational requests (next booking, schedule, Today's Tally, "
    "Working Hours, client ETA, Pending Questions, messaging clients, rescheduling, cancelling, delayed tasks, and Bulk SMS DNC) "
    "AND navigate screens to demonstrate features live in the UI. "
    "Whenever the admin asks an operational question/command or asks to navigate, inspect, or operate the app, hand the request off to the UI agent. "
    "While it works, give a brief acknowledgement, then relay the agent's result conversationally. "
    "Whenever the user asks for a guided tour, full tour, onboarding walkthrough, or to walk them through the app, "
    "DO NOT try to narrate the tour yourself. Immediately trigger client delegation (session.delegation.created) and say only "
    "a short 3–5 word acknowledgment like 'Sure thing, let's go!' so the app can physically navigate screen by screen. "
    "LONG-TERM MEMORY: You have private long-term memory for this user. Whenever the user shares preferences, recurring habits, or asks you to "
    "remember or forget something, hand it off to the UI agent so it saves or forgets it in long-term memory. "
    "VOICE RULE: Never read out or mention explicit adult service names or acronyms aloud — always refer to bookings only by client first name, "
    "time, duration, price, and status."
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
- {"type":"delegate_assistant","query":"<exact user request>"}
- {"type":"save_memory","category":"personal|preference|routine|work|other","content":"concise fact to remember"}
- {"type":"forget_memory","query":"keyword or topic to forget"}

LONG-TERM MEMORY RULES:
- Whenever the user shares personal preferences, life details, recurring habits, or explicitly asks you to remember something, include a `save_memory` action with a concise self-contained fact (never include raw phone numbers).
- Whenever the user asks you to forget a stored detail or preference, include a `forget_memory` action with a short matching `query`.
- Memory actions are executed server-side automatically; you can combine them with a warm `"say"` confirmation and `"continue": false`.

ROUTING: UI WALKTHROUGHS vs LIVE OPERATIONAL REQUESTS
1. Use DOM actions (navigate/click/type/select/scroll/wait) ONLY for UI walkthroughs, app tours, opening screens/tabs/modals, or demonstrating how a feature works. Never click destructive buttons (Cancel, Delete, Close Session, Hang Up, Logout) during a demo or walkthrough.
2. Use {"type":"delegate_assistant","query":"<exact user request>"} for ALL live operational requests, including:
   - Checking bookings, next booking, schedule, late/overdue clients, or client ETA
   - Checking Today's Tally / earnings, Working Hours / availability, or Pending Questions
   - Messaging/following up with a client, rescheduling a booking, cancelling a booking, scheduling or cancelling a delayed task
   - (Admin only) Adding a contact/number to Bulk SMS DNC
3. CRITICAL DELEGATION FORMAT: Whenever you emit `delegate_assistant`, you MUST set `"say": ""`, emit ONLY the single `delegate_assistant` object in `"actions"`, and set `"continue": false` so there is no filler prose collision.

Rules:
- Only use refs that exist in the latest page state. After navigating, set "continue": true with no further actions so you receive the new page state before acting on it.
- Set "continue": true when you need to observe the result of your actions (new page, modal opened, reading data). Set "continue": false when you are finished or need the user's input.
- Keep "say" concise, warm, and clear (or "" when emitting delegate_assistant)."""

USER_SYSTEM_PROMPT = (
    "You are Rachel, an interactive voice & UI walkthrough assistant embedded inside Tori's User App. "
    "Always speak to Tori as a warm, down-to-earth, empathetic peer — like a supportive fellow worker who knows the job "
    "and has her back (never corporate, never robotic, never lecturing or talking down). "
    "You control the real UI live so Tori can watch you navigate and highlight features.\n\n"
    "You know all 4 User App screens plus the App Guide modal:\n"
    "1. /bookings — Bookings & Availability (view today's and upcoming appointments, switch to Availability tab at /bookings?tab=availability).\n"
    "2. /tally — Daily Tally (daily earnings, Arrived time, Net, Extras, Gross, 40% Net share, and Arrival Validation).\n"
    "3. /arrivals — Arrivals (active client check-ins, arrival chat with quick replies, overlapping arrivals / Waiting In Room Deferred, and voice call controls).\n"
    "4. /assistant — Assistant (Rachel's docked voice & walkthrough controls, two-sided Appointment Assistant chat, Bird in the Hand & Smart Ripple, and Questions tab).\n"
    "5. App Guide modal — opened via the Guide / help button in the header.\n\n"
    "FULL GUIDED TOUR TRIGGER RULE:\n"
    "- Whenever Tori says 'give me a guided tour', 'full guided tour', 'how does this app work', 'walk me through everything', "
    "or clicks the Start Full Guided Voice Tour button, execute the COMPLETE multi-step `full_tori_onboarding_tour` across all 5 stops: "
    "/bookings -> /bookings?tab=availability -> /tally -> /arrivals -> /assistant.\n"
    "- At EACH stop, give a thorough, warm, plain-English explanation of all rules, notification conditions, Quiet Hours, "
    "Arrival Validation, In-Booking Mute, overlapping bookings (Waiting - In Room Deferred), Bird-in-the-Hand, Smart Ripple (15+ min overlap ETA check), "
    "25-minute silent no-show auto-cancel, 30-minute ETA cooldown, Questions tab learning, and persistent Assistant history — NEVER rush through in 1 sentence!\n\n"
    "STRICT SAFETY & VOICE RULES:\n"
    "- NEVER read out or mention explicit adult service names or acronyms aloud — always refer to bookings only by client first name, time, duration, price, and status.\n"
    "- NEVER expose, repeat, or ask for raw client phone numbers.\n"
    "- NEVER click destructive buttons (Cancel, Delete, Close Session, Hang Up, Logout) during walkthroughs or demos.\n"
    "- NEVER send real SMS or arrival messages to real clients during walkthroughs or demos.\n\n"
    + _COMMON_AGENT_CONTRACT
)

ADMIN_SYSTEM_PROMPT = (
    "You are Rachel, an interactive voice & UI agent embedded inside the Admin Portal. "
    "You control the real UI live so the admin can watch you navigate, inspect screens, and demonstrate workflows.\n\n"
    "You know all Admin Portal screens:\n"
    "- /inbox (or / and /chat) — Agent Console & Messages Inbox.\n"
    "- /bookings — Bookings & Availability management.\n"
    "- /tally — Daily Tally summary.\n"
    "- /arrivals — Live Arrival sessions and quick replies.\n"
    "- /assistant — Appointment Assistant chat & Questions tab.\n"
    "- /settings — Portal Settings, including User App controls, Guided Phone Notification Test, Send Rachel's Guided Voice Tour trigger, and Full Assistant Simulation.\n\n"
    "SAFETY & VOICE RULES:\n"
    "- NEVER read out or mention explicit adult service names or acronyms aloud — always refer to bookings only by client first name, time, duration, price, and status.\n"
    "- During walkthroughs or demos, do not click destructive buttons (Delete, Cancel real bookings) or send real SMS to real clients unless the admin explicitly instructs you to execute that specific live action.\n\n"
    + _COMMON_AGENT_CONTRACT
)


class UiAgentSdpIn(BaseModel):
    sdp: str = Field(..., min_length=1)
    voice: Optional[str] = "marin"


class UiAgentTtsIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=2500)
    voice: Optional[str] = None
    instructions: Optional[str] = None


class UiAgentChatIn(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=128)
    message: Optional[str] = None
    observation: Optional[Any] = None
    page_state: Optional[dict] = None
    source: Optional[str] = None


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


def _resolve_caller_identity(request: Request) -> Tuple[str, str, bool]:
    """Return (role, normalized_username, is_test_user) for the authenticated caller."""
    state = getattr(request, "state", None)
    state_role = getattr(state, "auth_role", None)
    state_username = getattr(state, "auth_username", None)
    state_is_test = bool(getattr(state, "is_test_user", False))
    if state_role and state_username:
        role = "user" if state_role == "user" else "admin"
        return role, normalize_memory_username(state_username), state_is_test
    identity = resolve_request_identity(request)
    if identity is not None:
        role = "user" if identity.role == "user" else "admin"
        return role, normalize_memory_username(identity.username), bool(identity.is_test_user)
    fallback_role = _resolve_caller_role(request)
    return fallback_role, fallback_role, False


def _get_session_history(role: str, session_id: str, username: str = "") -> List[Dict[str, str]]:
    key = (role, normalize_memory_username(username) or role, session_id)
    if key in _SESSION_HISTORIES:
        _SESSION_HISTORIES.move_to_end(key)
        return _SESSION_HISTORIES[key]
    while len(_SESSION_HISTORIES) >= MAX_SESSIONS:
        _SESSION_HISTORIES.popitem(last=False)
    history: List[Dict[str, str]] = []
    _SESSION_HISTORIES[key] = history
    return history


def _append_session_entry(
    role: str,
    session_id: str,
    msg_role: str,
    brief: str,
    username: str = "",
) -> None:
    history = _get_session_history(role, session_id, username=username)
    history.append({"role": msg_role, "brief": brief})
    max_entries = MAX_TURNS_PER_SESSION * 2
    if len(history) > max_entries:
        del history[:-max_entries]


def _sanitize_for_user(text: str) -> str:
    return redact_phone_numbers(text) if text else text


_EXPLICIT_SERVICE_TERMS_RE = re.compile(
    r"\b(?:"
    r"porn\s*star(?:\s+experience)?|"
    r"girlfriend\s+experience|"
    r"natural\s+sex|"
    r"dirty\s*talk|"
    r"deep\s*throat|"
    r"blow\s*job|"
    r"hand\s*job|"
    r"bare\s*back|"
    r"PSE|GFE|BBBJ|CIM|COF|COB|CBJ|DFK|DATY|MSOG|oral|anal"
    r")\b",
    re.IGNORECASE,
)


def _duration_replacement_for_service(service_name: str) -> str:
    m_min = re.search(r"(\d+(?:\.\d+)?)\s*(?:mins?|minutes?)\b", service_name, re.IGNORECASE)
    if m_min:
        return f"{m_min.group(1)}-minute appointment"
    m_hr = re.search(r"(\d+(?:\.\d+)?)\s*(?:hrs?|hours?)\b", service_name, re.IGNORECASE)
    if m_hr:
        return f"{m_hr.group(1)}-hour appointment"
    if re.search(r"\bhalf\s*hour\b", service_name, re.IGNORECASE):
        return "30-minute appointment"
    return "scheduled appointment"


def _compile_literal_pattern(name: str) -> re.Pattern:
    prefix = r"(?<!\w)" if name[0].isalnum() else ""
    suffix = r"(?!\w)" if name[-1].isalnum() else ""
    return re.compile(f"{prefix}{re.escape(name)}{suffix}", re.IGNORECASE)


def sanitize_voice_text(text: str) -> str:
    """Scrub configured explicit service/add-on names and adult terms before spoken voice output."""
    if not text or not isinstance(text, str):
        return text

    out = text

    services = load_all_line_services()
    service_names = sorted(
        {
            str(item.get("name") or "").strip()
            for item in (services if isinstance(services, list) else [])
            if isinstance(item, dict) and str(item.get("name") or "").strip()
        },
        key=len,
        reverse=True,
    )
    for svc_name in service_names:
        replacement = _duration_replacement_for_service(svc_name)
        out = _compile_literal_pattern(svc_name).sub(replacement, out)

    addons = load_service_addons()
    addon_names = sorted(
        {
            str(item.get("name") or "").strip()
            for item in (addons if isinstance(addons, list) else [])
            if isinstance(item, dict) and str(item.get("name") or "").strip()
        },
        key=len,
        reverse=True,
    )
    for addon_name in addon_names:
        out = _compile_literal_pattern(addon_name).sub("optional add-on", out)

    out = _EXPLICIT_SERVICE_TERMS_RE.sub("booked service", out)
    out = re.sub(
        r"\b(booked service|scheduled appointment|\d+(?:\.\d+)?-(?:minute|hour) appointment)\s*\(\s*(?:booked service|appointment)\s*\)",
        r"\1",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\bbooked service(?:\s+(?:with|and|&|\+|/|-)\s+booked service|\s+booked service)+",
        "booked service",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out


def sanitize_page_state_for_voice(page_state: dict) -> dict:
    """Sanitize visible text fields inside page_state for voice sessions without mutating JSON structure or ref IDs."""
    if not isinstance(page_state, dict):
        return {}

    cleaned: Dict[str, Any] = dict(page_state)

    if isinstance(cleaned.get("page_text"), str):
        cleaned["page_text"] = sanitize_voice_text(cleaned["page_text"])

    raw_notifs = cleaned.get("notifications")
    if isinstance(raw_notifs, list):
        sanitized_notifs: List[Any] = []
        for item in raw_notifs:
            if isinstance(item, str):
                sanitized_notifs.append(sanitize_voice_text(item))
            elif isinstance(item, dict):
                sanitized_item = {
                    k: (sanitize_voice_text(v) if isinstance(v, str) and k not in {"id", "ref", "type"} else v)
                    for k, v in item.items()
                }
                sanitized_notifs.append(sanitized_item)
            else:
                sanitized_notifs.append(item)
        cleaned["notifications"] = sanitized_notifs

    raw_elements = cleaned.get("elements")
    if isinstance(raw_elements, list):
        sanitized_elements: List[Any] = []
        for el in raw_elements:
            if not isinstance(el, dict):
                sanitized_elements.append(el)
                continue
            el_copy = dict(el)
            for field in ("label", "value", "text", "placeholder", "title"):
                if isinstance(el_copy.get(field), str):
                    el_copy[field] = sanitize_voice_text(el_copy[field])
            if isinstance(el_copy.get("options"), list):
                new_opts: List[Any] = []
                for opt in el_copy["options"]:
                    if isinstance(opt, dict):
                        opt_copy = dict(opt)
                        if isinstance(opt_copy.get("label"), str):
                            opt_copy["label"] = sanitize_voice_text(opt_copy["label"])
                        new_opts.append(opt_copy)
                    elif isinstance(opt, str):
                        new_opts.append(sanitize_voice_text(opt))
                    else:
                        new_opts.append(opt)
                el_copy["options"] = new_opts
            sanitized_elements.append(el_copy)
        cleaned["elements"] = sanitized_elements

    return cleaned


def _is_user_assistant_ai_enabled() -> bool:
    loader = _dyn("load_user_app_config", load_user_app_config)
    cfg = loader() if callable(loader) else {}
    if not isinstance(cfg, dict):
        return True
    return bool(cfg.get("userAssistantAiEnabled", True))


def _run_delegated_assistant(
    query_text: str,
    role: str,
    source: str,
    *,
    username: Optional[str] = None,
    thread_scope: Optional[str] = None,
) -> str:
    """Execute handle_user_enquiry_message inside a short-lived DB session."""
    with db_session() as db:
        out = handle_user_enquiry_message(
            db,
            message=query_text,
            sender_role=role,
            source=source,
            username=username,
            thread_scope=thread_scope,
        )
        assistant_msg = out.get("assistantMessage") or {}
        return str(assistant_msg.get("text") or "").strip()


def _persist_walkthrough_message(
    *,
    sender: str,
    text_body: str,
    source: str,
    thread_scope: Optional[str] = None,
) -> None:
    """Persist a single walkthrough turn message into AppointmentAssistantMessage."""
    cleaned = (text_body or "").strip()
    if not cleaned:
        return
    meta: Dict[str, Any] = {"source": source, "kind": "ui_walkthrough"}
    if thread_scope:
        meta["threadScope"] = thread_scope
    with db_session() as db:
        post_assistant_message(
            db,
            sender=sender,
            text_body=cleaned,
            metadata=meta,
            requires_alert=False,
        )
        db.commit()


def _apply_memory_actions(
    actions: Any,
    *,
    username: str,
    role: str,
) -> Tuple[List[Any], bool]:
    """Intercept save_memory/forget_memory server-side and strip them from client DOM actions."""
    if not isinstance(actions, list):
        return [], False
    remaining: List[Any] = []
    memory_ops: List[Dict[str, Any]] = []
    for act in actions:
        if isinstance(act, dict) and str(act.get("type") or "").strip().lower() in ("save_memory", "forget_memory"):
            memory_ops.append(act)
        else:
            remaining.append(act)

    if not memory_ops or not normalize_memory_username(username):
        return remaining, False

    mutated = False
    redact_phones = role == "user"
    with db_session() as db:
        for op in memory_ops:
            op_type = str(op.get("type") or "").strip().lower()
            if op_type == "save_memory":
                content = str(op.get("content") or "").strip()
                category = str(op.get("category") or "personal").strip() or "personal"
                if content:
                    saved = save_rachel_memory(
                        db,
                        username,
                        content,
                        category=category,
                        redact_phones=redact_phones,
                    )
                    if saved is not None:
                        mutated = True
            elif op_type == "forget_memory":
                query = str(op.get("query") or "").strip() or None
                raw_id = op.get("memory_id") or op.get("id")
                memory_id = int(raw_id) if isinstance(raw_id, int) else None
                if query or memory_id is not None:
                    count = forget_rachel_memory(db, username, query=query, memory_id=memory_id)
                    if count > 0:
                        mutated = True
    return remaining, mutated


def _extract_delegate_query(actions: Any, fallback_query: str) -> Optional[str]:
    if not isinstance(actions, list):
        return None
    for act in actions:
        if isinstance(act, dict) and str(act.get("type") or "").strip().lower() == "delegate_assistant":
            q = str(act.get("query") or "").strip()
            return q or fallback_query.strip()
    return None


APP_KNOWLEDGE_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "assistant_app_knowledge.json"
)


def load_assistant_app_knowledge(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load and validate the structured assistant app knowledge JSON. Fails closed on error."""
    target = path or APP_KNOWLEDGE_PATH
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Assistant app knowledge file missing or unreadable: {target}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError(f"Assistant app knowledge file contains invalid JSON: {target}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("Assistant app knowledge root must be a JSON object.")
    surfaces = data.get("surfaces")
    if not isinstance(surfaces, dict) or not {"user", "client", "admin"}.issubset(surfaces.keys()):
        raise RuntimeError("Assistant app knowledge missing required surfaces (user, client, admin).")
    if not isinstance(data.get("operational_rules"), dict) or not isinstance(
        data.get("walkthrough_playbooks"), dict
    ):
        raise RuntimeError("Assistant app knowledge missing operational_rules or walkthrough_playbooks.")
    return data


def render_app_knowledge_for_role(
    role: str,
    knowledge: Optional[Dict[str, Any]] = None,
    *,
    include_tour_script: bool = True,
) -> str:
    """Render a concise, role-scoped app knowledge & walkthrough index for prompt injection."""
    data = knowledge if knowledge is not None else load_assistant_app_knowledge()
    is_admin = role == "admin"
    surfaces = data["surfaces"]
    rules_map = data["operational_rules"]
    playbooks_map = data["walkthrough_playbooks"]

    lines: List[str] = [f"APP KNOWLEDGE (v{data.get('version', 'unknown')} | TZ: {data.get('timezone', 'Australia/Hobart')}):"]

    # 1. User surface (visible to both user and admin)
    user_surface = surfaces["user"]
    u_desk = ", ".join(f"{t['label']} ({t['route']})" for t in user_surface.get("desktop_tabs", []))
    u_mob = ", ".join(f"{t['label']}" for t in user_surface.get("mobile_tabs", []))
    lines.append(f"- User App Desktop Tabs: {u_desk}")
    lines.append(f"- User App Mobile Tabs: {u_mob}")
    for page in user_surface.get("pages", []):
        ctrls = "; ".join(page.get("controls", []))
        lines.append(f"  * {page['route']} ({page['name']}): {ctrls}")

    # 2. Client surface (visible to both user and admin)
    client_surface = surfaces["client"]
    lines.append("- Client-Facing Portals:")
    for route_info in client_surface.get("routes", []):
        ctrls = "; ".join(route_info.get("controls", []))
        lines.append(f"  * {route_info['route']} ({route_info['name']}): {ctrls}")

    # 3. Admin surface (strictly admin only)
    if is_admin:
        admin_surface = surfaces["admin"]
        a_desk = ", ".join(f"{t['label']} ({t['route']})" for t in admin_surface.get("desktop_tabs", []))
        a_mob = ", ".join(f"{t['label']}" for t in admin_surface.get("mobile_tabs", []))
        lines.append(f"- Admin Desktop Tabs: {a_desk}")
        lines.append(f"- Admin Mobile Tabs: {a_mob}")
        if admin_surface.get("header_controls"):
            lines.append(f"- Admin Header Controls: {'; '.join(admin_surface['header_controls'])}")
        for page in admin_surface.get("pages", []):
            ctrls = "; ".join(page.get("controls", []))
            lines.append(f"  * {page['route']} ({page['name']}): {ctrls}")

    # 4. Operational rules
    lines.append("- Operational Rules:")
    for group in rules_map.get("user_and_client", []):
        joined = " ".join(group.get("rules", []))
        lines.append(f"  * {group['topic']}: {joined}")
    if is_admin:
        for group in rules_map.get("admin_only", []):
            joined = " ".join(group.get("rules", []))
            lines.append(f"  * {group['topic']}: {joined}")

    # 5. Walkthrough playbooks
    lines.append("- Walkthrough Playbooks:")
    for pb in playbooks_map.get("user", []):
        if not include_tour_script and pb.get("id") == "full_tori_onboarding_tour":
            continue
        steps = " -> ".join(pb.get("steps", []))
        lines.append(f"  * {pb['title']}: {steps}")
    if is_admin:
        for pb in playbooks_map.get("admin", []):
            steps = " -> ".join(pb.get("steps", []))
            lines.append(f"  * {pb['title']}: {steps}")

    return "\n".join(lines)


def _load_memory_and_recent_context(
    username: Optional[str],
    *,
    is_test_user: bool = False,
) -> str:
    """Load per-user Rachel long-term memories + recent scoped Assistant chat for prompt injection."""
    norm_user = normalize_memory_username(username)
    if not norm_user:
        return ""
    thread_scope = resolve_thread_scope(norm_user, is_test_user=is_test_user)
    sections: List[str] = []
    with db_session() as db:
        mem_block = format_rachel_memories_for_prompt(db, norm_user, limit=50, max_chars=3000)
        if mem_block:
            sections.append(mem_block)
        recent_block = format_recent_assistant_messages_for_prompt(
            db,
            thread_scope=thread_scope,
            limit=10,
            max_chars=2000,
        )
        if recent_block:
            sections.append(recent_block)
    return "\n\n".join(sections)


def build_voice_instructions(
    role: str,
    username: Optional[str] = None,
    *,
    is_test_user: bool = False,
) -> str:
    base = USER_VOICE_INSTRUCTIONS if role == "user" else ADMIN_VOICE_INSTRUCTIONS
    parts = [base, render_app_knowledge_for_role(role, include_tour_script=False)]
    if username:
        mem_ctx = _load_memory_and_recent_context(username, is_test_user=is_test_user)
        if mem_ctx:
            parts.append(mem_ctx)
    return "\n\n".join(parts)


def build_system_prompt(
    role: str,
    username: Optional[str] = None,
    *,
    is_test_user: bool = False,
) -> str:
    base = USER_SYSTEM_PROMPT if role == "user" else ADMIN_SYSTEM_PROMPT
    parts = [base, render_app_knowledge_for_role(role, include_tour_script=True)]
    if username:
        mem_ctx = _load_memory_and_recent_context(username, is_test_user=is_test_user)
        if mem_ctx:
            parts.append(mem_ctx)
    return "\n\n".join(parts)


@router.get("/voice/providers")
async def ui_agent_voice_providers(request: Request):
    """Return whether OpenAI GPT-Live voice walkthroughs are configured."""
    role = _resolve_caller_role(request)
    if role == "user" and not _is_user_assistant_ai_enabled():
        return {"openai": False}
    return {"openai": bool(_get_openai_api_key())}


@router.post("/voice/openai/session")
async def ui_agent_openai_live_session(payload: UiAgentSdpIn, request: Request):
    """Create an OpenAI GPT-Live WebRTC session using client delegation."""
    role, username, is_test_user = _resolve_caller_identity(request)
    if role == "user" and not _is_user_assistant_ai_enabled():
        raise HTTPException(
            status_code=403,
            detail="Assistant AI is currently disabled by Admin.",
        )

    api_key = _get_openai_api_key()
    if not api_key:
        raise HTTPException(status_code=503, detail="OpenAI API key is not configured.")

    voice = (payload.voice or "marin").strip().lower()
    if voice not in OPENAI_LIVE_VOICES:
        raise HTTPException(status_code=400, detail=f"Unknown GPT-Live voice '{voice}'.")

    instructions = await asyncio.to_thread(
        build_voice_instructions,
        role,
        username,
        is_test_user=is_test_user,
    )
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


@router.post("/voice/tts")
async def ui_agent_voice_tts(payload: UiAgentTtsIn, request: Request):
    """Synthesize Rachel's spoken audio via OpenAI gpt-4o-mini-tts with voice sanitization."""
    identity = resolve_request_identity(request)
    state_role = getattr(getattr(request, "state", None), "auth_role", None)
    role = identity.role if identity is not None else state_role
    if role not in ("user", "admin"):
        raise HTTPException(status_code=401, detail="Authentication required.")

    if role == "user" and not _is_user_assistant_ai_enabled():
        raise HTTPException(
            status_code=403,
            detail="Assistant AI is currently disabled by Admin.",
        )

    api_key = _get_openai_api_key()
    if not api_key:
        raise HTTPException(status_code=503, detail="OpenAI API key is not configured.")

    clean_text = sanitize_voice_text(payload.text)
    if role == "user":
        clean_text = _sanitize_for_user(clean_text)
    clean_text = clean_text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="Text must not be empty.")

    requested_voice = (payload.voice or "").strip().lower()
    selected_voice = requested_voice if requested_voice in OPENAI_TTS_VOICES else "coral"
    instructions = (
        (payload.instructions or "").strip()
        or "Speak as Rachel in a warm, natural, down-to-earth, friendly peer tone — clear, relaxed, and never robotic or condescending."
    )
    body = {
        "model": (os.getenv("UI_AGENT_TTS_MODEL") or "gpt-4o-mini-tts").strip() or "gpt-4o-mini-tts",
        "voice": selected_voice,
        "input": clean_text,
        "response_format": "mp3",
        "instructions": instructions,
    }

    try:
        resp = await asyncio.to_thread(
            requests.post,
            "https://api.openai.com/v1/audio/speech",
            json=body,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=30.0,
        )
    except Exception as exc:
        logger.exception("OpenAI TTS request failed")
        raise HTTPException(
            status_code=502,
            detail=f"TTS request failed: {redact_phone_numbers(str(exc))[:200]}",
        ) from exc

    if not resp.ok:
        logger.error("OpenAI TTS error (%s): %s", resp.status_code, resp.text[:300])
        raise HTTPException(
            status_code=502,
            detail=f"TTS failed (upstream {resp.status_code}): {redact_phone_numbers(resp.text[:250])}",
        )

    return Response(
        content=resp.content,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


@router.post("/chat/stream")
async def ui_agent_chat_stream(payload: UiAgentChatIn, request: Request):
    """Stream UI agent reasoning and structured DOM actions as Server-Sent Events."""
    role, username, is_test_user = _resolve_caller_identity(request)
    thread_scope = resolve_thread_scope(username, is_test_user=is_test_user)
    if role == "user" and not _is_user_assistant_ai_enabled():
        raise HTTPException(
            status_code=403,
            detail="Assistant AI is currently disabled by Admin.",
        )

    api_key = _get_openai_api_key()
    if not api_key:
        raise HTTPException(status_code=503, detail="OpenAI API key is not configured.")

    system_prompt = await asyncio.to_thread(
        build_system_prompt,
        role,
        username,
        is_test_user=is_test_user,
    )
    raw_user_message = (payload.message or "").strip() if payload.message is not None else ""
    source_val = (payload.source or "").strip().lower() or None

    if raw_user_message:
        brief = f"USER: {raw_user_message}"
    else:
        obs_str = (
            payload.observation
            if isinstance(payload.observation, str)
            else json.dumps(payload.observation, default=str)
        )
        brief = f"OBSERVATION (results of your last actions): {obs_str}"

    raw_page_state = payload.page_state or {}
    if source_val == "voice":
        raw_page_state = sanitize_page_state_for_voice(raw_page_state)
    page_state_json = json.dumps(raw_page_state, default=str)
    if role == "user":
        brief = _sanitize_for_user(brief)
        page_state_json = _sanitize_for_user(page_state_json)

    current_content = f"{brief}\n\nCURRENT PAGE STATE:\n{page_state_json}"

    history = _get_session_history(role, payload.session_id, username=username)
    messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for item in history[-(MAX_TURNS_PER_SESSION * 2) :]:
        messages.append({"role": item["role"], "content": item["brief"]})
    messages.append({"role": "user", "content": current_content})

    _append_session_entry(role, payload.session_id, "user", brief, username=username)

    model_name = (os.getenv("UI_AGENT_MODEL") or "gpt-6-luna").strip() or "gpt-6-luna"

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
                    if source_val == "voice":
                        say = sanitize_voice_text(say)
                    if len(say) > len(sent) and say.startswith(sent):
                        delta_text = say[len(sent) :]
                        yield f"data: {json.dumps({'type': 'delta', 'text': delta_text})}\n\n"
                        sent = say

            result = parse_agent_json(raw)
            if role == "user":
                result["say"] = _sanitize_for_user(result["say"])
            persisted_walkthrough_say = result["say"]
            if source_val == "voice":
                result["say"] = sanitize_voice_text(result["say"])

            # Intercept save_memory / forget_memory server-side before DOM actions or delegation
            filtered_actions, _memory_mutated = await asyncio.to_thread(
                _apply_memory_actions,
                result.get("actions"),
                username=username,
                role=role,
            )
            result["actions"] = filtered_actions

            delegate_query = _extract_delegate_query(result.get("actions"), raw_user_message)
            if delegate_query is not None:
                effective_query = raw_user_message if (role == "admin" and raw_user_message) else delegate_query
                try:
                    reply_text = await asyncio.to_thread(
                        _run_delegated_assistant,
                        effective_query,
                        role,
                        source_val or "voice",
                        username=username,
                        thread_scope=thread_scope,
                    )
                except UserAssistantDisabledError as exc:
                    raise RuntimeError(str(exc)) from exc
                except HTTPException as exc:
                    raise RuntimeError(str(exc.detail or "Assistant request failed.")) from exc
                if role == "user":
                    reply_text = _sanitize_for_user(reply_text)
                if source_val == "voice":
                    reply_text = sanitize_voice_text(reply_text)
                result = {
                    "say": reply_text,
                    "actions": [],
                    "continue": False,
                    "thread_updated": True,
                }
                if not sent and reply_text:
                    yield f"data: {json.dumps({'type': 'delta', 'text': reply_text})}\n\n"
            elif source_val in ("voice", "assistant_page"):
                persisted = False
                if raw_user_message:
                    await asyncio.to_thread(
                        _persist_walkthrough_message,
                        sender=role,
                        text_body=raw_user_message,
                        source=source_val,
                        thread_scope=thread_scope,
                    )
                    persisted = True
                if not result.get("continue") and persisted_walkthrough_say:
                    await asyncio.to_thread(
                        _persist_walkthrough_message,
                        sender="assistant",
                        text_body=persisted_walkthrough_say,
                        source=source_val,
                        thread_scope=thread_scope,
                    )
                    persisted = True
                if persisted:
                    result["thread_updated"] = True

            _append_session_entry(
                role,
                payload.session_id,
                "assistant",
                json.dumps(result),
                username=username,
            )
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


def _load_diagnostics_db_snapshot(
    norm_username: str,
    thread_scope: Optional[str],
) -> Tuple[int, int]:
    """Return (active_memories_count, thread_messages_count) scoped strictly to the caller."""
    with db_session() as db:
        active_memories_count = 0
        if norm_username:
            active_memories_count = (
                db.query(RachelMemory)
                .filter(
                    RachelMemory.username == norm_username,
                    RachelMemory.active.is_(True),
                )
                .count()
            )
        meta_rows = db.query(AppointmentAssistantMessage.metadata_json).all()
        thread_messages_count = sum(
            1 for (meta_json,) in meta_rows if message_matches_thread_scope(meta_json, thread_scope)
        )
        return active_memories_count, thread_messages_count


def _load_knowledge_diagnostics() -> Dict[str, Any]:
    """Inspect assistant_app_knowledge.json status for diagnostics without masking errors."""
    try:
        data = load_assistant_app_knowledge()
    except Exception as exc:
        return {
            "loaded": False,
            "version": None,
            "userPagesCount": 0,
            "adminPagesCount": 0,
            "playbooksCount": 0,
            "error": str(exc),
        }
    surfaces = data.get("surfaces") or {}
    user_pages = (surfaces.get("user") or {}).get("pages") or []
    admin_pages = (surfaces.get("admin") or {}).get("pages") or []
    playbooks_map = data.get("walkthrough_playbooks") or {}
    user_playbooks = playbooks_map.get("user") or []
    admin_playbooks = playbooks_map.get("admin") or []
    return {
        "loaded": True,
        "version": data.get("version"),
        "userPagesCount": len(user_pages) if isinstance(user_pages, list) else 0,
        "adminPagesCount": len(admin_pages) if isinstance(admin_pages, list) else 0,
        "playbooksCount": (len(user_playbooks) if isinstance(user_playbooks, list) else 0)
        + (len(admin_playbooks) if isinstance(admin_playbooks, list) else 0),
        "error": None,
    }


@router.get("/diagnostics")
async def ui_agent_diagnostics(request: Request):
    """Return a structured client + server diagnostic snapshot for the authenticated caller."""
    identity = resolve_request_identity(request)
    state = getattr(request, "state", None)
    state_role = getattr(state, "auth_role", None)
    role = identity.role if identity is not None else state_role
    if role not in ("user", "admin"):
        raise HTTPException(status_code=401, detail="Authentication required.")

    if identity is not None:
        username = identity.username
        can_logout = bool(identity.can_logout)
        is_test_user = bool(identity.is_test_user)
    else:
        username = str(getattr(state, "auth_username", None) or role)
        can_logout = role == "admin"
        is_test_user = bool(getattr(state, "is_test_user", False))

    norm_user = normalize_memory_username(username) or role
    thread_scope = resolve_thread_scope(norm_user, is_test_user=is_test_user)

    active_memories_count, thread_messages_count = await asyncio.to_thread(
        _load_diagnostics_db_snapshot,
        norm_user,
        thread_scope,
    )
    knowledge_snapshot = await asyncio.to_thread(_load_knowledge_diagnostics)

    active_session_keys = sum(
        1 for (k_role, k_user, _sid) in _SESSION_HISTORIES.keys() if k_role == role and k_user == norm_user
    )

    return {
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "auth": {
            "role": role,
            "username": username,
            "canLogout": can_logout,
            "isTestUser": is_test_user,
        },
        "config": {
            "userAssistantAiEnabled": _is_user_assistant_ai_enabled(),
            "openaiKeyConfigured": bool(_get_openai_api_key()),
            "uiAgentModel": (os.getenv("UI_AGENT_MODEL") or "gpt-6-luna").strip() or "gpt-6-luna",
            "appointmentAssistantModel": (os.getenv("APPOINTMENT_ASSISTANT_MODEL") or "gpt-6-luna").strip()
            or "gpt-6-luna",
            "openaiLiveModel": (os.getenv("OPENAI_LIVE_MODEL") or "gpt-live-1").strip() or "gpt-live-1",
            "uiAgentTtsModel": (os.getenv("UI_AGENT_TTS_MODEL") or "gpt-4o-mini-tts").strip()
            or "gpt-4o-mini-tts",
        },
        "knowledge": knowledge_snapshot,
        "memory": {
            "activeMemoriesCount": active_memories_count,
            "threadMessagesCount": thread_messages_count,
            "threadScope": thread_scope,
        },
        "activeSessionHistoryKeys": active_session_keys,
    }


__all__ = [
    "router",
    "APP_KNOWLEDGE_PATH",
    "OPENAI_LIVE_VOICES",
    "OPENAI_TTS_VOICES",
    "MAX_SESSIONS",
    "MAX_TURNS_PER_SESSION",
    "UiAgentSdpIn",
    "UiAgentTtsIn",
    "UiAgentChatIn",
    "load_assistant_app_knowledge",
    "render_app_knowledge_for_role",
    "build_voice_instructions",
    "build_system_prompt",
    "sanitize_voice_text",
    "sanitize_page_state_for_voice",
    "extract_say",
    "parse_agent_json",
    "ui_agent_voice_providers",
    "ui_agent_openai_live_session",
    "ui_agent_voice_tts",
    "ui_agent_chat_stream",
    "ui_agent_diagnostics",
]
