"""Backend-Agent Diagnostic Mode & 8-Step System Diagnostic Runbook service.

Ports the authoritative 8-step internal diagnostic runbook with real live DB/runtime checks,
15-second per-(role, username, session_id) cooldown, benign client error filtering,
Markdown thread persistence with 30-second dedupe, and voice-safe executive summaries.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

try:
    from backend.models.domain import (
        AppointmentAssistantMessage,
        RachelMemory,
        ScheduledAssistantTask,
        UiAgentClientSnapshot,
        UiAgentDiagnosticSetting,
        UiAgentToolRun,
    )
    from backend.services.appointment_workflow_service import post_assistant_message
    from backend.services.rachel_memory_service import (
        message_matches_thread_scope,
        normalize_memory_username,
        resolve_thread_scope,
    )
    from backend.services.user_service import load_user_app_config, redact_phone_numbers
except ImportError:
    from models.domain import (
        AppointmentAssistantMessage,
        RachelMemory,
        ScheduledAssistantTask,
        UiAgentClientSnapshot,
        UiAgentDiagnosticSetting,
        UiAgentToolRun,
    )
    from services.appointment_workflow_service import post_assistant_message
    from services.rachel_memory_service import (
        message_matches_thread_scope,
        normalize_memory_username,
        resolve_thread_scope,
    )
    from services.user_service import load_user_app_config, redact_phone_numbers


EXPECTED_CORE_UI_AGENT_TOOLS: Tuple[str, ...] = (
    "navigate",
    "click",
    "type",
    "select",
    "pick_date",
    "check",
    "scroll",
    "wait",
    "delegate_assistant",
    "save_memory",
    "forget_memory",
    "run_diagnostic_report",
)

REGISTERED_UI_AGENT_TOOLS: frozenset[str] = frozenset(
    EXPECTED_CORE_UI_AGENT_TOOLS
    + ("set_diagnostic_mode", "demo_sandbox_action", "submit_support_ticket", "business_tool")
)

DIAGNOSTIC_COOLDOWN_SECONDS = 15
DIAGNOSTIC_THREAD_DEDUPE_SECONDS = 30
CANNOT_DO_BOUNDARY = "No shell, no source code, no direct git/infra access"

_BENIGN_ERROR_PATTERNS = (
    re.compile(r"\babort(?:ed|error)?\b", re.IGNORECASE),
    re.compile(r"\buser\s+cancel(?:led|ed)?\b", re.IGNORECASE),
    re.compile(r"\bclient\s+disconnect(?:ed)?\b", re.IGNORECASE),
    re.compile(r"\bwebsocket\s+closed\b", re.IGNORECASE),
    re.compile(r"\bice\s+disconnected\b", re.IGNORECASE),
    re.compile(r"\bnormal\s+closure\b", re.IGNORECASE),
    re.compile(r"\bnetwork\s+changed\b", re.IGNORECASE),
    re.compile(r"\bno-speech\b", re.IGNORECASE),
)

_BENIGN_ERROR_CODES = frozenset(
    {
        "ABORT_ERR",
        "ABORTERROR",
        "CLIENT_DISCONNECTED",
        "USER_CANCELLED",
        "NO_SPEECH",
        "NORMAL_CLOSE",
    }
)


def _normalize_role(role: Optional[str]) -> str:
    return "user" if (role or "").strip().lower() == "user" else "admin"


def _normalize_username(username: Optional[str], role: str) -> str:
    norm = normalize_memory_username(username)
    return norm if norm else _normalize_role(role)


def is_benign_runtime_error(
    error_code: Optional[str] = None,
    error_message: Optional[str] = None,
) -> bool:
    """Return True for benign disconnects, aborts, or expected idle timeouts."""
    code = (error_code or "").strip().upper()
    if code and code in _BENIGN_ERROR_CODES:
        return True
    msg = (error_message or "").strip()
    if not msg:
        return False
    return any(pat.search(msg) for pat in _BENIGN_ERROR_PATTERNS)


def get_diagnostic_mode(db: Session, role: str, username: str) -> bool:
    """Retrieve the persistent Diagnostic Mode toggle for (role, username). Defaults to False."""
    norm_role = _normalize_role(role)
    norm_user = _normalize_username(username, norm_role)
    row = (
        db.query(UiAgentDiagnosticSetting)
        .filter(
            UiAgentDiagnosticSetting.role == norm_role,
            UiAgentDiagnosticSetting.username == norm_user,
        )
        .first()
    )
    return bool(row.diagnostic_mode) if row is not None else False


def set_diagnostic_mode(db: Session, role: str, username: str, enabled: bool) -> bool:
    """Persist the Diagnostic Mode toggle for (role, username)."""
    norm_role = _normalize_role(role)
    norm_user = _normalize_username(username, norm_role)
    flag = bool(enabled)
    now_utc = datetime.utcnow()
    row = (
        db.query(UiAgentDiagnosticSetting)
        .filter(
            UiAgentDiagnosticSetting.role == norm_role,
            UiAgentDiagnosticSetting.username == norm_user,
        )
        .first()
    )
    if row is None:
        row = UiAgentDiagnosticSetting(
            role=norm_role,
            username=norm_user,
            diagnostic_mode=flag,
            updated_at=now_utc,
        )
        db.add(row)
    else:
        row.diagnostic_mode = flag
        row.updated_at = now_utc
    db.commit()
    return bool(row.diagnostic_mode)


def record_tool_run(
    db: Session,
    *,
    role: str,
    username: str,
    session_id: Optional[str],
    tool_name: str,
    status: str,
    duration_ms: int = 0,
    error_code: Optional[str] = None,
    error_message: Optional[str] = None,
) -> UiAgentToolRun:
    """Persist a UI-agent tool execution or error record (phone-redacted for user role)."""
    norm_role = _normalize_role(role)
    norm_user = _normalize_username(username, norm_role)
    clean_status = (status or "ok").strip().lower()
    if clean_status not in ("ok", "error", "throttled"):
        clean_status = "error" if error_code or error_message else "ok"

    msg = str(error_message).strip()[:1000] if error_message else None
    if msg and norm_role == "user":
        msg = redact_phone_numbers(msg)
    code = str(error_code).strip()[:120] if error_code else None
    sid = (session_id or "").strip()[:128] or None

    row = UiAgentToolRun(
        role=norm_role,
        username=norm_user,
        session_id=sid,
        tool_name=(tool_name or "unknown").strip()[:120] or "unknown",
        status=clean_status,
        duration_ms=max(0, int(duration_ms or 0)),
        error_code=code,
        error_message=msg,
        created_at=datetime.utcnow(),
    )
    db.add(row)
    db.commit()
    return row


def _sanitize_snapshot_for_user(snapshot: Any) -> Any:
    if isinstance(snapshot, str):
        return redact_phone_numbers(snapshot)
    if isinstance(snapshot, list):
        return [_sanitize_snapshot_for_user(item) for item in snapshot]
    if isinstance(snapshot, dict):
        return {str(k): _sanitize_snapshot_for_user(v) for k, v in snapshot.items()}
    return snapshot


def save_client_snapshot(
    db: Session,
    *,
    role: str,
    username: str,
    session_id: Optional[str],
    snapshot: Dict[str, Any],
) -> UiAgentClientSnapshot:
    """Upsert latest client UI/voice snapshot and log non-benign client errors into UiAgentToolRun."""
    norm_role = _normalize_role(role)
    norm_user = _normalize_username(username, norm_role)
    sid = (session_id or "").strip()[:128] or None
    payload = dict(snapshot) if isinstance(snapshot, dict) else {}
    if norm_role == "user":
        payload = _sanitize_snapshot_for_user(payload)

    now_utc = datetime.utcnow()
    encoded = json.dumps(payload, default=str)[:16000]

    query = db.query(UiAgentClientSnapshot).filter(
        UiAgentClientSnapshot.role == norm_role,
        UiAgentClientSnapshot.username == norm_user,
    )
    if sid is not None:
        query = query.filter(UiAgentClientSnapshot.session_id == sid)
    else:
        query = query.filter(UiAgentClientSnapshot.session_id.is_(None))
    row = query.order_by(UiAgentClientSnapshot.updated_at.desc()).first()

    if row is None:
        row = UiAgentClientSnapshot(
            role=norm_role,
            username=norm_user,
            session_id=sid,
            snapshot_json=encoded,
            updated_at=now_utc,
        )
        db.add(row)
    else:
        row.snapshot_json = encoded
        row.updated_at = now_utc
    db.commit()

    # Record non-benign client runtime error into UiAgentToolRun (tool_name="client_runtime")
    raw_err = payload.get("last_client_error") or payload.get("client_error") or payload.get("error")
    err_code: Optional[str] = None
    err_msg: Optional[str] = None
    if isinstance(raw_err, dict):
        err_code = str(raw_err.get("code") or raw_err.get("error_code") or "").strip() or None
        err_msg = str(raw_err.get("message") or raw_err.get("detail") or "").strip() or None
    elif isinstance(raw_err, str) and raw_err.strip():
        err_code = str(payload.get("error_code") or "CLIENT_ERROR").strip() or "CLIENT_ERROR"
        err_msg = raw_err.strip()

    if err_msg and not is_benign_runtime_error(err_code, err_msg):
        record_tool_run(
            db,
            role=norm_role,
            username=norm_user,
            session_id=sid,
            tool_name="client_runtime",
            status="error",
            duration_ms=0,
            error_code=err_code or "CLIENT_ERROR",
            error_message=err_msg,
        )

    return row


def _default_knowledge_path() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "assistant_app_knowledge.json"


def _inspect_knowledge(
    knowledge_loader: Optional[Callable[[], Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Load and summarize assistant_app_knowledge.json without masking errors."""
    try:
        if knowledge_loader is not None:
            data = knowledge_loader()
        else:
            raw = _default_knowledge_path().read_text(encoding="utf-8")
            data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("surfaces"), dict):
            raise RuntimeError("Assistant app knowledge missing required surfaces.")
    except Exception as exc:
        return (
            {
                "loaded": False,
                "version": None,
                "user_pages_count": 0,
                "admin_pages_count": 0,
                "playbooks_count": 0,
                "error": str(exc),
            },
            None,
        )

    surfaces = data.get("surfaces") or {}
    user_pages = (surfaces.get("user") or {}).get("pages") or []
    admin_pages = (surfaces.get("admin") or {}).get("pages") or []
    playbooks_map = data.get("walkthrough_playbooks") or {}
    user_pbs = playbooks_map.get("user") or []
    admin_pbs = playbooks_map.get("admin") or []
    return (
        {
            "loaded": True,
            "version": data.get("version"),
            "user_pages_count": len(user_pages) if isinstance(user_pages, list) else 0,
            "admin_pages_count": len(admin_pages) if isinstance(admin_pages, list) else 0,
            "playbooks_count": (len(user_pbs) if isinstance(user_pbs, list) else 0)
            + (len(admin_pbs) if isinstance(admin_pbs, list) else 0),
            "error": None,
        },
        data,
    )


def _extract_allowed_routes_for_role(role: str, knowledge_data: Optional[Dict[str, Any]]) -> List[str]:
    """Return canonical allowed base routes for the given role from assistant_app_knowledge.json."""
    routes: Set[str] = set()
    if isinstance(knowledge_data, dict):
        surface_key = "user" if role == "user" else "admin"
        surface = (knowledge_data.get("surfaces") or {}).get(surface_key) or {}
        for tab_key in ("desktop_tabs", "mobile_tabs"):
            for item in surface.get(tab_key) or []:
                if isinstance(item, dict):
                    r = str(item.get("route") or "").strip()
                    if r.startswith("/"):
                        routes.add(r.split("?", 1)[0])
        for page in surface.get("pages") or []:
            if isinstance(page, dict):
                r = str(page.get("route") or "").strip()
                if r.startswith("/"):
                    routes.add(r.split("?", 1)[0])

    if role == "admin":
        routes.add("/inbox")
        if not routes:
            routes.update({"/", "/inbox", "/chat", "/bookings", "/tally", "/arrivals", "/assistant", "/settings"})
    else:
        if not routes:
            routes.update({"/bookings", "/tally", "/arrivals", "/assistant"})

    return sorted(routes)


def _normalize_route_base(route: str) -> str:
    cleaned = (route or "").strip()
    if not cleaned:
        return ""
    base = cleaned.split("?", 1)[0].split("#", 1)[0]
    if len(base) > 1 and base.endswith("/"):
        base = base.rstrip("/")
    return base


def _is_route_allowed(route: str, allowed_routes: List[str]) -> bool:
    base = _normalize_route_base(route)
    if not base:
        return False
    return base in allowed_routes


def _parse_snapshot_json(raw: Optional[str]) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def run_diagnostic_report(
    db: Session,
    *,
    role: str,
    username: str,
    is_test_user: bool,
    can_logout: bool,
    session_id: Optional[str] = None,
    include_tool_log: bool = True,
    page_state: Optional[Dict[str, Any]] = None,
    active_session_keys: int = 0,
    max_sessions: int = 64,
    bypass_cooldown: bool = False,
    registered_tools: Optional[Iterable[str]] = None,
    user_assistant_ai_enabled: Optional[bool] = None,
    openai_key_configured: Optional[bool] = None,
    knowledge_loader: Optional[Callable[[], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Execute the authoritative 8-step internal system diagnostic runbook with live server data."""
    norm_role = _normalize_role(role)
    norm_user = _normalize_username(username, norm_role)
    sid = (session_id or "").strip()[:128] or None
    now_utc = datetime.utcnow()

    # Safeguard: 15-second cooldown per (role, username, session_id) unless bypassed by direct UI click
    if not bypass_cooldown:
        cooldown_cutoff = now_utc - timedelta(seconds=DIAGNOSTIC_COOLDOWN_SECONDS)
        cd_query = db.query(UiAgentToolRun).filter(
            UiAgentToolRun.role == norm_role,
            UiAgentToolRun.username == norm_user,
            UiAgentToolRun.tool_name == "run_diagnostic_report",
            UiAgentToolRun.status == "ok",
            UiAgentToolRun.created_at >= cooldown_cutoff,
        )
        if sid is not None:
            cd_query = cd_query.filter(UiAgentToolRun.session_id == sid)
        if cd_query.first() is not None:
            return {
                "status": "ok",
                "verdict": "Cached",
                "throttled": True,
                "terminal": True,
                "summary": "Diagnostic report ran within the last 15 seconds.",
            }

    working: List[str] = []
    not_working: List[str] = []

    if user_assistant_ai_enabled is None:
        cfg = load_user_app_config()
        ai_enabled = bool(cfg.get("userAssistantAiEnabled", True)) if isinstance(cfg, dict) else True
    else:
        ai_enabled = bool(user_assistant_ai_enabled)

    if openai_key_configured is None:
        key_configured = bool((os.getenv("OPENAI_API_KEY") or "").strip())
    else:
        key_configured = bool(openai_key_configured)

    # Step 1: Session / Transport / Models / Configuration
    voice_model = (os.getenv("OPENAI_LIVE_MODEL") or "gpt-live-1.1").strip() or "gpt-live-1.1"
    delegation_model = (os.getenv("UI_AGENT_MODEL") or "gpt-6-luna").strip() or "gpt-6-luna"
    workflow_model = (os.getenv("APPOINTMENT_ASSISTANT_MODEL") or "gpt-6-luna").strip() or "gpt-6-luna"
    tts_model = (os.getenv("UI_AGENT_TTS_MODEL") or "gpt-4o-mini-tts").strip() or "gpt-4o-mini-tts"

    step_1 = {
        "transport": "openai_gpt_live_webrtc",
        "delegation_mode": "client_delegation",
        "models": {
            "voice": voice_model,
            "delegation": delegation_model,
            "workflow": workflow_model,
            "tts": tts_model,
        },
        "openai_key_configured": key_configured,
        "user_assistant_ai_enabled": ai_enabled,
        "active_sessions": int(active_session_keys),
        "max_sessions": int(max_sessions),
    }
    if key_configured:
        working.append(f"Session & Models: {voice_model} voice + {delegation_model} delegation configured")
    else:
        not_working.append("OpenAI API key is not configured")

    # Step 2: Tool Inventory & App Knowledge
    reg_set = set(registered_tools) if registered_tools is not None else set(REGISTERED_UI_AGENT_TOOLS)
    missing_tools = [t for t in EXPECTED_CORE_UI_AGENT_TOOLS if t not in reg_set]
    knowledge_status, knowledge_data = _inspect_knowledge(knowledge_loader)

    step_2 = {
        "expected_count": len(EXPECTED_CORE_UI_AGENT_TOOLS),
        "present_count": len(reg_set),
        "missing_tools": missing_tools,
        "knowledge": knowledge_status,
        "status": "ok" if (not missing_tools and knowledge_status["loaded"]) else "broken",
    }
    if not missing_tools and knowledge_status["loaded"]:
        working.append(
            f"Tool Inventory & Knowledge: all {len(EXPECTED_CORE_UI_AGENT_TOOLS)} core actions verified, "
            f"knowledge v{knowledge_status['version'] or 'unknown'} loaded"
        )
    else:
        if missing_tools:
            not_working.append(f"Missing core UI-agent tools: {', '.join(missing_tools)}")
        if not knowledge_status["loaded"]:
            not_working.append(
                f"App knowledge failed to load: {knowledge_status.get('error') or 'unknown error'}"
            )

    # Step 3: Tool-Call Audit Log (last 10 runs)
    recent_runs: List[Dict[str, Any]] = []
    if include_tool_log:
        run_query = db.query(UiAgentToolRun).filter(
            UiAgentToolRun.role == norm_role,
            UiAgentToolRun.username == norm_user,
        )
        if sid is not None:
            run_query = run_query.filter(UiAgentToolRun.session_id == sid)
        runs = run_query.order_by(UiAgentToolRun.created_at.desc()).limit(10).all()
        for r in runs:
            recent_runs.append(
                {
                    "tool_name": r.tool_name,
                    "status": r.status,
                    "duration_ms": r.duration_ms,
                    "error_code": r.error_code,
                    "error_message": r.error_message,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
            )
    step_3 = {
        "included": bool(include_tool_log),
        "count": len(recent_runs),
        "last_server_tool_runs": recent_runs,
    }
    working.append(f"Tool Audit Log: {len(recent_runs)} recent runs recorded")

    # Step 4: UI & Voice Client State (latest snapshot + live page_state)
    snap_row = None
    if sid is not None:
        snap_row = (
            db.query(UiAgentClientSnapshot)
            .filter(
                UiAgentClientSnapshot.role == norm_role,
                UiAgentClientSnapshot.username == norm_user,
                UiAgentClientSnapshot.session_id == sid,
            )
            .order_by(UiAgentClientSnapshot.updated_at.desc())
            .first()
        )
    if snap_row is None:
        snap_row = (
            db.query(UiAgentClientSnapshot)
            .filter(
                UiAgentClientSnapshot.role == norm_role,
                UiAgentClientSnapshot.username == norm_user,
            )
            .order_by(UiAgentClientSnapshot.updated_at.desc())
            .first()
        )

    snap = _parse_snapshot_json(snap_row.snapshot_json if snap_row is not None else None)
    live_ps = page_state if isinstance(page_state, dict) else {}
    live_elements = live_ps.get("elements")
    visible_element_count: Optional[int] = None
    if isinstance(live_elements, list):
        visible_element_count = len(live_elements)
    else:
        raw_count = snap.get("visible_element_count")
        if isinstance(raw_count, int) and not isinstance(raw_count, bool) and raw_count >= 0:
            visible_element_count = raw_count
    if visible_element_count is None:
        not_working.append(
            "Client snapshot is missing visible_element_count (DOM scan count was never reported)"
        )
    current_route = (
        str(live_ps.get("path") or "").strip()
        or str(snap.get("route") or snap.get("current_route") or snap.get("path") or "").strip()
        or "/assistant"
    )
    last_client_error = snap.get("last_client_error") or snap.get("error") or None
    step_4 = {
        "current_route": current_route,
        "voice_state": str(snap.get("voice_state") or "unknown"),
        "webrtc_ice_state": str(snap.get("webrtc_ice_state") or "unknown"),
        "wake_word_enabled": bool(snap.get("wake_word_enabled", False)),
        "wake_word_listening": bool(snap.get("wake_word_listening", False)),
        "active_tour": bool(snap.get("active_tour", False)),
        "visible_element_count": visible_element_count,
        "last_client_error": last_client_error,
        "snapshot_updated_at": (
            snap_row.updated_at.isoformat() if snap_row is not None and snap_row.updated_at else None
        ),
    }
    if last_client_error and not is_benign_runtime_error(None, str(last_client_error)):
        not_working.append(f"Client runtime reported error: {str(last_client_error)[:140]}")
    elif visible_element_count is not None:
        working.append(
            f"UI & Voice State: route {current_route}, voice {step_4['voice_state']}, "
            f"{visible_element_count} visible elements"
        )

    # Step 5: Navigation Scope Validation
    allowed_routes = _extract_allowed_routes_for_role(norm_role, knowledge_data)
    route_allowed = _is_route_allowed(current_route, allowed_routes)
    step_5 = {
        "current_route": current_route,
        "route_allowed": route_allowed,
        "allowed_routes": allowed_routes,
    }
    if route_allowed:
        working.append(f"Navigation Scope: route {current_route} allowed for {norm_role}")
    else:
        not_working.append(f"Route outside {norm_role} scope: {current_route}")

    # Step 6: Memory, Assistant Thread & Scheduled Tasks
    thread_scope = resolve_thread_scope(norm_user, is_test_user=bool(is_test_user))
    active_memories_count = (
        db.query(RachelMemory)
        .filter(
            RachelMemory.username == norm_user,
            RachelMemory.active.is_(True),
        )
        .count()
    )
    meta_rows = db.query(AppointmentAssistantMessage.metadata_json).all()
    thread_messages_count = sum(
        1 for (meta_json,) in meta_rows if message_matches_thread_scope(meta_json, thread_scope)
    )
    pending_tasks_count = (
        db.query(ScheduledAssistantTask)
        .filter(ScheduledAssistantTask.status == "pending")
        .count()
    )
    step_6 = {
        "active_memories_count": active_memories_count,
        "thread_messages_count": thread_messages_count,
        "thread_scope": thread_scope,
        "pending_scheduled_tasks_count": pending_tasks_count,
    }
    working.append(
        f"Memory & Thread: {active_memories_count} active memories, "
        f"{thread_messages_count} scoped messages, {pending_tasks_count} pending scheduled tasks"
    )

    # Step 7: Recent Non-Benign Errors (last 1h, capped at 5) & Concurrency
    err_cutoff = now_utc - timedelta(hours=1)
    error_rows = (
        db.query(UiAgentToolRun)
        .filter(
            UiAgentToolRun.role == norm_role,
            UiAgentToolRun.username == norm_user,
            UiAgentToolRun.status == "error",
            UiAgentToolRun.created_at >= err_cutoff,
        )
        .order_by(UiAgentToolRun.created_at.desc())
        .all()
    )
    recent_errors: List[Dict[str, Any]] = []
    for er in error_rows:
        if is_benign_runtime_error(er.error_code, er.error_message):
            continue
        recent_errors.append(
            {
                "tool_name": er.tool_name,
                "error_code": er.error_code,
                "error_message": er.error_message,
                "created_at": er.created_at.isoformat() if er.created_at else None,
            }
        )
        if len(recent_errors) >= 5:
            break

    concurrency_limit_exceeded = int(active_session_keys) >= int(max_sessions)
    step_7 = {
        "recent_errors": recent_errors,
        "recent_error_count": len(recent_errors),
        "active_sessions": int(active_session_keys),
        "max_sessions": int(max_sessions),
        "concurrency_limit_exceeded": concurrency_limit_exceeded,
    }
    if concurrency_limit_exceeded:
        not_working.append(
            f"Session concurrency limit reached ({active_session_keys}/{max_sessions})"
        )
    elif recent_errors:
        not_working.append(f"{len(recent_errors)} recent non-benign tool/runtime error(s) in the last hour")
    else:
        working.append("Errors & Concurrency: zero recent non-benign errors, session capacity nominal")

    # Step 8: Caller Permissions & Operational Access
    has_operational_access = (norm_role == "admin") or ai_enabled
    step_8 = {
        "role": norm_role,
        "username": norm_user,
        "is_test_user": bool(is_test_user),
        "can_logout": bool(can_logout),
        "user_assistant_ai_enabled": ai_enabled,
        "has_operational_access": has_operational_access,
    }
    if has_operational_access:
        working.append(f"Permissions: {norm_role} ({norm_user}) has active operational access")
    else:
        not_working.append("User Assistant AI is currently disabled by Admin")

    # Verdict Calculation
    if missing_tools or (not knowledge_status["loaded"]) or concurrency_limit_exceeded:
        verdict = "Broken"
        summary = (
            "Critical diagnostic failure: required UI-agent tools, app knowledge, "
            "or session capacity is unavailable."
        )
        next_step = "Inspect the failed checks in the runbook details and resolve the critical error before retrying."
    elif not_working:
        verdict = "Degraded"
        summary = (
            f"System operational with {len(not_working)} degraded check(s): "
            f"{', '.join(not_working[:2])}."
        )
        next_step = "Review the degraded checks listed above and re-run diagnostics after addressing them."
    else:
        verdict = "Working"
        summary = "All 8 system diagnostic checks passed. Voice, reasoning agent, memory, and permissions are nominal."
        next_step = "System healthy. No remediation required."

    return {
        "verdict": verdict,
        "summary": summary,
        "working": working,
        "not_working": not_working if not_working else ["None"],
        "cannot_do": CANNOT_DO_BOUNDARY,
        "next_step": next_step,
        "details": {
            "step_1_session": step_1,
            "step_2_tool_inventory": step_2,
            "step_3_tool_log": step_3,
            "step_4_ui_state": step_4,
            "step_5_navigation": step_5,
            "step_6_memory_and_thread": step_6,
            "step_7_errors_concurrency": step_7,
            "step_8_permissions": step_8,
        },
    }


def format_diagnostic_report_markdown(report: Dict[str, Any]) -> str:
    """Format a run_diagnostic_report() result as a crisp Markdown report for the Assistant thread."""
    verdict = str(report.get("verdict") or "Unknown")
    summary = str(report.get("summary") or "")
    working = report.get("working") or []
    not_working = report.get("not_working") or ["None"]
    cannot_do = str(report.get("cannot_do") or CANNOT_DO_BOUNDARY)
    next_step = str(report.get("next_step") or "")
    details = report.get("details") or {}

    working_md = (
        "\n".join(f"- {item}" for item in working)
        if isinstance(working, list) and working
        else f"- {working}" if working else "- None"
    )
    not_working_md = (
        "\n".join(f"- {item}" for item in not_working)
        if isinstance(not_working, list) and not_working
        else f"- {not_working}" if not_working else "- None"
    )
    details_json = json.dumps(details, indent=2, default=str)

    return (
        "### System Diagnostic Report\n"
        f"**Verdict**: {verdict} — {summary}\n\n"
        "#### Working\n"
        f"{working_md}\n\n"
        "#### Not working\n"
        f"{not_working_md}\n\n"
        "#### Operating Boundaries\n"
        f"- {cannot_do}\n\n"
        "#### Next step\n"
        f"{next_step}\n\n"
        "<details>\n"
        "<summary>Full 8-Step Runbook Details</summary>\n\n"
        "```json\n"
        f"{details_json}\n"
        "```\n"
        "</details>"
    )


def _strip_voice_unsafe_tokens(text: str) -> str:
    """Remove URLs, file paths, slashes, and bullet markers for clean spoken summaries."""
    cleaned = re.sub(r"https?://\S+", "", text or "")
    cleaned = re.sub(r"\b[\w.-]+\.(?:json|py|ts|tsx|js|md)\b", "app configuration", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.replace("/", " ").replace("\\", " ")
    cleaned = re.sub(r"(?m)^\s*[-*•]\s*", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned


def format_diagnostic_voice_summary(report: Dict[str, Any]) -> str:
    """Return a crisp 2-3 sentence voice-safe executive summary (zero URLs, paths, slashes, or bullets)."""
    if report.get("throttled"):
        return (
            "The diagnostic report ran within the last fifteen seconds, so I am reusing the latest status. "
            "Check the Assistant chat thread for the full eight-step rundown."
        )

    verdict = str(report.get("verdict") or "Unknown").strip()
    not_working_raw = report.get("not_working") or []
    issues = [
        _strip_voice_unsafe_tokens(str(item))
        for item in (not_working_raw if isinstance(not_working_raw, list) else [not_working_raw])
        if str(item).strip() and str(item).strip().lower() != "none"
    ]

    if verdict == "Working":
        return (
            "Diagnostic verdict is Working. "
            "All eight checks passed, including voice configuration, tool inventory, memory, and permissions. "
            "The full report has been saved to the Assistant chat thread."
        )

    if verdict == "Broken":
        top_issue = issues[0] if issues else "a critical subsystem check failed"
        return (
            f"Diagnostic verdict is Broken because {top_issue}. "
            "I saved the complete eight-step report to the Assistant chat thread so you can inspect the failure details."
        )

    top_issue = issues[0] if issues else "one or more non-critical checks reported warnings"
    return (
        f"Diagnostic verdict is Degraded because {top_issue}. "
        "Core systems are still running, and the complete eight-step report is saved in the Assistant chat thread."
    )


def persist_diagnostic_report_to_thread(
    db: Session,
    *,
    report: Dict[str, Any],
    thread_scope: Optional[str],
    source: str = "diagnostic",
) -> bool:
    """Persist the formatted Markdown diagnostic report to AppointmentAssistantMessage with 30s dedupe."""
    if report.get("throttled") or "verdict" not in report:
        return False

    cutoff = datetime.utcnow() - timedelta(seconds=DIAGNOSTIC_THREAD_DEDUPE_SECONDS)
    recent_rows = (
        db.query(AppointmentAssistantMessage)
        .filter(
            AppointmentAssistantMessage.sender == "assistant",
            AppointmentAssistantMessage.created_at >= cutoff,
        )
        .order_by(AppointmentAssistantMessage.created_at.desc())
        .limit(10)
        .all()
    )
    for msg in recent_rows:
        if not message_matches_thread_scope(msg.metadata_json, thread_scope):
            continue
        if "### System Diagnostic Report" in (msg.text or ""):
            return False

    markdown_body = format_diagnostic_report_markdown(report)
    meta: Dict[str, Any] = {
        "source": source,
        "kind": "diagnostic_report",
        "verdict": str(report.get("verdict") or "Unknown"),
    }
    if thread_scope:
        meta["threadScope"] = thread_scope

    post_assistant_message(
        db,
        sender="assistant",
        text_body=markdown_body,
        metadata=meta,
        requires_alert=False,
    )
    db.commit()
    return True


__all__ = [
    "EXPECTED_CORE_UI_AGENT_TOOLS",
    "REGISTERED_UI_AGENT_TOOLS",
    "DIAGNOSTIC_COOLDOWN_SECONDS",
    "DIAGNOSTIC_THREAD_DEDUPE_SECONDS",
    "CANNOT_DO_BOUNDARY",
    "is_benign_runtime_error",
    "get_diagnostic_mode",
    "set_diagnostic_mode",
    "record_tool_run",
    "save_client_snapshot",
    "run_diagnostic_report",
    "format_diagnostic_report_markdown",
    "format_diagnostic_voice_summary",
    "persist_diagnostic_report_to_thread",
]
