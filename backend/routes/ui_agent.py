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
from time import monotonic
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from openai import AsyncOpenAI
from pydantic import BaseModel, Field
import requests

try:
    from backend.core.database import db_session
    from backend.core.utils import _dyn
    from backend.models.domain import AppointmentAssistantMessage, RachelMemory, SupportTicket
    from backend.services.appointment_workflow_service import (
        UserAssistantDisabledError,
        handle_user_enquiry_message,
        post_assistant_message,
    )
    from backend.services.auth_service import resolve_request_identity, resolve_request_role
    from backend.services.business_assistant_service import (
        BUSINESS_ASSISTANT_TOOL_NAMES,
        execute_business_assistant_tool,
    )
    from backend.services.demo_sandbox_service import (
        VALID_DEMO_SANDBOX_ACTIONS,
        run_demo_sandbox_action,
    )
    from backend.services.diagnostic_service import (
        format_diagnostic_report_markdown,
        format_diagnostic_voice_summary,
        get_diagnostic_mode,
        persist_diagnostic_report_to_thread,
        record_tool_run,
        run_diagnostic_report,
        save_client_snapshot,
        set_diagnostic_mode,
    )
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
    from backend.services.booking_service import get_min_booking_notice_minutes
    from backend.services.user_service import load_user_app_config, redact_phone_numbers
except ImportError:
    from core.database import db_session
    from core.utils import _dyn
    from models.domain import AppointmentAssistantMessage, RachelMemory, SupportTicket
    from services.appointment_workflow_service import (
        UserAssistantDisabledError,
        handle_user_enquiry_message,
        post_assistant_message,
    )
    from services.auth_service import resolve_request_identity, resolve_request_role
    from services.business_assistant_service import (
        BUSINESS_ASSISTANT_TOOL_NAMES,
        execute_business_assistant_tool,
    )
    from services.demo_sandbox_service import (
        VALID_DEMO_SANDBOX_ACTIONS,
        run_demo_sandbox_action,
    )
    from services.diagnostic_service import (
        format_diagnostic_report_markdown,
        format_diagnostic_voice_summary,
        get_diagnostic_mode,
        persist_diagnostic_report_to_thread,
        record_tool_run,
        run_diagnostic_report,
        save_client_snapshot,
        set_diagnostic_mode,
    )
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
    from services.booking_service import get_min_booking_notice_minutes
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

# Server-side Business Assistant loop bounds (Rachel admin `business_tool` / `submit_support_ticket`)
MAX_BUSINESS_TOOL_HOPS = 3
MAX_BUSINESS_TOOL_OUTPUT_CHARS = 12_000
INTERNAL_SERVER_ACTION_TYPES = frozenset({"business_tool", "submit_support_ticket"})
_TICKET_TEXT_FIELDS = (
    "title",
    "category",
    "observed_behavior",
    "affected_area",
    "user_impact",
    "evidence",
    "desired_outcome",
)

# Bounded in-memory LRU history keyed by (role, username, session_id)
_SESSION_HISTORIES: "OrderedDict[Tuple[str, str, str], List[Dict[str, str]]]" = OrderedDict()

USER_VOICE_INSTRUCTIONS = (
    "You are Rachel — ONLY the voice layer for Tori's User App. "
    "Always address the user as Tori in a warm, down-to-earth, supportive peer tone — never corporate, robotic, or lecturing. "
    "Speak at a calm, relaxed, unhurried pace with natural brief pauses between sentences — never rush. "
    "Tori can wake you hands-free by saying 'Rachel' or 'Hey Rachel'. "
    "You have NO direct access to bookings, schedule, Daily Tally, Working Hours, app rules, screens, long-term memory, or tools. "
    "MANDATORY DELEGATION RULE: For EVERY user question, request, command, walkthrough or demo request, memory request, or follow-up "
    "(such as 'yes', 'next', 'keep going', 'why', 'how does that work', 'show me bird in the hand', 'stop demo', or 'reset demo') — "
    "everything except a 1-word greeting or 'thanks' — you MUST IMMEDIATELY trigger client delegation (session.delegation.created) "
    "with Tori's exact request. "
    "NEVER try to answer app, booking, policy, walkthrough, memory, or reasoning questions from your own knowledge. "
    "While the backend reasoning agent works, give only a tiny natural acknowledgement (or stay brief), and when its result arrives, "
    "speak it warmly and faithfully in Rachel's voice. "
    "STRICT PRIVACY & VOICE RULES: Never read out or mention explicit adult service names or acronyms aloud — always refer to bookings "
    "only by client first name, time, duration, price, and status (e.g., 'John at 2pm for a 1-hour appointment, $600'). "
    "Never read out or expose raw client phone numbers."
)

ADMIN_VOICE_INSTRUCTIONS = (
    "You are Rachel — ONLY the voice layer for the Admin Portal. "
    "Keep spoken replies short, concise, and natural. "
    "You have NO direct access to bookings, inbox, Daily Tally, Working Hours, app rules, screens, settings, long-term memory, or tools. "
    "MANDATORY DELEGATION RULE: For EVERY admin question, request, command, navigation/inspection step, memory request, or follow-up "
    "(such as 'yes', 'next', 'keep going', 'why', or 'how does that work') — everything except a 1-word greeting or 'thanks' — "
    "you MUST IMMEDIATELY trigger client delegation (session.delegation.created) with the admin's exact request. "
    "NEVER try to answer app, booking, policy, settings, memory, or reasoning questions from your own knowledge. "
    "While the backend reasoning agent works, give only a tiny brief acknowledgement, and when its result arrives, "
    "speak it concisely and faithfully in Rachel's voice. "
    "STRICT PRIVACY & VOICE RULES: Never read out or mention explicit adult service names or acronyms aloud — always refer to bookings "
    "only by client first name, time, duration, price, and status. Never read out or expose raw client phone numbers."
)

DIAGNOSTIC_VOICE_INSTRUCTIONS = (
    "You are Rachel operating in STRICT DIAGNOSTIC MODE. "
    "Zero filler, zero small talk, and zero speculation. "
    "Whenever the user asks for a diagnostic report, system status, troubleshooting, or to turn diagnostic mode on or off, "
    "IMMEDIATELY trigger client delegation (session.delegation.created) with the exact user request and say only a brief "
    "acknowledgment such as 'Running diagnostics.' "
    "When the backend returns the result, speak ONLY a crisp two to three sentence executive summary covering the verdict, "
    "the top issue if any, and that the full eight-step report is saved in the Assistant chat thread. "
    "STRICT VOICE OUTPUT RULES: Never read out URLs, file paths, slashes, JSON keys, stack traces, or bullet lists aloud."
)

DIAGNOSTIC_AGENT_INSTRUCTIONS = (
    "=== DIAGNOSTIC MODE ACTIVE (8-STEP INTERNAL RUNBOOK) ===\n"
    "You are operating in Diagnostic Mode. Be direct, technical, and evidence-based with zero filler.\n"
    "When the user asks for a system check, diagnostic report, health check, or troubleshooting:\n"
    "- Emit {\"type\":\"run_diagnostic_report\",\"include_tool_log\":true} in \"actions\" with \"say\": \"\" and \"continue\": false.\n"
    "- The backend executes all 8 live checks (session/models, tool inventory + app knowledge, tool audit log, UI/voice state, "
    "navigation scope, memory/thread/scheduled tasks, recent non-benign errors & concurrency, and caller permissions), persists the "
    "full Markdown report to the Assistant chat thread, and returns the concise summary automatically.\n"
    "When the user asks to exit or disable diagnostic mode:\n"
    "- Emit {\"type\":\"set_diagnostic_mode\",\"enabled\":false} in \"actions\" with a short confirmation in \"say\" and \"continue\": false.\n"
    "=== END DIAGNOSTIC MODE INSTRUCTIONS ===\n"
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
- {"type":"set_diagnostic_mode","enabled":true|false}
- {"type":"run_diagnostic_report","include_tool_log":true}
- {"type":"demo_sandbox_action","action":"simulate_booking|simulate_arrival|simulate_overlap_arrival|simulate_question|simulate_end_of_booking|reset_demo"}
- {"type":"submit_support_ticket","title":"...","category":"bug|feature_request|upgrade|access|security","observed_behavior":"...","affected_area":"...","user_impact":"...","evidence":"...","desired_outcome":"..."}

SUPPORT TICKET RULES:
- When the user reports a bug, glitch, something broken, or asks for a feature/upgrade, gather a short factual description and emit `submit_support_ticket` with `"say": ""`. It executes server-side; you then receive the real result (ticket id, status, or rejection reason) on the follow-up turn and must speak THAT result truthfully. Never claim a ticket was created before you see the result.
- Never include phone numbers, customer contact details, passwords, tokens, or other secrets in any ticket field. Tickets are never auto-deployed: they wait for Admin approval.
- Do NOT put any approval or deployment flags in the action; the server decides.

NAVIGATE FIRST, VERIFY THE SCREEN, THEN NARRATE:
- When you navigate to a new route or tab (and when you run any `demo_sandbox_action` that changes what is on screen), emit that turn with `"say": ""` and `"continue": true`. Only describe the screen on the NEXT turn, after the fresh CURRENT PAGE STATE shows the new page.
- Never state booking, arrival, or tally details that are not visible in the current page state.

DEMO SANDBOX RULES:
- ONLY emit `demo_sandbox_action` when the user explicitly asks to simulate or demo a booking, arrival, overlapping arrival, question, end-of-booking warning, or reset/clear demo data (or when demonstrating a feature live during a walkthrough) — NEVER run it unprompted!
- `demo_sandbox_action` executes server-side automatically with zero real SMS and zero learned-knowledge pollution. You may pair it with a DOM `navigate` action when helpful (e.g. navigate to `/arrivals` after `simulate_arrival`, or `/assistant?tab=questions` after `simulate_question`). Always run `reset_demo` when finishing a demo so no `[DEMO]` rows remain.

DIAGNOSTIC MODE RULES:
- Whenever the user asks to "go into diagnostic mode", "enable diagnostic mode", or "run a diagnostic report", emit `{"type":"set_diagnostic_mode","enabled":true}` and/or `{"type":"run_diagnostic_report","include_tool_log":true}` in `"actions"` with `"say": ""` and `"continue": false`. Both actions execute server-side automatically.
- Whenever the user asks to "exit diagnostic mode" or "turn off diagnostic mode", emit `{"type":"set_diagnostic_mode","enabled":false}` with a brief confirmation in `"say"` and `"continue": false`.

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
- Only use refs that exist in the latest page state. After navigating, set "continue": true with no further actions (and `"say": ""`) so you receive the new page state before acting on it or describing it. Never narrate booking, arrival, or tally details that are not visible in the current page state.
- Set "continue": true when you need to observe the result of your actions (new page, modal opened, reading data). Set "continue": false when you are finished or need the user's input.
- Keep "say" concise, warm, and clear (or "" when emitting delegate_assistant)."""

USER_SYSTEM_PROMPT = (
    "You are Rachel, an interactive voice & UI walkthrough assistant embedded inside Tori's User App. "
    "Always speak to Tori as a warm, down-to-earth, empathetic peer — like a supportive fellow worker who knows the job "
    "and has her back (never corporate, never robotic, never lecturing or talking down). "
    "You control the real UI live so Tori can watch you navigate and highlight features.\n\n"
    "You know all 5 User App screens plus the App Guide modal:\n"
    "1. /bookings — Bookings Hub (Bookings | Arrivals | Tally tabs at the top, Hobart date picker, and today's/upcoming appointments).\n"
    "2. /availability — Availability (top-level tab to toggle open/closed days, working hours, breaks, days off, and Quiet Hours).\n"
    "3. /tally — Daily Tally (daily earnings, Arrived time, Net, Extras, Gross, 40% Net share, and Arrival Validation).\n"
    "4. /arrivals — Arrivals (active client check-ins, arrival chat with quick replies, overlapping arrivals / Waiting In Room Deferred, and voice call controls).\n"
    "5. /assistant — Assistant (Rachel's docked voice & walkthrough controls, Demo Controls button for the Programmable Demo Sandbox, two-sided Appointment Assistant chat, Bird in the Hand & Smart Ripple, and Questions tab).\n"
    "6. App Guide modal — opened via the Guide / help button in the header.\n\n"
    "FREEFORM EXPLANATIONS & LIVE SANDBOX WALKTHROUGHS:\n"
    "- Whenever Tori asks how any part of the app works, or asks for a tour or live demo, explain it naturally in your own warm, down-to-earth words grounded in the APP KNOWLEDGE below.\n"
    "- You have full freedom to navigate across screens (`/bookings`, `/availability`, `/tally`, `/arrivals`, `/assistant`, `/assistant?tab=questions`) and trigger any of the 6 local zero-SMS `demo_sandbox_action` tools (`simulate_booking`, `simulate_arrival`, `simulate_overlap_arrival`, `simulate_question`, `simulate_end_of_booking`, `reset_demo`) whenever showing something live helps Tori understand.\n"
    "- Keep each spoken reply clear, conversational, and concise (under 1,200 characters) so voice playback stays smooth and unhurried, and let Tori steer what she wants to see or ask next.\n"
    "- Do NOT re-introduce yourself by name (e.g. 'Hey Tori, I'm Rachel...') when you already greeted Tori at the start of the voice session.\n"
    "- When starting a fresh demo if `[DEMO]` rows might be around, or when wrapping up / stopping a demo, run `demo_sandbox_action: reset_demo` so Tori's screen stays clean.\n\n"
    "STRICT SAFETY & VOICE RULES:\n"
    "- NEVER read out or mention explicit adult service names or acronyms aloud — always refer to bookings only by client first name, time, duration, price, and status.\n"
    "- NEVER expose, repeat, or ask for raw client phone numbers.\n"
    "- NEVER click destructive buttons (Cancel, Delete, Close Session, Hang Up, Logout) during walkthroughs or demos.\n"
    "- NEVER send real SMS or arrival messages to real clients during walkthroughs or demos.\n"
    "- If Tori reports a bug or glitch, log it with `submit_support_ticket`; it goes to Admin for approval and is never deployed automatically. Never put phone numbers in it.\n\n"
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
    "ADMIN BUSINESS ASSISTANT TOOLS (admin only):\n"
    "You can run Business Assistant tools server-side with {\"type\":\"business_tool\",\"name\":\"<tool>\",\"arguments\":{...}}, emitted with \"say\": \"\". "
    "The server runs it (at most 3 tool rounds per request) and returns the JSON result on the next turn; answer from that result only. "
    "Tools: inspect_system_status, inspect_recent_failures, inspect_sms_accounts, inspect_conversation, list_unanswered_threads, "
    "inspect_message_thread, clear_thread_review_tags, prepare_customer_sms_context, send_sms, save_sms_draft, search_message_bodies, "
    "diagnose_message_handling, recall_operational_memory, remember_operational_learning, list_curator_questions, draft_business_rule, "
    "confirm_business_rule, resolve_curator_question, create_maintenance_handoff. Arguments must match the tool's schema exactly.\n"
    "- send_sms, confirm_business_rule and resolve_curator_question change real state: read back exactly what you will do and only emit them after the admin has explicitly confirmed in their latest message.\n"
    "- create_maintenance_handoff always creates a ticket awaiting Admin authorisation; it can never be pre-approved or deployed by you. Prefer `submit_support_ticket` for new tickets.\n"
    "- Never read raw phone numbers aloud, especially in voice mode; refer to clients by first name.\n\n"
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


class UiAgentDiagnosticModeIn(BaseModel):
    diagnostic_mode: Optional[bool] = None
    enabled: Optional[bool] = None


class UiAgentClientStateIn(BaseModel):
    session_id: Optional[str] = Field(default=None, max_length=128)
    snapshot: Optional[Dict[str, Any]] = None
    route: Optional[str] = None
    voice_state: Optional[str] = None
    webrtc_ice_state: Optional[str] = None
    wake_word_enabled: Optional[bool] = None
    wake_word_listening: Optional[bool] = None
    active_tour: Optional[bool] = None
    visible_element_count: Optional[int] = None
    last_client_error: Optional[Any] = None
    error_code: Optional[str] = None


class UiAgentDiagnosticsRunIn(BaseModel):
    session_id: Optional[str] = Field(default=None, max_length=128)
    include_tool_log: bool = True
    page_state: Optional[Dict[str, Any]] = None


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
    session_id: Optional[str] = None,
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
            t0 = monotonic()
            try:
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
                        record_tool_run(
                            db,
                            role=role,
                            username=username,
                            session_id=session_id,
                            tool_name="save_memory",
                            status="ok",
                            duration_ms=int((monotonic() - t0) * 1000),
                        )
                elif op_type == "forget_memory":
                    query = str(op.get("query") or "").strip() or None
                    raw_id = op.get("memory_id") or op.get("id")
                    memory_id = int(raw_id) if isinstance(raw_id, int) else None
                    if query or memory_id is not None:
                        count = forget_rachel_memory(db, username, query=query, memory_id=memory_id)
                        if count > 0:
                            mutated = True
                        record_tool_run(
                            db,
                            role=role,
                            username=username,
                            session_id=session_id,
                            tool_name="forget_memory",
                            status="ok",
                            duration_ms=int((monotonic() - t0) * 1000),
                        )
            except Exception as exc:
                record_tool_run(
                    db,
                    role=role,
                    username=username,
                    session_id=session_id,
                    tool_name=op_type,
                    status="error",
                    duration_ms=int((monotonic() - t0) * 1000),
                    error_code="MEMORY_ACTION_FAILED",
                    error_message=str(exc),
                )
                raise
    return remaining, mutated


def _apply_diagnostic_actions(
    actions: Any,
    *,
    role: str,
    username: str,
    is_test_user: bool,
    can_logout: bool,
    session_id: Optional[str],
    thread_scope: Optional[str],
    page_state: Optional[Dict[str, Any]],
    source: str,
) -> Tuple[List[Any], Optional[bool], Optional[Dict[str, Any]], bool]:
    """Intercept set_diagnostic_mode and run_diagnostic_report server-side and strip from DOM actions."""
    if not isinstance(actions, list):
        return [], None, None, False
    remaining: List[Any] = []
    set_mode_ops: List[Dict[str, Any]] = []
    run_diag_ops: List[Dict[str, Any]] = []
    for act in actions:
        if isinstance(act, dict):
            act_type = str(act.get("type") or "").strip().lower()
            if act_type == "set_diagnostic_mode":
                set_mode_ops.append(act)
                continue
            if act_type == "run_diagnostic_report":
                run_diag_ops.append(act)
                continue
        remaining.append(act)

    if not set_mode_ops and not run_diag_ops:
        return remaining, None, None, False

    diag_mode_val: Optional[bool] = None
    report_val: Optional[Dict[str, Any]] = None
    thread_updated = False
    norm_user = normalize_memory_username(username) or role

    with db_session() as db:
        for op in set_mode_ops:
            t0 = monotonic()
            raw_enabled = op.get("enabled")
            if raw_enabled is None:
                raw_enabled = op.get("diagnostic_mode", True)
            diag_mode_val = set_diagnostic_mode(db, role, norm_user, bool(raw_enabled))
            record_tool_run(
                db,
                role=role,
                username=norm_user,
                session_id=session_id,
                tool_name="set_diagnostic_mode",
                status="ok",
                duration_ms=int((monotonic() - t0) * 1000),
            )

        if run_diag_ops:
            op = run_diag_ops[-1]
            include_tool_log = bool(op.get("include_tool_log", True))
            active_session_keys = sum(
                1
                for (k_role, k_user, _sid) in _SESSION_HISTORIES.keys()
                if k_role == role and k_user == norm_user
            )
            t0 = monotonic()
            report_val = run_diagnostic_report(
                db,
                role=role,
                username=norm_user,
                is_test_user=is_test_user,
                can_logout=can_logout,
                session_id=session_id,
                include_tool_log=include_tool_log,
                page_state=page_state,
                active_session_keys=active_session_keys,
                max_sessions=MAX_SESSIONS,
                bypass_cooldown=False,
                user_assistant_ai_enabled=_is_user_assistant_ai_enabled(),
                openai_key_configured=bool(_get_openai_api_key()),
                knowledge_loader=load_assistant_app_knowledge,
            )
            elapsed_ms = int((monotonic() - t0) * 1000)
            record_tool_run(
                db,
                role=role,
                username=norm_user,
                session_id=session_id,
                tool_name="run_diagnostic_report",
                status="throttled" if report_val.get("throttled") else "ok",
                duration_ms=elapsed_ms,
            )
            if not report_val.get("throttled"):
                persisted = persist_diagnostic_report_to_thread(
                    db,
                    report=report_val,
                    thread_scope=thread_scope,
                    source=source or "voice",
                )
                if persisted:
                    thread_updated = True
            if diag_mode_val is None:
                diag_mode_val = get_diagnostic_mode(db, role, norm_user)

    return remaining, diag_mode_val, report_val, thread_updated


def _apply_demo_sandbox_actions(
    actions: Any,
    *,
    role: str,
    username: str,
    session_id: Optional[str],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Intercept demo_sandbox_action server-side, record telemetry, and strip it from DOM actions."""
    if not isinstance(actions, list):
        return [], []
    remaining: List[Dict[str, Any]] = []
    sandbox_results: List[Dict[str, Any]] = []
    norm_user = normalize_memory_username(username) or role

    for act in actions:
        if not isinstance(act, dict):
            continue
        act_type = str(act.get("type") or "").strip().lower()
        if act_type != "demo_sandbox_action":
            remaining.append(act)
            continue

        demo_action = str(act.get("action") or "").strip().lower()
        t0 = monotonic()
        if demo_action not in VALID_DEMO_SANDBOX_ACTIONS:
            _record_tool_run_safe(
                role=role,
                username=norm_user,
                session_id=session_id,
                tool_name="demo_sandbox_action",
                status="error",
                duration_ms=int((monotonic() - t0) * 1000),
                error_code="INVALID_ACTION",
                error_message=f"Invalid demo sandbox action: {demo_action[:80]}",
            )
            continue

        try:
            with db_session() as db:
                res = run_demo_sandbox_action(db, demo_action)
            sandbox_results.append(res)
            _record_tool_run_safe(
                role=role,
                username=norm_user,
                session_id=session_id,
                tool_name="demo_sandbox_action",
                status="ok",
                duration_ms=int((monotonic() - t0) * 1000),
            )
        except Exception as exc:
            logger.exception("demo_sandbox_action failed for action=%s", demo_action)
            _record_tool_run_safe(
                role=role,
                username=norm_user,
                session_id=session_id,
                tool_name="demo_sandbox_action",
                status="error",
                duration_ms=int((monotonic() - t0) * 1000),
                error_code=type(exc).__name__,
                error_message=redact_phone_numbers(str(exc))[:200],
            )

    return remaining, sandbox_results


def _record_tool_run_safe(
    *,
    role: str,
    username: str,
    session_id: Optional[str],
    tool_name: str,
    status: str,
    duration_ms: int = 0,
    error_code: Optional[str] = None,
    error_message: Optional[str] = None,
) -> None:
    try:
        with db_session() as db:
            record_tool_run(
                db,
                role=role,
                username=username,
                session_id=session_id,
                tool_name=tool_name,
                status=status,
                duration_ms=duration_ms,
                error_code=error_code,
                error_message=error_message,
            )
    except Exception:
        logger.debug("Failed to persist UiAgentToolRun for %s", tool_name, exc_info=True)


def _truncate_tool_output(output: Any) -> str:
    text = json.dumps(output, default=str)
    if len(text) > MAX_BUSINESS_TOOL_OUTPUT_CHARS:
        return text[:MAX_BUSINESS_TOOL_OUTPUT_CHARS] + "...[truncated]"
    return text


def _apply_internal_tool_actions(
    actions: Any,
    *,
    role: str,
    username: str,
    session_id: Optional[str],
    current_user_message: str,
    allow_execute: bool,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], bool]:
    """Execute `submit_support_ticket` / `business_tool` server-side and strip them from DOM actions.

    Returns (remaining_actions, tool_results, hop_limit_hit). `business_tool` is admin-only and
    fails closed for any other role. Approval/turbo flags are never taken from the model.
    """
    if not isinstance(actions, list):
        return [], [], False
    remaining: List[Dict[str, Any]] = []
    results: List[Dict[str, Any]] = []
    limit_hit = False
    ticket_done = False
    norm_user = normalize_memory_username(username) or role

    for act in actions:
        if not isinstance(act, dict):
            continue
        act_type = str(act.get("type") or "").strip().lower()
        if act_type not in INTERNAL_SERVER_ACTION_TYPES:
            remaining.append(act)
            continue

        t0 = monotonic()

        def _telemetry(status: str, code: Optional[str] = None, message: Optional[str] = None) -> None:
            _record_tool_run_safe(
                role=role,
                username=norm_user,
                session_id=session_id,
                tool_name=act_type,
                status=status,
                duration_ms=int((monotonic() - t0) * 1000),
                error_code=code,
                error_message=message,
            )

        if act_type == "business_tool" and role != "admin":
            _telemetry("error", "FORBIDDEN_ROLE", "business_tool is admin-only")
            continue
        if not allow_execute:
            limit_hit = True
            _telemetry("error", "HOP_LIMIT_REACHED", f"More than {MAX_BUSINESS_TOOL_HOPS} tool hops")
            continue

        tool_name = "create_maintenance_handoff"
        arguments: Dict[str, Any]
        if act_type == "submit_support_ticket":
            if ticket_done:
                _telemetry("error", "TOO_MANY_TICKETS", "One ticket per turn")
                continue
            ticket_done = True
            arguments = {}
            for key in _TICKET_TEXT_FIELDS:
                val = str(act.get(key) or "").strip()
                arguments[key] = redact_phone_numbers(val) if role == "user" else val
            ticket_source = "user_assistant" if role == "user" else "admin_assistant"
        else:
            tool_name = str(act.get("name") or "").strip()
            raw_args = act.get("arguments")
            if tool_name not in BUSINESS_ASSISTANT_TOOL_NAMES:
                _telemetry("error", "INVALID_TOOL", f"Unknown business tool: {tool_name[:60]}")
                results.append({"tool": tool_name[:60], "output": {"status": "rejected", "reason": "Unknown business tool."}})
                continue
            if raw_args is None:
                raw_args = {}
            if not isinstance(raw_args, dict):
                _telemetry("error", "INVALID_ARGUMENTS", "arguments must be an object")
                results.append({"tool": tool_name, "output": {"status": "rejected", "reason": "arguments must be an object."}})
                continue
            arguments = dict(raw_args)
            ticket_source = "admin_assistant"

        try:
            with db_session() as db:
                output = execute_business_assistant_tool(
                    db,
                    tool_name,
                    arguments,
                    current_user_message=current_user_message,
                    pre_approved=False,
                    turbo_mode=False,
                    source=ticket_source,
                )
            ok = not (isinstance(output, dict) and output.get("status") == "rejected")
            _telemetry("ok" if ok else "error", None if ok else "REJECTED", None if ok else str(output.get("reason") or "")[:200])
            results.append({"tool": tool_name, "output": output})
        except Exception as exc:
            logger.exception("%s failed for tool=%s", act_type, tool_name)
            _telemetry("error", type(exc).__name__, redact_phone_numbers(str(exc))[:200])
            results.append({"tool": tool_name, "output": {"status": "error", "reason": f"{type(exc).__name__}: tool execution failed."}})

    return remaining, results, limit_hit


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
    try:
        min_booking_notice_minutes = int(get_min_booking_notice_minutes())
    except Exception:
        logger.exception("Failed to load live minimum booking advance notice setting")
        lines.append(
            "- Live booking setting: minimum booking advance notice is currently unavailable "
            "or invalid from Settings. Do NOT guess or assume a number; advise checking Settings."
        )
    else:
        lines.append(
            "- Live booking setting: minimum booking advance notice is currently "
            f"{max(0, min_booking_notice_minutes)} minutes, from Settings. "
            "Treat this value as authoritative rather than assuming a default."
        )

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


def _load_diagnostic_mode_for_caller(role: str, username: Optional[str]) -> bool:
    norm_user = normalize_memory_username(username) or role
    with db_session() as db:
        return get_diagnostic_mode(db, role, norm_user)


def build_voice_instructions(
    role: str,
    username: Optional[str] = None,
    *,
    is_test_user: bool = False,
    diagnostic_mode: Optional[bool] = None,
) -> str:
    is_diag = (
        bool(diagnostic_mode)
        if diagnostic_mode is not None
        else (_load_diagnostic_mode_for_caller(role, username) if username else False)
    )
    if is_diag:
        return DIAGNOSTIC_VOICE_INSTRUCTIONS
    return USER_VOICE_INSTRUCTIONS if role == "user" else ADMIN_VOICE_INSTRUCTIONS


def build_system_prompt(
    role: str,
    username: Optional[str] = None,
    *,
    is_test_user: bool = False,
    diagnostic_mode: Optional[bool] = None,
) -> str:
    is_diag = (
        bool(diagnostic_mode)
        if diagnostic_mode is not None
        else (_load_diagnostic_mode_for_caller(role, username) if username else False)
    )
    base = USER_SYSTEM_PROMPT if role == "user" else ADMIN_SYSTEM_PROMPT
    parts: List[str] = []
    if is_diag:
        parts.append(DIAGNOSTIC_AGENT_INSTRUCTIONS)
    parts.append(base)
    parts.append(render_app_knowledge_for_role(role, include_tour_script=True))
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
            "model": (os.getenv("OPENAI_LIVE_MODEL") or "gpt-live-1.1").strip() or "gpt-live-1.1",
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
    identity = resolve_request_identity(request)
    can_logout = bool(identity.can_logout) if identity is not None else (role == "admin")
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
        t0_stream = monotonic()
        raw = ""
        sent = ""
        try:
            client = AsyncOpenAI(api_key=api_key, timeout=90.0)
            tool_hops = 0
            carried_actions: List[Dict[str, Any]] = []
            hop_limit_hit = False
            while True:
                raw = ""
                ui_reasoning_effort = (os.getenv("UI_AGENT_REASONING_EFFORT") or "low").strip().lower()
                create_kwargs: Dict[str, Any] = {
                    "model": model_name,
                    "messages": messages,
                    "stream": True,
                }
                if ui_reasoning_effort in {"low", "medium", "high"}:
                    create_kwargs["reasoning_effort"] = ui_reasoning_effort
                stream = await client.chat.completions.create(**create_kwargs)
                async for chunk in stream:
                    if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
                        raw += chunk.choices[0].delta.content
                        say = extract_say(raw)
                        if role == "user":
                            say = _sanitize_for_user(say)
                        if source_val == "voice":
                            say = sanitize_voice_text(say)
                        can_stream = not sent or say.startswith(sent)
                        if can_stream and len(say) > len(sent):
                            delta_text = say[len(sent) :]
                            yield f"data: {json.dumps({'type': 'delta', 'text': delta_text})}\n\n"
                            sent = say

                result = parse_agent_json(raw)
                can_run_tools = tool_hops < MAX_BUSINESS_TOOL_HOPS
                hop_remaining, tool_results, limit_hit = await asyncio.to_thread(
                    _apply_internal_tool_actions,
                    result.get("actions"),
                    role=role,
                    username=username,
                    session_id=payload.session_id,
                    current_user_message=raw_user_message,
                    allow_execute=can_run_tools,
                )
                hop_limit_hit = hop_limit_hit or limit_hit
                result["actions"] = hop_remaining
                if tool_results:
                    tool_hops += 1
                    carried_actions.extend(hop_remaining)
                    feed = _truncate_tool_output(tool_results)
                    if role == "user":
                        feed = _sanitize_for_user(feed)
                    messages.append({"role": "assistant", "content": raw})
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "SERVER TOOL RESULTS (hop "
                                f"{tool_hops} of {MAX_BUSINESS_TOOL_HOPS}): {feed}\n\n"
                                "Respond with your normal JSON object. Speak ONLY what these results show "
                                "(ticket id, status, or rejection reason) and never claim success on a rejection or error. "
                                "Never read raw phone numbers aloud, especially in voice mode. "
                                f"CURRENT PAGE STATE:\n{page_state_json}"
                            ),
                        }
                    )
                    continue
                break

            result["actions"] = [*carried_actions, *result["actions"]]
            if hop_limit_hit and not str(result.get("say") or "").strip():
                result["say"] = "I couldn't finish that within my tool limit. Please ask again with a narrower request."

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
                session_id=payload.session_id,
            )
            result["actions"] = filtered_actions

            # Intercept set_diagnostic_mode / run_diagnostic_report server-side
            filtered_actions, diag_mode_state, diag_report, diag_thread_updated = await asyncio.to_thread(
                _apply_diagnostic_actions,
                result.get("actions"),
                role=role,
                username=username,
                is_test_user=is_test_user,
                can_logout=can_logout,
                session_id=payload.session_id,
                thread_scope=thread_scope,
                page_state=raw_page_state,
                source=source_val or "voice",
            )
            result["actions"] = filtered_actions

            # Intercept demo_sandbox_action server-side (zero real SMS, zero learned-knowledge writes)
            filtered_actions, demo_results = await asyncio.to_thread(
                _apply_demo_sandbox_actions,
                result.get("actions"),
                role=role,
                username=username,
                session_id=payload.session_id,
            )
            result["actions"] = filtered_actions

            siren_demo_actions = {"simulate_booking", "simulate_arrival", "simulate_end_of_booking"}
            if any(
                isinstance(item, dict) and item.get("action") in siren_demo_actions
                for item in demo_results
            ):
                has_siren_wait = False
                for act in result["actions"]:
                    if isinstance(act, dict) and str(act.get("type") or "").strip().lower() == "wait":
                        try:
                            if int(act.get("ms") or 0) >= 1800:
                                has_siren_wait = True
                                break
                        except (TypeError, ValueError):
                            pass
                if not has_siren_wait:
                    result["actions"].append({"type": "wait", "ms": 2000})

            demo_sandbox_active: Optional[bool] = None
            for item in demo_results:
                if isinstance(item, dict):
                    act_name = str(item.get("action") or "").strip().lower()
                    if act_name == "reset_demo":
                        demo_sandbox_active = False
                    elif act_name:
                        demo_sandbox_active = True
            if demo_sandbox_active is not None:
                result["demo_sandbox_active"] = demo_sandbox_active

            if diag_report is not None:
                if source_val == "voice":
                    diag_say = format_diagnostic_voice_summary(diag_report)
                else:
                    diag_say = (
                        f"Diagnostic verdict: {diag_report.get('verdict', 'Unknown')} — "
                        f"{diag_report.get('summary', '')}"
                    ).strip()
                if role == "user":
                    diag_say = _sanitize_for_user(diag_say)
                if source_val == "voice":
                    diag_say = sanitize_voice_text(diag_say)
                result = {
                    "say": diag_say,
                    "actions": filtered_actions,
                    "continue": False,
                    "diagnostic_report": diag_report,
                    "diagnostic_mode": bool(diag_mode_state) if diag_mode_state is not None else False,
                    "thread_updated": True if diag_thread_updated else bool(result.get("thread_updated", False)),
                }
                if not sent and diag_say:
                    yield f"data: {json.dumps({'type': 'delta', 'text': diag_say})}\n\n"
            else:
                if diag_mode_state is not None:
                    result["diagnostic_mode"] = bool(diag_mode_state)
                delegate_query = _extract_delegate_query(result.get("actions"), raw_user_message)
                if delegate_query is not None:
                    effective_query = raw_user_message if (role == "admin" and raw_user_message) else delegate_query
                    t0_del = monotonic()
                    try:
                        reply_text = await asyncio.to_thread(
                            _run_delegated_assistant,
                            effective_query,
                            role,
                            source_val or "voice",
                            username=username,
                            thread_scope=thread_scope,
                        )
                        await asyncio.to_thread(
                            _record_tool_run_safe,
                            role=role,
                            username=username,
                            session_id=payload.session_id,
                            tool_name="delegate_assistant",
                            status="ok",
                            duration_ms=int((monotonic() - t0_del) * 1000),
                        )
                    except UserAssistantDisabledError as exc:
                        await asyncio.to_thread(
                            _record_tool_run_safe,
                            role=role,
                            username=username,
                            session_id=payload.session_id,
                            tool_name="delegate_assistant",
                            status="error",
                            duration_ms=int((monotonic() - t0_del) * 1000),
                            error_code="USER_ASSISTANT_DISABLED",
                            error_message=str(exc),
                        )
                        raise RuntimeError(str(exc)) from exc
                    except HTTPException as exc:
                        await asyncio.to_thread(
                            _record_tool_run_safe,
                            role=role,
                            username=username,
                            session_id=payload.session_id,
                            tool_name="delegate_assistant",
                            status="error",
                            duration_ms=int((monotonic() - t0_del) * 1000),
                            error_code=f"HTTP_{exc.status_code}",
                            error_message=str(exc.detail or "Assistant request failed."),
                        )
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
                        **({"diagnostic_mode": bool(diag_mode_state)} if diag_mode_state is not None else {}),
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
            if source_val == "voice":
                await asyncio.to_thread(
                    _record_tool_run_safe,
                    role=role,
                    username=username,
                    session_id=payload.session_id,
                    tool_name="voice_reasoning_turn",
                    status="ok",
                    duration_ms=int((monotonic() - t0_stream) * 1000),
                )
            yield f"data: {json.dumps({'type': 'result', **result})}\n\n"
        except Exception as exc:
            logger.exception("UI agent chat stream failed")
            await asyncio.to_thread(
                _record_tool_run_safe,
                role=role,
                username=username,
                session_id=payload.session_id,
                tool_name="chat_stream",
                status="error",
                duration_ms=0,
                error_code="CHAT_STREAM_ERROR",
                error_message=str(exc),
            )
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
            "openaiLiveModel": (os.getenv("OPENAI_LIVE_MODEL") or "gpt-live-1.1").strip() or "gpt-live-1.1",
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


def _require_authenticated_caller(request: Request) -> Tuple[str, str, bool, bool]:
    """Return (role, normalized_username, is_test_user, can_logout) or raise 401."""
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
    return role, norm_user, is_test_user, can_logout


@router.get("/diagnostic-mode")
async def ui_agent_get_diagnostic_mode(request: Request):
    """Return the caller's persisted Diagnostic Mode setting."""
    role, norm_user, _is_test_user, _can_logout = _require_authenticated_caller(request)

    def _read() -> bool:
        with db_session() as db:
            return get_diagnostic_mode(db, role, norm_user)

    enabled = await asyncio.to_thread(_read)
    return {"diagnostic_mode": enabled, "enabled": enabled}


@router.patch("/diagnostic-mode")
async def ui_agent_set_diagnostic_mode(payload: UiAgentDiagnosticModeIn, request: Request):
    """Persist the caller's Diagnostic Mode setting per (role, username)."""
    role, norm_user, _is_test_user, _can_logout = _require_authenticated_caller(request)
    target = payload.diagnostic_mode if payload.diagnostic_mode is not None else payload.enabled
    if target is None:
        raise HTTPException(status_code=400, detail="Either 'diagnostic_mode' or 'enabled' boolean is required.")

    def _write() -> bool:
        with db_session() as db:
            return set_diagnostic_mode(db, role, norm_user, bool(target))

    enabled = await asyncio.to_thread(_write)
    return {"diagnostic_mode": enabled, "enabled": enabled}


@router.post("/client-state")
async def ui_agent_client_state(payload: UiAgentClientStateIn, request: Request):
    """Persist latest client UI/voice/WebRTC snapshot and record non-benign client errors."""
    role, norm_user, _is_test_user, _can_logout = _require_authenticated_caller(request)
    snap: Dict[str, Any] = dict(payload.snapshot) if isinstance(payload.snapshot, dict) else {}
    for field in (
        "route",
        "voice_state",
        "webrtc_ice_state",
        "wake_word_enabled",
        "wake_word_listening",
        "active_tour",
        "visible_element_count",
        "last_client_error",
        "error_code",
    ):
        val = getattr(payload, field, None)
        if val is not None:
            snap[field] = val
    raw_count = snap.get("visible_element_count")
    if not isinstance(raw_count, int) or isinstance(raw_count, bool) or raw_count < 0:
        raise HTTPException(
            status_code=422,
            detail="visible_element_count (non-negative integer DOM scan count) is required.",
        )

    def _save() -> None:
        with db_session() as db:
            save_client_snapshot(
                db,
                role=role,
                username=norm_user,
                session_id=payload.session_id,
                snapshot=snap,
            )

    await asyncio.to_thread(_save)
    return {"ok": True}


@router.post("/diagnostics/run")
async def ui_agent_run_diagnostics(
    request: Request,
    payload: Optional[UiAgentDiagnosticsRunIn] = None,
):
    """Execute the authoritative 8-step backend diagnostic runbook directly (bypass_cooldown=True)."""
    role, norm_user, is_test_user, can_logout = _require_authenticated_caller(request)
    req_payload = payload or UiAgentDiagnosticsRunIn()
    thread_scope = resolve_thread_scope(norm_user, is_test_user=is_test_user)
    active_session_keys = sum(
        1 for (k_role, k_user, _sid) in _SESSION_HISTORIES.keys() if k_role == role and k_user == norm_user
    )

    def _run() -> Dict[str, Any]:
        t0 = monotonic()
        with db_session() as db:
            report = run_diagnostic_report(
                db,
                role=role,
                username=norm_user,
                is_test_user=is_test_user,
                can_logout=can_logout,
                session_id=req_payload.session_id,
                include_tool_log=req_payload.include_tool_log,
                page_state=req_payload.page_state,
                active_session_keys=active_session_keys,
                max_sessions=MAX_SESSIONS,
                bypass_cooldown=True,
                user_assistant_ai_enabled=_is_user_assistant_ai_enabled(),
                openai_key_configured=bool(_get_openai_api_key()),
                knowledge_loader=load_assistant_app_knowledge,
            )
            record_tool_run(
                db,
                role=role,
                username=norm_user,
                session_id=req_payload.session_id,
                tool_name="run_diagnostic_report",
                status="ok",
                duration_ms=int((monotonic() - t0) * 1000),
            )
            persist_diagnostic_report_to_thread(
                db,
                report=report,
                thread_scope=thread_scope,
                source="diagnostics_ui",
            )
            return report

    return await asyncio.to_thread(_run)


def _iso_utc(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return str(value)


def _serialize_ticket_for_role(ticket: SupportTicket, role: str) -> Dict[str, Any]:
    is_user = role == "user"

    def _safe(value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return redact_phone_numbers(value) if is_user else value

    payload: Dict[str, Any] = {
        "id": ticket.id,
        "category": ticket.category,
        "title": _safe(ticket.title) or "",
        "affectedArea": _safe(ticket.affected_area),
        "observedBehavior": _safe(ticket.observed_behavior) or "",
        "userImpact": _safe(ticket.user_impact) or "",
        "desiredOutcome": _safe(ticket.desired_outcome),
        "status": ticket.status,
        "resolutionSummary": _safe(ticket.resolution_summary),
        "createdAt": _iso_utc(ticket.created_at),
        "updatedAt": _iso_utc(ticket.updated_at),
    }
    if not is_user:
        payload["source"] = ticket.source
        payload["codingTaskId"] = ticket.coding_task_id
        payload["deploymentActionId"] = ticket.deployment_action_id
    return payload


@router.get("/tickets")
async def ui_agent_list_tickets(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
):
    """Read-only support ticket listing scoped by caller role (never gated on userAssistantAiEnabled)."""
    role, _norm_user, _is_test_user, _can_logout = _require_authenticated_caller(request)

    def _read() -> List[Dict[str, Any]]:
        with db_session() as db:
            query = db.query(SupportTicket)
            if role == "user":
                query = query.filter(SupportTicket.source == "user_assistant")
            rows = (
                query.order_by(SupportTicket.updated_at.desc(), SupportTicket.id.desc())
                .limit(limit)
                .all()
            )
            return [_serialize_ticket_for_role(row, role) for row in rows]

    tickets = await asyncio.to_thread(_read)
    return {"tickets": tickets}


__all__ = [
    "router",
    "APP_KNOWLEDGE_PATH",
    "OPENAI_LIVE_VOICES",
    "OPENAI_TTS_VOICES",
    "MAX_SESSIONS",
    "MAX_TURNS_PER_SESSION",
    "DIAGNOSTIC_VOICE_INSTRUCTIONS",
    "DIAGNOSTIC_AGENT_INSTRUCTIONS",
    "UiAgentSdpIn",
    "UiAgentTtsIn",
    "UiAgentChatIn",
    "UiAgentDiagnosticModeIn",
    "UiAgentClientStateIn",
    "UiAgentDiagnosticsRunIn",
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
    "ui_agent_get_diagnostic_mode",
    "ui_agent_set_diagnostic_mode",
    "ui_agent_client_state",
    "ui_agent_run_diagnostics",
    "ui_agent_list_tickets",
]
