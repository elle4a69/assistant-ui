"""User App configuration, PII phone scrubbing, password hashing, and pool-safe SSE ledger."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

try:
    from backend.core.config import (
        ANDROID_APK_SHA256,
        ANDROID_APK_URL,
        ANDROID_LATEST_VERSION_CODE,
        ANDROID_LATEST_VERSION_NAME,
        ANDROID_UPDATE_MANIFEST_URL,
        AUTH_PASSWORD,
        AUTH_USERNAME,
        BASE_DIR,
        DATA_DIR,
        USER_APP_CONFIG_PATH,
    )
    from backend.core.constants import DAY_NAMES
    from backend.core.database import db_session
    from backend.core.state import (
        USER_EVENT_WAKEUP,
        _test_user_sse_waiters,
        _user_config_lock,
        _user_sse_lock,
        _user_sse_waiters,
    )
    from backend.models.domain import (
        ArrivalCallSession,
        ArrivalSession,
        CalendarEvent,
        UserAppDiagnosticEvent,
        UserAppEvent,
        UserNotificationTestRun,
    )
    from backend.services.media_asset_service import get_quick_reply_image_state
except ImportError:
    from core.config import (
        ANDROID_APK_SHA256,
        ANDROID_APK_URL,
        ANDROID_LATEST_VERSION_CODE,
        ANDROID_LATEST_VERSION_NAME,
        ANDROID_UPDATE_MANIFEST_URL,
        AUTH_PASSWORD,
        AUTH_USERNAME,
        BASE_DIR,
        DATA_DIR,
        USER_APP_CONFIG_PATH,
    )
    from core.constants import DAY_NAMES
    from core.database import db_session
    from core.state import (
        USER_EVENT_WAKEUP,
        _test_user_sse_waiters,
        _user_config_lock,
        _user_sse_lock,
        _user_sse_waiters,
    )
    from models.domain import (
        ArrivalCallSession,
        ArrivalSession,
        CalendarEvent,
        UserAppDiagnosticEvent,
        UserAppEvent,
        UserNotificationTestRun,
    )
    from services.media_asset_service import get_quick_reply_image_state

logger = logging.getLogger(__name__)

USER_EVENT_RETENTION_DAYS = 7
USER_SESSION_HISTORY_LIMIT = 250
USER_LOGIN_HISTORY_MAX = USER_SESSION_HISTORY_LIMIT
SSE_BLIP_COLLAPSE_SECONDS = 15.0
VALID_USER_SESSION_EVENTS = frozenset({
    "login",
    "logout",
    "online",
    "offline",
    "crash",
    "app_exit",
    "js_error",
})
VALID_USER_DIAGNOSTIC_EVENT_TYPES = frozenset({
    "android_crash",
    "android_exit_reason",
    "android_task_removed",
    "webview_error",
    "webview_unhandled_rejection",
    "login",
    "logout",
    "offline",
})
USER_DIAGNOSTIC_AUTH_EVENTS = frozenset({"login", "logout", "offline"})
USER_DIAGNOSTIC_CRASH_EVENTS = frozenset({
    "android_crash",
    "android_exit_reason",
    "android_task_removed",
    "webview_error",
    "webview_unhandled_rejection",
})
SSE_KEEPALIVE_INTERVAL_SECONDS = 15.0
SSE_POLL_FALLBACK_SECONDS = 2.0
CALL_RING_TIMEOUT_SECONDS = 60
BOOKING_END_ALARM_GRACE_MINUTES = 15

AUDIBLE_USER_ALERT_EVENT_TYPES = frozenset({
    "new_booking",
    "booking_rescheduled",
    "customer_arrival",
    "customer_arrival_deferred",
    "arrival_message",
    "appointment_assistant_alert",
    "incoming_call",
})

EXEMPT_USER_ALERT_EVENT_TYPES = frozenset({
    "booking_end_warning",
    "admin_manual_alarm",
    "alert_silenced",
    "config_updated",
    "calendar_refresh",
    "call_ended",
    "call_updated",
})

ANDROID_MANIFEST_POSITIVE_TTL_SECONDS = 300.0
ANDROID_MANIFEST_NEGATIVE_TTL_SECONDS = 60.0
ANDROID_MANIFEST_FETCH_TIMEOUT_SECONDS = 3.0
_ANDROID_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")

_android_manifest_lock = threading.Lock()
_android_manifest_cache: Dict[str, Any] = {
    "url": None,
    "expires_at": 0.0,
    "data": None,
}

DEFAULT_STUN_URLS: List[str] = [
    "stun:stun.l.google.com:19302",
    "stun:stun.cloudflare.com:3478",
]

DEFAULT_VOICE_TRIGGER_PHRASE = "emergency"
DEFAULT_VOICE_TRIGGER_MESSAGE_1 = "Tori, your current location and request for assistance has been sent to Police."
DEFAULT_VOICE_TRIGGER_MESSAGE_2 = "Monitoring continues. Help is on the way Tori."

DEFAULT_ARRIVAL_QUICK_REPLIES: List[Dict[str, Any]] = [
    {"slot": 0, "label": "5min", "message": "Give me 5 mins, won't be long!"},
    {"slot": 1, "label": "10min", "message": "Give me 10 mins, won't be long!"},
    {"slot": 2, "label": "15min", "message": "Running 15 mins behind, thanks for waiting!"},
    {"slot": 3, "label": "I'm ready", "message": "I'm ready for you now, come on up!"},
    {"slot": 4, "label": "Door", "message": "Come to the front door and head inside."},
    {"slot": 5, "label": "Call me", "message": "All set, tap Call or message me when you're at the door."},
]

# Non-phone tokens preserved before phone scrubbing (UUIDs, ISO dates/datetimes, arrival shortlinks)
_PRESERVE_TOKEN_RE = re.compile(
    r"(?:"
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
    r"|\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?\b"
    r"|/[ac]/[0-9A-Za-z]{6,17}\b"
    r")"
)

# Phone patterns: E.164 (+...), 00-prefixed intl, AU 61..., AU 02/03/04/07/08..., and 8-15 digit phone sequences
_PHONE_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9_])\+[1-9](?:[\s().-]*\d){6,14}(?![A-Za-z0-9_])"),
    re.compile(r"(?<![A-Za-z0-9_])00[1-9](?:[\s().-]*\d){6,14}(?![A-Za-z0-9_])"),
    re.compile(r"(?<![A-Za-z0-9_])61[\s().-]*0?[23478](?:[\s().-]*\d){8}(?![A-Za-z0-9_])"),
    re.compile(r"(?<![A-Za-z0-9_])\(?0[23478]\)?(?:[\s().-]*\d){8}(?![A-Za-z0-9_])"),
    re.compile(r"(?<![A-Za-z0-9+/=_-])(?:\(\d{2,4}\)[\s.-]*)?\d(?:[\s.-]?\d){7,14}(?![A-Za-z0-9+/=_-])"),
)

_FORBIDDEN_USER_KEYS = frozenset({
    "customerPhone",
    "customer_phone",
    "notes",
    "threadId",
    "thread_id",
    "smsAccountKey",
    "sms_account_key",
})


def _dyn(name: str, fallback: Any = None) -> Any:
    import sys
    for mod_name in ("backend.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return fallback


def _resolve_user_config_path() -> str:
    import sys
    for mod_name in ("main", "backend.main"):
        mod = sys.modules.get(mod_name)
        if mod is not None:
            if hasattr(mod, "USER_APP_CONFIG_PATH"):
                val = getattr(mod, "USER_APP_CONFIG_PATH")
                if str(val) != str(USER_APP_CONFIG_PATH):
                    return str(val)
            if hasattr(mod, "EMPLOYEE_APP_CONFIG_PATH"):
                val = getattr(mod, "EMPLOYEE_APP_CONFIG_PATH")
                if str(val) != str(os.path.join(DATA_DIR, "employee_app_config.json")):
                    return str(val)
            if hasattr(mod, "DATA_DIR"):
                data_dir = getattr(mod, "DATA_DIR")
                if str(data_dir) != str(DATA_DIR):
                    return os.path.join(str(data_dir), "user_app_config.json")
    return USER_APP_CONFIG_PATH


def redact_phone_numbers(text: Optional[str]) -> str:
    """Scrub Australian, E.164, and international phone patterns from text."""
    if not text:
        return ""
    raw = str(text)
    preserved: List[str] = []

    def _keep(match: re.Match[str]) -> str:
        idx = len(preserved)
        preserved.append(match.group(0))
        return f"\x00KEEP{idx}\x00"

    masked = _PRESERVE_TOKEN_RE.sub(_keep, raw)
    for pattern in _PHONE_PATTERNS:
        masked = pattern.sub("[redacted-phone]", masked)

    for idx, token in enumerate(preserved):
        masked = masked.replace(f"\x00KEEP{idx}\x00", token)
    return masked


def sanitize_user_payload(value: Any) -> Any:
    """Recursively strip forbidden PII keys and scrub phone numbers from all strings."""
    if isinstance(value, str):
        return redact_phone_numbers(value)
    if isinstance(value, list):
        return [sanitize_user_payload(item) for item in value]
    if isinstance(value, tuple):
        return [sanitize_user_payload(item) for item in value]
    if isinstance(value, dict):
        cleaned: Dict[str, Any] = {}
        for k, v in value.items():
            if str(k) in _FORBIDDEN_USER_KEYS:
                continue
            cleaned[str(k)] = sanitize_user_payload(v)
        return cleaned
    return value


def hash_user_password(password: str, iterations: int = 260_000) -> str:
    """Create a salted PBKDF2-HMAC-SHA256 password hash."""
    salt_bytes = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_bytes,
        iterations,
    )
    return f"pbkdf2_sha256${iterations}${salt_bytes.hex()}${digest.hex()}"


def verify_user_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification of a PBKDF2-HMAC-SHA256 password hash."""
    if not password or not stored_hash:
        return False
    try:
        scheme, iter_text, salt_hex, expected_hex = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_text)
        if iterations < 10_000 or iterations > 2_000_000:
            return False
        salt_bytes = bytes.fromhex(salt_hex)
        computed_hex = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt_bytes,
            iterations,
        ).hex()
        return hmac.compare_digest(computed_hex, expected_hex)
    except (ValueError, TypeError):
        return False


def _env_turn_urls() -> List[str]:
    raw = os.getenv("WEBRTC_TURN_URLS", "").strip() or os.getenv("WEBRTC_TURN_URL", "").strip()
    if not raw:
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


def _default_user_config() -> Dict[str, Any]:
    force_relay_env = os.getenv("WEBRTC_FORCE_RELAY", "").strip().lower() in {"1", "true", "yes", "on"}
    return {
        "userEnabled": False,
        "userUsername": "user",
        "userPasswordHash": "",
        "authEpoch": 1,
        "arrivalWindowBeforeMinutes": 30,
        "arrivalWindowAfterMinutes": 30,
        "clientManageCutoffMinutes": 0,
        "arrivalTriggerSmsNumbers": [],
        "arrivalTriggerSmsKeywords": [],
        "newBookingChimeCount": 2,
        "notifyOnlyDuringScheduledHours": True,
        "audioNotifyBeforeShiftMinutes": 30,
        "muteAudioDuringActiveBooking": True,
        "voiceCallEnabled": True,
        "arrivalChatEnabled": True,
        "allowCallBeforeCheckin": False,
        "requireCheckinForChatAndCall": True,
        "webrtcStunUrls": list(DEFAULT_STUN_URLS),
        "webrtcTurnUrls": _env_turn_urls(),
        "webrtcTurnUsername": os.getenv("WEBRTC_TURN_USERNAME", "").strip(),
        "webrtcTurnPassword": os.getenv("WEBRTC_TURN_PASSWORD", "").strip(),
        "webrtcForceRelay": force_relay_env,
        "arrivalAddress": "",
        "arrivalParkingInstructions": "",
        "arrivalGoogleMapsUrl": "",
        "arrivalWelcomeMessage": "You'll receive instructions to find my apartment. I'll send instructions here, so don't close this window.",
        "arrivalQuickReplies": [dict(item) for item in DEFAULT_ARRIVAL_QUICK_REPLIES],
        "voiceTriggerEnabled": False,
        "voiceTriggerPhrase": DEFAULT_VOICE_TRIGGER_PHRASE,
        "voiceTriggerMessage1": DEFAULT_VOICE_TRIGGER_MESSAGE_1,
        "voiceTriggerMessage2": DEFAULT_VOICE_TRIGGER_MESSAGE_2,
        "appointmentWorkflowEnabled": False,
        "userAssistantAiEnabled": True,
        "appointmentGraceMinutes": 5,
        "appointmentFollowupIntervalMinutes": 10,
        "appointmentMaxFollowups": 2,
        "appointmentNoShowThresholdMinutes": 25,
        "appointmentIgnoreBufferOnLateReschedule": True,
        "appointmentAutoRescheduleEnabled": True,
        "appointmentEscalateOnConflict": True,
        "lastUserLoginAt": None,
        "lastUserLoginDevice": None,
        "lastUserLogoutAt": None,
        "userLoginHistory": [],
        "configVersion": 1,
    }


def _validate_voice_trigger_settings(
    enabled: Any,
    phrase: Any,
    message1: Any,
    message2: Any,
) -> Tuple[bool, str, str, str]:
    """Validate and normalize voice-activated deterrence alert settings."""
    enabled_bool = bool(enabled)
    clean_phrase = str(phrase if phrase is not None else "").strip()
    clean_msg1 = str(message1 if message1 is not None else "").strip()
    clean_msg2 = str(message2 if message2 is not None else "").strip()

    if enabled_bool:
        if len(clean_phrase) < 3 or len(clean_phrase) > 100:
            raise ValueError("voiceTriggerPhrase must be between 3 and 100 characters when voice trigger is enabled.")
    else:
        if not clean_phrase:
            clean_phrase = DEFAULT_VOICE_TRIGGER_PHRASE
        elif len(clean_phrase) > 100:
            raise ValueError("voiceTriggerPhrase must be 100 characters or fewer.")

    if not clean_msg1 or len(clean_msg1) > 300:
        raise ValueError("voiceTriggerMessage1 must be between 1 and 300 characters.")
    if not clean_msg2 or len(clean_msg2) > 300:
        raise ValueError("voiceTriggerMessage2 must be between 1 and 300 characters.")

    return enabled_bool, clean_phrase, clean_msg1, clean_msg2


def _normalize_arrival_quick_replies(raw: Any) -> List[Dict[str, Any]]:
    """Normalize arrivalQuickReplies to 6 canonical slots, falling back per-slot on corrupt entries."""
    slots: Dict[int, Dict[str, Any]] = {
        item["slot"]: dict(item) for item in DEFAULT_ARRIVAL_QUICK_REPLIES
    }
    if isinstance(raw, list):
        for idx, entry in enumerate(raw):
            if not isinstance(entry, dict):
                continue
            raw_slot = entry.get("slot", idx)
            if isinstance(raw_slot, bool) or not isinstance(raw_slot, int) or not (0 <= raw_slot < 6):
                continue
            raw_label = entry.get("label")
            raw_message = entry.get("message")
            if not isinstance(raw_label, str) or not isinstance(raw_message, str):
                continue
            label = raw_label.strip()
            message = raw_message.strip()
            if not label or len(label) > 20 or not message or len(message) > 2000:
                continue
            slots[raw_slot] = {"slot": raw_slot, "label": label, "message": message}
    result: List[Dict[str, Any]] = []
    for i in range(6):
        item = dict(slots[i])
        state = get_quick_reply_image_state(i)
        if state.get("hasImage") and state.get("url"):
            item["imageUrl"] = state["url"]
        result.append(item)
    return result


def _clean_string_list(values: Any, *, max_items: int = 50) -> List[str]:
    if not isinstance(values, list):
        return []
    seen: Dict[str, None] = {}
    for item in values:
        text = str(item or "").strip()
        if text and text not in seen:
            seen[text] = None
            if len(seen) >= max_items:
                break
    return list(seen.keys())


def load_user_app_config() -> Dict[str, Any]:
    """Load user app, arrival window, and WebRTC configuration with safe defaults."""
    cfg = _default_user_config()
    path = _resolve_user_config_path()
    config_dir = os.path.dirname(path)
    legacy_config_path = os.path.join(config_dir, "employee_app_config.json")
    oldest_legacy_path = os.path.join(config_dir, "employee_app.json")
    migrating_from_legacy = False
    if os.path.exists(path):
        read_path = path
    elif os.path.exists(legacy_config_path):
        read_path = legacy_config_path
        migrating_from_legacy = True
    elif os.path.exists(oldest_legacy_path):
        read_path = oldest_legacy_path
        migrating_from_legacy = True
    else:
        read_path = ""
    if read_path:
        try:
            with open(read_path, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
            if isinstance(saved, dict):
                if "userEnabled" not in saved and "employeeEnabled" in saved:
                    saved["userEnabled"] = saved["employeeEnabled"]
                if "userUsername" not in saved and "employeeUsername" in saved:
                    saved["userUsername"] = saved["employeeUsername"]
                if "userPasswordHash" not in saved and "employeePasswordHash" in saved:
                    saved["userPasswordHash"] = saved["employeePasswordHash"]
                saved.pop("employeeEnabled", None)
                saved.pop("employeeUsername", None)
                saved.pop("employeePasswordHash", None)
                cfg.update(saved)
        except Exception as exc:
            logger.warning("Could not read user app config (%s): %s", read_path, type(exc).__name__)

    cfg["userUsername"] = str(cfg.get("userUsername") or "user").strip() or "user"
    cfg["userPasswordHash"] = str(cfg.get("userPasswordHash") or "").strip()
    cfg["userEnabled"] = bool(cfg.get("userEnabled", False) and cfg["userPasswordHash"])
    cfg["authEpoch"] = max(1, int(cfg.get("authEpoch") or 1))
    cfg["arrivalWindowBeforeMinutes"] = max(0, min(240, int(cfg.get("arrivalWindowBeforeMinutes", 30))))
    cfg["arrivalWindowAfterMinutes"] = max(0, min(240, int(cfg.get("arrivalWindowAfterMinutes", 30))))
    cfg["clientManageCutoffMinutes"] = max(0, min(1440, int(cfg.get("clientManageCutoffMinutes", 0))))
    cfg["arrivalTriggerSmsNumbers"] = _clean_string_list(cfg.get("arrivalTriggerSmsNumbers"))
    cfg["arrivalTriggerSmsKeywords"] = _clean_string_list(cfg.get("arrivalTriggerSmsKeywords"))
    cfg["newBookingChimeCount"] = max(1, min(10, int(cfg.get("newBookingChimeCount", 2))))
    cfg["notifyOnlyDuringScheduledHours"] = bool(
        True
        if cfg.get("notifyOnlyDuringScheduledHours") is None
        else cfg.get("notifyOnlyDuringScheduledHours")
    )
    cfg["audioNotifyBeforeShiftMinutes"] = max(
        0,
        min(
            240,
            int(cfg["audioNotifyBeforeShiftMinutes"])
            if cfg.get("audioNotifyBeforeShiftMinutes") is not None
            else 30,
        ),
    )
    cfg["muteAudioDuringActiveBooking"] = bool(
        True
        if cfg.get("muteAudioDuringActiveBooking") is None
        else cfg.get("muteAudioDuringActiveBooking")
    )
    cfg["voiceCallEnabled"] = bool(cfg.get("voiceCallEnabled", True))
    cfg["arrivalChatEnabled"] = bool(cfg.get("arrivalChatEnabled", True))
    cfg["allowCallBeforeCheckin"] = False
    cfg["requireCheckinForChatAndCall"] = True
    cfg["webrtcStunUrls"] = _clean_string_list(cfg.get("webrtcStunUrls", DEFAULT_STUN_URLS), max_items=20)
    cfg["webrtcTurnUrls"] = _clean_string_list(cfg.get("webrtcTurnUrls", []), max_items=20)
    cfg["webrtcTurnUsername"] = str(cfg.get("webrtcTurnUsername") or "").strip()
    cfg["webrtcTurnPassword"] = str(cfg.get("webrtcTurnPassword") or "").strip()
    cfg["webrtcForceRelay"] = bool(cfg.get("webrtcForceRelay", False))
    cfg["arrivalAddress"] = str(cfg.get("arrivalAddress") or "").strip()[:500]
    cfg["arrivalParkingInstructions"] = str(cfg.get("arrivalParkingInstructions") or "").strip()[:2000]
    raw_maps_url = str(cfg.get("arrivalGoogleMapsUrl") or "").strip()[:2000]
    if raw_maps_url:
        parsed_maps = urlparse(raw_maps_url)
        if parsed_maps.scheme not in ("http", "https") or not parsed_maps.netloc:
            raw_maps_url = ""
    cfg["arrivalGoogleMapsUrl"] = raw_maps_url
    raw_welcome = cfg.get("arrivalWelcomeMessage")
    if raw_welcome is None:
        cfg["arrivalWelcomeMessage"] = _default_user_config()["arrivalWelcomeMessage"]
    else:
        cfg["arrivalWelcomeMessage"] = str(raw_welcome).strip()[:1000]
    cfg["arrivalQuickReplies"] = _normalize_arrival_quick_replies(cfg.get("arrivalQuickReplies"))
    cfg["voiceTriggerEnabled"] = bool(cfg.get("voiceTriggerEnabled", False))
    raw_vt_phrase = str(cfg.get("voiceTriggerPhrase") or "").strip()[:100]
    cfg["voiceTriggerPhrase"] = raw_vt_phrase if len(raw_vt_phrase) >= 3 else DEFAULT_VOICE_TRIGGER_PHRASE
    raw_vt_msg1 = str(cfg.get("voiceTriggerMessage1") or "").strip()[:300]
    cfg["voiceTriggerMessage1"] = raw_vt_msg1 or DEFAULT_VOICE_TRIGGER_MESSAGE_1
    raw_vt_msg2 = str(cfg.get("voiceTriggerMessage2") or "").strip()[:300]
    cfg["voiceTriggerMessage2"] = raw_vt_msg2 or DEFAULT_VOICE_TRIGGER_MESSAGE_2
    cfg["appointmentWorkflowEnabled"] = bool(cfg.get("appointmentWorkflowEnabled", False))
    cfg["userAssistantAiEnabled"] = bool(
        True
        if cfg.get("userAssistantAiEnabled") is None
        else cfg.get("userAssistantAiEnabled")
    )
    cfg["appointmentGraceMinutes"] = max(
        1, min(60, int(cfg["appointmentGraceMinutes"]) if cfg.get("appointmentGraceMinutes") is not None else 5)
    )
    cfg["appointmentFollowupIntervalMinutes"] = max(
        2,
        min(
            60,
            int(cfg["appointmentFollowupIntervalMinutes"])
            if cfg.get("appointmentFollowupIntervalMinutes") is not None
            else 10,
        ),
    )
    cfg["appointmentMaxFollowups"] = max(
        1, min(5, int(cfg["appointmentMaxFollowups"]) if cfg.get("appointmentMaxFollowups") is not None else 2)
    )
    cfg["appointmentNoShowThresholdMinutes"] = max(
        5,
        min(
            120,
            int(cfg["appointmentNoShowThresholdMinutes"])
            if cfg.get("appointmentNoShowThresholdMinutes") is not None
            else 25,
        ),
    )
    cfg["appointmentIgnoreBufferOnLateReschedule"] = bool(
        True
        if cfg.get("appointmentIgnoreBufferOnLateReschedule") is None
        else cfg.get("appointmentIgnoreBufferOnLateReschedule")
    )
    cfg["appointmentAutoRescheduleEnabled"] = bool(
        True
        if cfg.get("appointmentAutoRescheduleEnabled") is None
        else cfg.get("appointmentAutoRescheduleEnabled")
    )
    cfg["appointmentEscalateOnConflict"] = bool(
        True
        if cfg.get("appointmentEscalateOnConflict") is None
        else cfg.get("appointmentEscalateOnConflict")
    )
    raw_last_at = cfg.get("lastUserLoginAt")
    cfg["lastUserLoginAt"] = str(raw_last_at).strip()[:100] if raw_last_at else None
    raw_last_dev = cfg.get("lastUserLoginDevice")
    cfg["lastUserLoginDevice"] = str(raw_last_dev).strip()[:120] if raw_last_dev else None
    raw_last_logout_at = cfg.get("lastUserLogoutAt")
    cfg["lastUserLogoutAt"] = str(raw_last_logout_at).strip()[:100] if raw_last_logout_at else None
    raw_history = cfg.get("userLoginHistory")
    normalized_history: List[Dict[str, str]] = []
    if isinstance(raw_history, list):
        for entry in raw_history:
            if not isinstance(entry, dict):
                continue
            at_val = str(entry.get("at") or "").strip()[:100]
            if not at_val:
                continue
            raw_event = str(entry.get("event") or "login").strip().lower()
            event_val = raw_event if raw_event in VALID_USER_SESSION_EVENTS else "login"
            item_dict: Dict[str, str] = {
                "event": event_val,
                "at": at_val,
                "username": str(entry.get("username") or "").strip()[:100],
                "device": str(entry.get("device") or "Unknown device").strip()[:120] or "Unknown device",
            }
            detail_val = str(entry.get("detail") or "").strip()[:300]
            if detail_val:
                item_dict["detail"] = detail_val
            normalized_history.append(item_dict)
            if len(normalized_history) >= USER_SESSION_HISTORY_LIMIT:
                break
    cfg["userLoginHistory"] = normalized_history
    cfg["configVersion"] = max(1, int(cfg.get("configVersion") or 1))
    if migrating_from_legacy and not os.path.exists(path):
        try:
            with _user_config_lock:
                if not os.path.exists(path):
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    tmp_path = f"{path}.{secrets.token_hex(6)}.tmp"
                    with open(tmp_path, "w", encoding="utf-8") as handle:
                        json.dump(cfg, handle, indent=2)
                    os.replace(tmp_path, path)
        except Exception as exc:
            logger.warning("Could not persist migrated user app config (%s): %s", path, type(exc).__name__)
    return cfg


def get_user_connection_count() -> int:
    """Return the number of currently active User App SSE connections."""
    with _user_sse_lock:
        return len(_user_sse_waiters)


def _summarize_user_agent(user_agent: Optional[str]) -> str:
    """Summarize a raw User-Agent header into a concise device label."""
    raw = str(user_agent or "").strip()
    if not raw:
        return "Unknown device"
    ua_lower = raw.lower()
    if "okhttp" in ua_lower or (
        "android" in ua_lower
        and (
            "; wv)" in ua_lower
            or " wv)" in ua_lower
            or "assistant-ui" in ua_lower
            or "capacitor" in ua_lower
            or "cordova" in ua_lower
        )
    ):
        return "Android App"
    if "android" in ua_lower:
        return "Android Browser"
    if any(token in ua_lower for token in ("iphone", "ipad", "ios", "cfnetwork", "darwin")):
        return "iPhone / iOS"
    return raw[:120]


def _parse_session_timestamp(raw: Optional[Any]) -> Optional[datetime]:
    """Parse an ISO session timestamp into an aware Australia/Hobart datetime."""
    if not raw:
        return None
    if isinstance(raw, datetime):
        tz_hobart = ZoneInfo("Australia/Hobart")
        return raw.replace(tzinfo=tz_hobart) if raw.tzinfo is None else raw.astimezone(tz_hobart)
    text = str(raw).strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
        tz_hobart = ZoneInfo("Australia/Hobart")
        return parsed.replace(tzinfo=tz_hobart) if parsed.tzinfo is None else parsed.astimezone(tz_hobart)
    except ValueError:
        return None


def _parse_naive_utc_datetime(raw: Optional[Any]) -> datetime:
    """Parse an ISO timestamp or datetime into naive UTC (defaulting to current UTC)."""
    if isinstance(raw, datetime):
        if raw.tzinfo is not None:
            return raw.astimezone(timezone.utc).replace(tzinfo=None)
        return raw
    if raw:
        text = str(raw).strip()
        if text:
            try:
                if text.endswith("Z"):
                    text = text[:-1] + "+00:00"
                parsed = datetime.fromisoformat(text)
                if parsed.tzinfo is not None:
                    return parsed.astimezone(timezone.utc).replace(tzinfo=None)
                return parsed
            except ValueError:
                pass
    return datetime.utcnow()


def record_user_session_event(
    event: str,
    username: str,
    device: str,
    detail: str = "",
    *,
    at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Record a User App session lifecycle or diagnostic event in capped history, collapsing 0-15s SSE blips."""
    clean_event = str(event or "").strip().lower()
    if clean_event not in VALID_USER_SESSION_EVENTS:
        raise ValueError(f"Unsupported user session event: {event!r}")
    tz_hobart = ZoneInfo("Australia/Hobart")
    if at is not None:
        now_dt = at.replace(tzinfo=tz_hobart) if at.tzinfo is None else at.astimezone(tz_hobart)
    else:
        now_dt = datetime.now(tz_hobart)
    now_iso = now_dt.isoformat()
    clean_device = str(device or "").strip()[:120] or "Unknown device"
    clean_detail = redact_phone_numbers(str(detail or "").strip())[:300]
    with _user_config_lock:
        current = load_user_app_config()
        clean_username = str(username or current.get("userUsername") or "user").strip()[:100] or "user"
        entry: Dict[str, Any] = {
            "event": clean_event,
            "at": now_iso,
            "username": clean_username,
            "device": clean_device,
        }
        if clean_detail:
            entry["detail"] = clean_detail
        history = [dict(item) for item in (current.get("userLoginHistory") or []) if isinstance(item, dict)]

        collapsed_blip = False
        if clean_event == "online" and history:
            top = history[0]
            if (
                str(top.get("event") or "").strip().lower() == "offline"
                and str(top.get("device") or "").strip() == clean_device
            ):
                prev_dt = _parse_session_timestamp(top.get("at"))
                if prev_dt is not None:
                    delta_seconds = (now_dt - prev_dt).total_seconds()
                    if 0.0 <= delta_seconds <= SSE_BLIP_COLLAPSE_SECONDS:
                        history.pop(0)
                        collapsed_blip = True

        if not collapsed_blip:
            history = [entry, *history][:USER_SESSION_HISTORY_LIMIT]

        saved_payload = dict(current)
        if clean_event == "login":
            saved_payload["lastUserLoginAt"] = now_iso
            saved_payload["lastUserLoginDevice"] = clean_device
        elif clean_event == "logout":
            saved_payload["lastUserLogoutAt"] = now_iso
        saved_payload["userLoginHistory"] = history

        path = _resolve_user_config_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp_path = f"{path}.{secrets.token_hex(6)}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(saved_payload, handle, indent=2)
        os.replace(tmp_path, path)

    if collapsed_blip:
        logger.info(
            "Collapsed fleeting SSE offline->online blip: username=%s device=%s",
            clean_username,
            clean_device,
        )
    else:
        logger.info("User session event recorded: event=%s username=%s device=%s", clean_event, clean_username, clean_device)
    return dict(entry)


def serialize_user_diagnostic_event(row: UserAppDiagnosticEvent) -> Dict[str, Any]:
    """Serialize a UserAppDiagnosticEvent ORM row into an API dictionary."""
    return {
        "id": row.id,
        "eventType": row.event_type,
        "severity": row.severity,
        "reason": row.reason,
        "detail": row.detail,
        "username": row.username,
        "device": row.device,
        "appVersion": row.app_version,
        "osVersion": row.os_version,
        "occurredAt": row.occurred_at.isoformat() + "Z" if row.occurred_at else None,
        "createdAt": row.created_at.isoformat() + "Z" if row.created_at else None,
    }


def record_user_diagnostic_event(
    db: Session,
    *,
    event_type: str,
    severity: str = "info",
    reason: Optional[str] = None,
    detail: Optional[str] = None,
    username: Optional[str] = None,
    device: Optional[str] = None,
    app_version: Optional[str] = None,
    os_version: Optional[str] = None,
    occurred_at: Optional[Any] = None,
) -> UserAppDiagnosticEvent:
    """Persist a phone-scrubbed User App diagnostic/crash/auth event to SQLite."""
    clean_type = str(event_type or "").strip().lower()
    if clean_type not in VALID_USER_DIAGNOSTIC_EVENT_TYPES:
        raise ValueError(f"Unsupported diagnostic event_type: {event_type!r}")
    clean_severity = str(severity or "info").strip().lower()
    if clean_severity not in {"info", "warning", "error"}:
        clean_severity = "info"
    clean_reason = redact_phone_numbers(str(reason).strip())[:240] if reason is not None and str(reason).strip() else None
    clean_detail = redact_phone_numbers(str(detail).strip())[:4000] if detail is not None and str(detail).strip() else None
    clean_username = str(username).strip()[:100] if username is not None and str(username).strip() else None
    clean_device = str(device).strip()[:160] if device is not None and str(device).strip() else None
    clean_app_version = str(app_version).strip()[:80] if app_version is not None and str(app_version).strip() else None
    clean_os_version = str(os_version).strip()[:80] if os_version is not None and str(os_version).strip() else None
    resolved_occurred_at = _parse_naive_utc_datetime(occurred_at)

    row = UserAppDiagnosticEvent(
        id=str(uuid.uuid4()),
        event_type=clean_type,
        severity=clean_severity,
        reason=clean_reason,
        detail=clean_detail,
        username=clean_username,
        device=clean_device,
        app_version=clean_app_version,
        os_version=clean_os_version,
        occurred_at=resolved_occurred_at,
        created_at=datetime.utcnow(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_user_diagnostic_events(
    db: Session,
    *,
    limit: int = 100,
    category: str = "all",
) -> Tuple[List[Dict[str, Any]], int]:
    """Return newest-first persisted User App diagnostic events with optional category filtering."""
    clamped_limit = max(1, min(250, int(limit)))
    clean_cat = str(category or "all").strip().lower()
    query = db.query(UserAppDiagnosticEvent)
    if clean_cat == "auth":
        query = query.filter(UserAppDiagnosticEvent.event_type.in_(USER_DIAGNOSTIC_AUTH_EVENTS))
    elif clean_cat == "crashes":
        query = query.filter(UserAppDiagnosticEvent.event_type.in_(USER_DIAGNOSTIC_CRASH_EVENTS))
    total = int(query.count())
    rows = (
        query.order_by(
            UserAppDiagnosticEvent.occurred_at.desc(),
            UserAppDiagnosticEvent.created_at.desc(),
        )
        .limit(clamped_limit)
        .all()
    )
    return [serialize_user_diagnostic_event(row) for row in rows], total


def build_auth_device_label(
    user_agent: Optional[str] = None,
    *,
    device: Optional[str] = None,
    install_id: Optional[str] = None,
) -> str:
    """Build a concise device label combining explicit metadata and stable install ID."""
    base = str(device or "").strip()[:160] or _summarize_user_agent(user_agent)
    clean_install_id = str(install_id or "").strip()[:40]
    if clean_install_id and clean_install_id not in base:
        return f"{base} · {clean_install_id}"[:160]
    return base[:160]


def _mirror_auth_diagnostic_event(
    event_type: str,
    username: str,
    device: str,
    occurred_at_iso: Optional[str] = None,
    *,
    app_version: Optional[str] = None,
    os_version: Optional[str] = None,
    detail: Optional[str] = None,
) -> None:
    """Mirror login/logout transitions into user_app_diagnostic_events for a unified Admin timeline."""
    try:
        with db_session() as db:
            record_user_diagnostic_event(
                db,
                event_type=event_type,
                severity="info",
                reason="USER_LOGIN" if event_type == "login" else "USER_LOGOUT",
                detail=detail or f"User {username} {'logged in' if event_type == 'login' else 'logged out'} on {device}",
                username=username,
                device=device,
                app_version=app_version,
                os_version=os_version,
                occurred_at=occurred_at_iso,
            )
    except Exception:
        logger.exception("Failed to mirror %s event into user_app_diagnostic_events", event_type)


def record_user_login(
    username: str,
    user_agent: Optional[str] = None,
    *,
    device: Optional[str] = None,
    app_version: Optional[str] = None,
    os_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Record a User App login timestamp, device summary, and capped history entry."""
    resolved_device = str(device or "").strip()[:160] or _summarize_user_agent(user_agent)
    entry = record_user_session_event("login", username, resolved_device)
    _mirror_auth_diagnostic_event(
        "login",
        entry.get("username") or username or "user",
        resolved_device,
        entry.get("at"),
        app_version=app_version,
        os_version=os_version,
    )
    return entry


def record_user_logout(
    username: Optional[str] = None,
    user_agent: Optional[str] = None,
    *,
    device: Optional[str] = None,
    app_version: Optional[str] = None,
    os_version: Optional[str] = None,
) -> Dict[str, Any]:
    """Record a User App logout timestamp, device summary, and capped history entry."""
    resolved_device = str(device or "").strip()[:160] or _summarize_user_agent(user_agent)
    entry = record_user_session_event("logout", username or "", resolved_device)
    _mirror_auth_diagnostic_event(
        "logout",
        entry.get("username") or username or "user",
        resolved_device,
        entry.get("at"),
        app_version=app_version,
        os_version=os_version,
    )
    return entry


def public_user_settings_view(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Admin-safe view of user app settings (never exposes password or hash)."""
    resolved = cfg if cfg is not None else load_user_app_config()
    active_count = get_user_connection_count()
    return {
        "userEnabled": bool(resolved["userEnabled"] and resolved["userPasswordHash"]),
        "userUsername": resolved["userUsername"],
        "hasUserPassword": bool(resolved["userPasswordHash"]),
        "arrivalWindowBeforeMinutes": resolved["arrivalWindowBeforeMinutes"],
        "arrivalWindowAfterMinutes": resolved["arrivalWindowAfterMinutes"],
        "clientManageCutoffMinutes": resolved["clientManageCutoffMinutes"],
        "arrivalTriggerSmsNumbers": list(resolved["arrivalTriggerSmsNumbers"]),
        "arrivalTriggerSmsKeywords": list(resolved["arrivalTriggerSmsKeywords"]),
        "newBookingChimeCount": resolved["newBookingChimeCount"],
        "notifyOnlyDuringScheduledHours": bool(resolved["notifyOnlyDuringScheduledHours"]),
        "audioNotifyBeforeShiftMinutes": resolved["audioNotifyBeforeShiftMinutes"],
        "muteAudioDuringActiveBooking": bool(resolved["muteAudioDuringActiveBooking"]),
        "voiceCallEnabled": bool(resolved["voiceCallEnabled"]),
        "arrivalChatEnabled": bool(resolved["arrivalChatEnabled"]),
        "allowCallBeforeCheckin": False,
        "requireCheckinForChatAndCall": True,
        "webrtcStunUrls": list(resolved["webrtcStunUrls"]),
        "webrtcTurnUrls": list(resolved["webrtcTurnUrls"]),
        "webrtcTurnUsername": resolved["webrtcTurnUsername"],
        "hasWebrtcTurnPassword": bool(resolved["webrtcTurnPassword"]),
        "webrtcForceRelay": bool(resolved["webrtcForceRelay"]),
        "arrivalAddress": resolved["arrivalAddress"],
        "arrivalParkingInstructions": resolved["arrivalParkingInstructions"],
        "arrivalGoogleMapsUrl": resolved["arrivalGoogleMapsUrl"],
        "arrivalWelcomeMessage": resolved["arrivalWelcomeMessage"],
        "arrivalQuickReplies": [dict(item) for item in resolved["arrivalQuickReplies"]],
        "voiceTriggerEnabled": bool(resolved["voiceTriggerEnabled"]),
        "voiceTriggerPhrase": resolved["voiceTriggerPhrase"],
        "voiceTriggerMessage1": resolved["voiceTriggerMessage1"],
        "voiceTriggerMessage2": resolved["voiceTriggerMessage2"],
        "appointmentWorkflowEnabled": bool(resolved["appointmentWorkflowEnabled"]),
        "userAssistantAiEnabled": bool(resolved["userAssistantAiEnabled"]),
        "appointmentGraceMinutes": resolved["appointmentGraceMinutes"],
        "appointmentFollowupIntervalMinutes": resolved["appointmentFollowupIntervalMinutes"],
        "appointmentMaxFollowups": resolved["appointmentMaxFollowups"],
        "appointmentNoShowThresholdMinutes": resolved["appointmentNoShowThresholdMinutes"],
        "appointmentIgnoreBufferOnLateReschedule": bool(resolved["appointmentIgnoreBufferOnLateReschedule"]),
        "appointmentAutoRescheduleEnabled": bool(resolved["appointmentAutoRescheduleEnabled"]),
        "appointmentEscalateOnConflict": bool(resolved["appointmentEscalateOnConflict"]),
        "userOnline": active_count > 0,
        "activeUserConnections": active_count,
        "lastUserLoginAt": resolved.get("lastUserLoginAt"),
        "lastUserLoginDevice": resolved.get("lastUserLoginDevice"),
        "lastUserLogoutAt": resolved.get("lastUserLogoutAt"),
        "userLoginHistory": [dict(item) for item in (resolved.get("userLoginHistory") or [])],
        "configVersion": resolved["configVersion"],
    }


def save_user_app_config(
    updates: Dict[str, Any],
    *,
    auth_password: Optional[str] = None,
    auth_username: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate and atomically persist user app settings, rotating authEpoch on credential changes."""
    eff_admin_pw = auth_password if auth_password is not None else _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    eff_admin_user = auth_username if auth_username is not None else _dyn("AUTH_USERNAME", AUTH_USERNAME)

    with _user_config_lock:
        current = load_user_app_config()
        desired_enabled = bool(updates.get("userEnabled", current["userEnabled"]))
        if desired_enabled and not eff_admin_pw:
            raise PermissionError("Configure an admin APP_PASSWORD before enabling user login.")

        desired_username = str(updates.get("userUsername") or current["userUsername"]).strip()
        if not desired_username:
            raise ValueError("User username is required.")
        if eff_admin_user and desired_username == eff_admin_user:
            raise ValueError("User username must be distinct from the admin username.")

        supplied_password = str(updates.get("userPassword") or "").strip()
        password_hash = current["userPasswordHash"]
        password_changed = False
        if supplied_password:
            if len(supplied_password) < 6:
                raise ValueError("User password must be at least 6 characters.")
            password_hash = hash_user_password(supplied_password)
            password_changed = True

        if desired_enabled and not password_hash:
            raise ValueError("Set a user password before enabling user login.")

        stun_urls = _clean_string_list(updates.get("webrtcStunUrls", current["webrtcStunUrls"]), max_items=20)
        for url in stun_urls:
            if not url.lower().startswith(("stun:", "stuns:")):
                raise ValueError(f"Invalid STUN URL '{url}'. Must start with stun: or stuns:.")

        turn_urls = _clean_string_list(updates.get("webrtcTurnUrls", current["webrtcTurnUrls"]), max_items=20)
        for url in turn_urls:
            if not url.lower().startswith(("turn:", "turns:")):
                raise ValueError(f"Invalid TURN URL '{url}'. Must start with turn: or turns:.")

        turn_password = current["webrtcTurnPassword"]
        if updates.get("clearWebrtcTurnPassword"):
            turn_password = ""
        elif updates.get("webrtcTurnPassword"):
            turn_password = str(updates["webrtcTurnPassword"]).strip()

        arrival_address = (
            current["arrivalAddress"]
            if updates.get("arrivalAddress") is None
            else str(updates.get("arrivalAddress") or "").strip()[:500]
        )
        arrival_parking = (
            current["arrivalParkingInstructions"]
            if updates.get("arrivalParkingInstructions") is None
            else str(updates.get("arrivalParkingInstructions") or "").strip()[:2000]
        )
        if updates.get("arrivalGoogleMapsUrl") is None:
            arrival_maps_url = current["arrivalGoogleMapsUrl"]
        else:
            arrival_maps_url = str(updates.get("arrivalGoogleMapsUrl") or "").strip()[:2000]
            if arrival_maps_url:
                parsed_maps = urlparse(arrival_maps_url)
                if parsed_maps.scheme not in ("http", "https") or not parsed_maps.netloc:
                    raise ValueError("arrivalGoogleMapsUrl must be a valid http:// or https:// URL.")
        arrival_welcome = (
            current["arrivalWelcomeMessage"]
            if updates.get("arrivalWelcomeMessage") is None
            else str(updates.get("arrivalWelcomeMessage") or "").strip()[:1000]
        )

        vt_enabled_in = (
            current["voiceTriggerEnabled"]
            if updates.get("voiceTriggerEnabled") is None
            else updates.get("voiceTriggerEnabled")
        )
        vt_phrase_in = (
            current["voiceTriggerPhrase"]
            if updates.get("voiceTriggerPhrase") is None
            else updates.get("voiceTriggerPhrase")
        )
        vt_msg1_in = (
            current["voiceTriggerMessage1"]
            if updates.get("voiceTriggerMessage1") is None
            else updates.get("voiceTriggerMessage1")
        )
        vt_msg2_in = (
            current["voiceTriggerMessage2"]
            if updates.get("voiceTriggerMessage2") is None
            else updates.get("voiceTriggerMessage2")
        )
        vt_enabled, vt_phrase, vt_msg1, vt_msg2 = _validate_voice_trigger_settings(
            vt_enabled_in,
            vt_phrase_in,
            vt_msg1_in,
            vt_msg2_in,
        )

        next_epoch = int(current.get("authEpoch") or 1)
        if (
            password_changed
            or desired_username != current["userUsername"]
            or (current["userEnabled"] and not desired_enabled)
        ):
            next_epoch += 1

        next_version = int(current.get("configVersion") or 1) + 1
        saved_payload: Dict[str, Any] = {
            "userEnabled": desired_enabled,
            "userUsername": desired_username,
            "userPasswordHash": password_hash,
            "authEpoch": next_epoch,
            "arrivalWindowBeforeMinutes": max(0, min(240, int(updates.get("arrivalWindowBeforeMinutes", current["arrivalWindowBeforeMinutes"])))),
            "arrivalWindowAfterMinutes": max(0, min(240, int(updates.get("arrivalWindowAfterMinutes", current["arrivalWindowAfterMinutes"])))),
            "clientManageCutoffMinutes": max(0, min(1440, int(updates.get("clientManageCutoffMinutes", current["clientManageCutoffMinutes"])))),
            "arrivalTriggerSmsNumbers": _clean_string_list(updates.get("arrivalTriggerSmsNumbers", current["arrivalTriggerSmsNumbers"])),
            "arrivalTriggerSmsKeywords": _clean_string_list(updates.get("arrivalTriggerSmsKeywords", current["arrivalTriggerSmsKeywords"])),
            "newBookingChimeCount": max(1, min(10, int(updates.get("newBookingChimeCount", current["newBookingChimeCount"])))),
            "notifyOnlyDuringScheduledHours": (
                current["notifyOnlyDuringScheduledHours"]
                if updates.get("notifyOnlyDuringScheduledHours") is None
                else bool(updates.get("notifyOnlyDuringScheduledHours"))
            ),
            "audioNotifyBeforeShiftMinutes": (
                current["audioNotifyBeforeShiftMinutes"]
                if updates.get("audioNotifyBeforeShiftMinutes") is None
                else max(0, min(240, int(updates.get("audioNotifyBeforeShiftMinutes"))))
            ),
            "muteAudioDuringActiveBooking": (
                current["muteAudioDuringActiveBooking"]
                if updates.get("muteAudioDuringActiveBooking") is None
                else bool(updates.get("muteAudioDuringActiveBooking"))
            ),
            "voiceCallEnabled": bool(updates.get("voiceCallEnabled", current["voiceCallEnabled"])),
            "arrivalChatEnabled": bool(
                current["arrivalChatEnabled"]
                if updates.get("arrivalChatEnabled") is None
                else updates.get("arrivalChatEnabled")
            ),
            "allowCallBeforeCheckin": False,
            "requireCheckinForChatAndCall": True,
            "webrtcStunUrls": stun_urls,
            "webrtcTurnUrls": turn_urls,
            "webrtcTurnUsername": str(updates.get("webrtcTurnUsername", current["webrtcTurnUsername"]) or "").strip(),
            "webrtcTurnPassword": turn_password,
            "webrtcForceRelay": bool(updates.get("webrtcForceRelay", current["webrtcForceRelay"])),
            "arrivalAddress": arrival_address,
            "arrivalParkingInstructions": arrival_parking,
            "arrivalGoogleMapsUrl": arrival_maps_url,
            "arrivalWelcomeMessage": arrival_welcome,
            "arrivalQuickReplies": [dict(item) for item in current["arrivalQuickReplies"]],
            "voiceTriggerEnabled": vt_enabled,
            "voiceTriggerPhrase": vt_phrase,
            "voiceTriggerMessage1": vt_msg1,
            "voiceTriggerMessage2": vt_msg2,
            "appointmentWorkflowEnabled": (
                current["appointmentWorkflowEnabled"]
                if updates.get("appointmentWorkflowEnabled") is None
                else bool(updates.get("appointmentWorkflowEnabled"))
            ),
            "userAssistantAiEnabled": (
                current["userAssistantAiEnabled"]
                if updates.get("userAssistantAiEnabled") is None
                else bool(updates.get("userAssistantAiEnabled"))
            ),
            "appointmentGraceMinutes": (
                current["appointmentGraceMinutes"]
                if updates.get("appointmentGraceMinutes") is None
                else max(1, min(60, int(updates.get("appointmentGraceMinutes"))))
            ),
            "appointmentFollowupIntervalMinutes": (
                current["appointmentFollowupIntervalMinutes"]
                if updates.get("appointmentFollowupIntervalMinutes") is None
                else max(2, min(60, int(updates.get("appointmentFollowupIntervalMinutes"))))
            ),
            "appointmentMaxFollowups": (
                current["appointmentMaxFollowups"]
                if updates.get("appointmentMaxFollowups") is None
                else max(1, min(5, int(updates.get("appointmentMaxFollowups"))))
            ),
            "appointmentNoShowThresholdMinutes": (
                current["appointmentNoShowThresholdMinutes"]
                if updates.get("appointmentNoShowThresholdMinutes") is None
                else max(5, min(120, int(updates.get("appointmentNoShowThresholdMinutes"))))
            ),
            "appointmentIgnoreBufferOnLateReschedule": (
                current["appointmentIgnoreBufferOnLateReschedule"]
                if updates.get("appointmentIgnoreBufferOnLateReschedule") is None
                else bool(updates.get("appointmentIgnoreBufferOnLateReschedule"))
            ),
            "appointmentAutoRescheduleEnabled": (
                current["appointmentAutoRescheduleEnabled"]
                if updates.get("appointmentAutoRescheduleEnabled") is None
                else bool(updates.get("appointmentAutoRescheduleEnabled"))
            ),
            "appointmentEscalateOnConflict": (
                current["appointmentEscalateOnConflict"]
                if updates.get("appointmentEscalateOnConflict") is None
                else bool(updates.get("appointmentEscalateOnConflict"))
            ),
            "lastUserLoginAt": current.get("lastUserLoginAt"),
            "lastUserLoginDevice": current.get("lastUserLoginDevice"),
            "lastUserLogoutAt": current.get("lastUserLogoutAt"),
            "userLoginHistory": [dict(item) for item in (current.get("userLoginHistory") or [])],
            "configVersion": next_version,
        }

        path = _resolve_user_config_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp_path = f"{path}.{secrets.token_hex(6)}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(saved_payload, handle, indent=2)
        os.replace(tmp_path, path)

    publish_user_event(
        event_type="config_updated",
        alert_id=None,
        payload={
            "category": "system",
            "behavior": "none",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "App Configuration Updated",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": "/bookings",
            "configVersion": saved_payload["configVersion"],
            "voiceTriggerEnabled": saved_payload["voiceTriggerEnabled"],
            "frontendBuildId": compute_frontend_build_id(),
        },
    )
    return load_user_app_config()


def save_arrival_quick_replies(items: Any) -> List[Dict[str, Any]]:
    """Validate and atomically persist the 6 arrival quick-reply slots without touching other config fields."""
    if not isinstance(items, list) or len(items) != 6:
        raise ValueError("arrivalQuickReplies must be a list of exactly 6 items.")

    slots: Dict[int, Dict[str, Any]] = {}
    for idx, entry in enumerate(items):
        if not isinstance(entry, dict):
            raise ValueError(f"Quick reply at index {idx} must be an object.")
        raw_slot = entry.get("slot", idx)
        if isinstance(raw_slot, bool) or not isinstance(raw_slot, int) or not (0 <= raw_slot < 6):
            raise ValueError(f"Quick reply slot must be an integer between 0 and 5 (got {raw_slot!r}).")
        if raw_slot in slots:
            raise ValueError(f"Duplicate quick reply slot {raw_slot}.")

        raw_label = entry.get("label")
        raw_message = entry.get("message")
        if not isinstance(raw_label, str) or not isinstance(raw_message, str):
            raise ValueError(f"Quick reply slot {raw_slot} requires string label and message.")
        label = raw_label.strip()
        message = raw_message.strip()
        if not label:
            raise ValueError(f"Quick reply slot {raw_slot} label cannot be empty.")
        if len(label) > 20:
            raise ValueError(f"Quick reply slot {raw_slot} label must be 20 characters or fewer.")
        if not message:
            raise ValueError(f"Quick reply slot {raw_slot} message cannot be empty.")
        if len(message) > 2000:
            raise ValueError(f"Quick reply slot {raw_slot} message must be 2000 characters or fewer.")

        slots[raw_slot] = {"slot": raw_slot, "label": label, "message": message}

    normalized = [dict(slots[i]) for i in range(6)]

    with _user_config_lock:
        current = load_user_app_config()
        next_version = int(current.get("configVersion") or 1) + 1
        saved_payload = dict(current)
        saved_payload["arrivalQuickReplies"] = normalized
        saved_payload["configVersion"] = next_version

        path = _resolve_user_config_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp_path = f"{path}.{secrets.token_hex(6)}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(saved_payload, handle, indent=2)
        os.replace(tmp_path, path)

    return [dict(item) for item in load_user_app_config()["arrivalQuickReplies"]]


def save_voice_trigger_settings(
    enabled: bool,
    phrase: str,
    message1: str,
    message2: str,
) -> Dict[str, Any]:
    """Validate and atomically persist voice-trigger deterrence settings and emit config_updated SSE."""
    valid_enabled, valid_phrase, valid_msg1, valid_msg2 = _validate_voice_trigger_settings(
        enabled,
        phrase,
        message1,
        message2,
    )

    with _user_config_lock:
        current = load_user_app_config()
        next_version = int(current.get("configVersion") or 1) + 1
        saved_payload = dict(current)
        saved_payload["voiceTriggerEnabled"] = valid_enabled
        saved_payload["voiceTriggerPhrase"] = valid_phrase
        saved_payload["voiceTriggerMessage1"] = valid_msg1
        saved_payload["voiceTriggerMessage2"] = valid_msg2
        saved_payload["configVersion"] = next_version

        path = _resolve_user_config_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp_path = f"{path}.{secrets.token_hex(6)}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(saved_payload, handle, indent=2)
        os.replace(tmp_path, path)

    publish_user_event(
        event_type="config_updated",
        payload={
            "configVersion": next_version,
            "voiceTriggerEnabled": valid_enabled,
        },
    )
    return {
        "voiceTriggerEnabled": valid_enabled,
        "voiceTriggerPhrase": valid_phrase,
        "voiceTriggerMessage1": valid_msg1,
        "voiceTriggerMessage2": valid_msg2,
        "configVersion": next_version,
    }


def build_webrtc_ice_servers(cfg: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Build standard RTCIceServer entries from saved STUN and TURN settings."""
    resolved = cfg if cfg is not None else load_user_app_config()
    servers: List[Dict[str, Any]] = []
    stun_urls = list(resolved.get("webrtcStunUrls") or [])
    if stun_urls:
        servers.append({"urls": stun_urls})
    turn_urls = list(resolved.get("webrtcTurnUrls") or [])
    if turn_urls:
        turn_entry: Dict[str, Any] = {"urls": turn_urls}
        if resolved.get("webrtcTurnUsername"):
            turn_entry["username"] = resolved["webrtcTurnUsername"]
        if resolved.get("webrtcTurnPassword"):
            turn_entry["credential"] = resolved["webrtcTurnPassword"]
        servers.append(turn_entry)
    return servers


def compute_frontend_build_id() -> str:
    """Compute a deterministic hash of frontend/dist/index.html for hot-reload detection."""
    base_dir = _dyn("BASE_DIR", BASE_DIR)
    index_path = os.path.abspath(os.path.join(str(base_dir), "..", "frontend", "dist", "index.html"))
    if not os.path.isfile(index_path):
        return "dev"
    try:
        with open(index_path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()[:16]
    except OSError:
        return "dev"


def get_active_voice_guard_state(
    db: Optional[Session] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Return active booking-scoped voice guard state across non-cancelled bookings."""
    eff_now = now or datetime.utcnow()

    def _query(session: Session) -> Optional[datetime]:
        return (
            session.query(func.max(ArrivalSession.voice_guard_until))
            .join(CalendarEvent, CalendarEvent.id == ArrivalSession.booking_id)
            .filter(
                ArrivalSession.voice_guard_until.isnot(None),
                ArrivalSession.voice_guard_until > eff_now,
                or_(
                    CalendarEvent.status.is_(None),
                    ~CalendarEvent.status.in_(["cancelled", "canceled"]),
                ),
            )
            .scalar()
        )

    if db is None:
        with db_session() as local_db:
            max_guard = _query(local_db)
    else:
        max_guard = _query(db)

    return {
        "voiceGuardActive": bool(max_guard is not None),
        "voiceGuardUntil": (max_guard.isoformat() + "Z") if max_guard is not None else None,
    }


def _empty_android_update_metadata() -> Dict[str, Any]:
    return {
        "androidLatestVersionCode": None,
        "androidLatestVersionName": None,
        "androidApkUrl": None,
        "androidApkSha256": None,
    }


def clear_android_update_manifest_cache() -> None:
    """Reset the in-memory Android release manifest cache."""
    with _android_manifest_lock:
        _android_manifest_cache["url"] = None
        _android_manifest_cache["expires_at"] = 0.0
        _android_manifest_cache["data"] = None


def _validate_android_update_metadata(
    version_code: Any,
    version_name: Any,
    apk_url: Any,
    sha256: Any,
) -> Optional[Dict[str, Any]]:
    if isinstance(version_code, bool) or not isinstance(version_code, int) or version_code <= 0:
        return None
    if not isinstance(version_name, str) or not version_name.strip():
        return None
    if not isinstance(apk_url, str):
        return None
    cleaned_url = apk_url.strip()
    if not cleaned_url.startswith("https://") or any(ch.isspace() for ch in cleaned_url):
        return None
    parsed_url = urlparse(cleaned_url)
    if not parsed_url.netloc:
        return None
    if not isinstance(sha256, str) or not _ANDROID_SHA256_RE.fullmatch(sha256.strip()):
        return None
    return {
        "androidLatestVersionCode": version_code,
        "androidLatestVersionName": version_name.strip(),
        "androidApkUrl": cleaned_url,
        "androidApkSha256": sha256.strip().lower(),
    }


def _read_android_env_override(name: str, default_val: str) -> str:
    raw = os.getenv(name)
    if raw is not None:
        return raw.strip()
    return str(default_val or "").strip()


def get_android_update_metadata() -> Dict[str, Any]:
    """Fetch, validate, and cache Android APK update metadata with env overrides."""
    env_vc_raw = _read_android_env_override("ANDROID_LATEST_VERSION_CODE", ANDROID_LATEST_VERSION_CODE)
    env_vn = _read_android_env_override("ANDROID_LATEST_VERSION_NAME", ANDROID_LATEST_VERSION_NAME)
    env_url = _read_android_env_override("ANDROID_APK_URL", ANDROID_APK_URL)
    env_sha = _read_android_env_override("ANDROID_APK_SHA256", ANDROID_APK_SHA256)

    has_any_override = any([env_vc_raw, env_vn, env_url, env_sha])
    has_all_overrides = all([env_vc_raw, env_vn, env_url, env_sha])

    if has_all_overrides:
        try:
            parsed_vc = int(env_vc_raw)
        except ValueError:
            logger.warning("Invalid ANDROID_LATEST_VERSION_CODE override: %r", env_vc_raw)
            return _empty_android_update_metadata()
        validated = _validate_android_update_metadata(parsed_vc, env_vn, env_url, env_sha)
        if validated is None:
            logger.warning("Invalid Android update env override values; returning None metadata.")
            return _empty_android_update_metadata()
        return validated

    manifest_url = _read_android_env_override("ANDROID_UPDATE_MANIFEST_URL", ANDROID_UPDATE_MANIFEST_URL)
    if not manifest_url or not manifest_url.startswith(("https://", "http://")):
        if manifest_url:
            logger.warning("Invalid ANDROID_UPDATE_MANIFEST_URL: %s", manifest_url)
        return _empty_android_update_metadata()

    with _android_manifest_lock:
        now = time.monotonic()
        if (
            _android_manifest_cache["url"] == manifest_url
            and now < float(_android_manifest_cache["expires_at"])
        ):
            cached = _android_manifest_cache["data"]
            base = dict(cached) if cached is not None else _empty_android_update_metadata()
        else:
            try:
                resp = requests.get(manifest_url, timeout=ANDROID_MANIFEST_FETCH_TIMEOUT_SECONDS)
                resp.raise_for_status()
                payload = resp.json()
                if not isinstance(payload, dict):
                    raise ValueError("manifest JSON root is not an object")
                validated = _validate_android_update_metadata(
                    payload.get("versionCode"),
                    payload.get("versionName"),
                    payload.get("apkUrl"),
                    payload.get("sha256"),
                )
                if validated is None:
                    raise ValueError("manifest JSON failed schema/field validation")
                _android_manifest_cache["url"] = manifest_url
                _android_manifest_cache["expires_at"] = (
                    time.monotonic() + ANDROID_MANIFEST_POSITIVE_TTL_SECONDS
                )
                _android_manifest_cache["data"] = validated
                base = dict(validated)
            except Exception as exc:
                logger.warning(
                    "Failed to fetch/validate Android update manifest from %s: %s",
                    manifest_url,
                    exc,
                )
                _android_manifest_cache["url"] = manifest_url
                _android_manifest_cache["expires_at"] = (
                    time.monotonic() + ANDROID_MANIFEST_NEGATIVE_TTL_SECONDS
                )
                _android_manifest_cache["data"] = None
                base = _empty_android_update_metadata()

    if has_any_override:
        merged_vc: Any = base["androidLatestVersionCode"]
        if env_vc_raw:
            try:
                merged_vc = int(env_vc_raw)
            except ValueError:
                logger.warning("Invalid ANDROID_LATEST_VERSION_CODE override: %r", env_vc_raw)
                return _empty_android_update_metadata()
        merged_vn = env_vn or base["androidLatestVersionName"]
        merged_url = env_url or base["androidApkUrl"]
        merged_sha = env_sha or base["androidApkSha256"]
        validated = _validate_android_update_metadata(merged_vc, merged_vn, merged_url, merged_sha)
        if validated is None:
            logger.warning("Invalid merged Android update metadata; returning None.")
            return _empty_android_update_metadata()
        return validated

    return base


def build_user_app_config_response(db: Optional[Session] = None) -> Dict[str, Any]:
    """Return runtime bootstrap configuration for the install-once Android shell and WebView."""
    cfg = load_user_app_config()
    voice_guard = get_active_voice_guard_state(db=db)
    android_update = get_android_update_metadata()
    return {
        "configVersion": cfg["configVersion"],
        "frontendBuildId": compute_frontend_build_id(),
        "arrivalTriggerSmsNumbers": list(cfg["arrivalTriggerSmsNumbers"]),
        "arrivalTriggerSmsKeywords": list(cfg["arrivalTriggerSmsKeywords"]),
        "newBookingChimeCount": cfg["newBookingChimeCount"],
        "arrivalWindowBeforeMinutes": cfg["arrivalWindowBeforeMinutes"],
        "arrivalWindowAfterMinutes": cfg["arrivalWindowAfterMinutes"],
        "voiceCallEnabled": bool(cfg["voiceCallEnabled"]),
        "arrivalChatEnabled": bool(cfg["arrivalChatEnabled"]),
        "userAssistantAiEnabled": bool(cfg["userAssistantAiEnabled"]),
        "allowCallBeforeCheckin": False,
        "requireCheckinForChatAndCall": True,
        "webrtcIceServers": build_webrtc_ice_servers(cfg),
        "webrtcForceRelay": bool(cfg["webrtcForceRelay"]),
        "arrivalQuickReplies": [dict(item) for item in cfg["arrivalQuickReplies"]],
        "voiceTriggerEnabled": bool(cfg["voiceTriggerEnabled"]),
        "voiceTriggerPhrase": cfg["voiceTriggerPhrase"],
        "voiceTriggerMessage1": cfg["voiceTriggerMessage1"],
        "voiceTriggerMessage2": cfg["voiceTriggerMessage2"],
        "voiceGuardActive": voice_guard["voiceGuardActive"],
        "voiceGuardUntil": voice_guard["voiceGuardUntil"],
        "defaultStartPath": "/bookings",
        "androidLatestVersionCode": android_update["androidLatestVersionCode"],
        "androidLatestVersionName": android_update["androidLatestVersionName"],
        "androidApkUrl": android_update["androidApkUrl"],
        "androidApkSha256": android_update["androidApkSha256"],
    }


def _pulse_user_sse_waiters() -> None:
    """Wake all active SSE stream tasks across threads safely."""
    try:
        running_loop = asyncio.get_running_loop()
        USER_EVENT_WAKEUP.set()
    except RuntimeError:
        running_loop = None

    with _user_sse_lock:
        waiters: List[Tuple[Any, Any]] = list(_user_sse_waiters) + list(_test_user_sse_waiters)

    for loop, waiter in waiters:
        try:
            if loop is running_loop:
                waiter.set()
            elif not loop.is_closed():
                loop.call_soon_threadsafe(waiter.set)
        except Exception:
            pass


def _parse_hhmm_minutes(value: Any) -> Optional[int]:
    """Parse an HH:MM string into minutes since midnight (0..1440)."""
    if not isinstance(value, str):
        return None
    parts = value.strip().split(":")
    if len(parts) != 2:
        return None
    try:
        hours = int(parts[0])
        minutes = int(parts[1])
    except ValueError:
        return None
    if not (0 <= hours <= 24 and 0 <= minutes < 60):
        return None
    total = hours * 60 + minutes
    if total > 1440:
        return None
    return total


def _extract_scheduled_shift_blocks(day_cfg: Optional[Dict[str, Any]]) -> List[Tuple[int, int]]:
    """Return sorted coalesced (start_min, end_min) shift blocks for an availability day entry."""
    if not isinstance(day_cfg, dict) or not bool(day_cfg.get("enabled", False)):
        return []

    raw_slots = day_cfg.get("slots")
    if raw_slots is not None:
        if not isinstance(raw_slots, list) or not raw_slots:
            return []
        starts = sorted({
            mins
            for slot in raw_slots
            if (mins := _parse_hhmm_minutes(slot)) is not None and mins < 1440
        })
        if not starts:
            return []
        blocks: List[Tuple[int, int]] = []
        for slot_start in starts:
            slot_end = min(1440, slot_start + 30)
            if blocks and slot_start <= blocks[-1][1]:
                blocks[-1] = (blocks[-1][0], max(blocks[-1][1], slot_end))
            else:
                blocks.append((slot_start, slot_end))
        return blocks

    open_min = _parse_hhmm_minutes(day_cfg.get("open"))
    close_min = _parse_hhmm_minutes(day_cfg.get("close"))
    if open_min is None or close_min is None or close_min <= open_min:
        return []
    return [(open_min, close_min)]


def is_within_scheduled_audio_window(
    now_hobart: datetime,
    availability_cfg: Dict[str, Any],
    before_shift_minutes: int = 30,
) -> bool:
    """Return True when now_hobart is inside [shift_start - before_shift_minutes, shift_end]."""
    if not isinstance(availability_cfg, dict):
        return False
    weekly_hours = availability_cfg.get("weeklyHours")
    if not isinstance(weekly_hours, list):
        return False

    by_day: Dict[str, Dict[str, Any]] = {}
    for entry in weekly_hours:
        if isinstance(entry, dict):
            day_key = str(entry.get("day") or "").strip().lower()
            if day_key:
                by_day[day_key] = entry

    lead_mins = max(0, min(240, int(before_shift_minutes)))
    now_min = now_hobart.hour * 60 + now_hobart.minute + (now_hobart.second / 60.0)

    today_idx = now_hobart.weekday()
    today_name = DAY_NAMES[today_idx].lower()
    for start_min, end_min in _extract_scheduled_shift_blocks(by_day.get(today_name)):
        if (start_min - lead_mins) <= now_min <= end_min:
            return True

    if lead_mins > 0:
        tomorrow_idx = (today_idx + 1) % 7
        tomorrow_name = DAY_NAMES[tomorrow_idx].lower()
        tomorrow_blocks = _extract_scheduled_shift_blocks(by_day.get(tomorrow_name))
        if tomorrow_blocks:
            tomorrow_start = tomorrow_blocks[0][0]
            if (1440 + tomorrow_start - lead_mins) <= now_min:
                return True

    return False


def _load_availability_config_for_policy() -> Dict[str, Any]:
    try:
        from backend.services.booking_service import load_availability_config
    except ImportError:
        from services.booking_service import load_availability_config
    return load_availability_config()


def is_user_currently_with_client(db: Session, now_utc: datetime) -> bool:
    """Return True when the user is in-room with a client or inside an active non-cancelled booking."""
    try:
        from backend.services.arrival_service import find_in_room_arrival_session
    except ImportError:
        from services.arrival_service import find_in_room_arrival_session

    if now_utc.tzinfo is None:
        now_aware_utc = now_utc.replace(tzinfo=timezone.utc)
        now_naive_utc = now_utc
    else:
        now_aware_utc = now_utc.astimezone(timezone.utc)
        now_naive_utc = now_aware_utc.replace(tzinfo=None)

    if find_in_room_arrival_session(db, exclude_session_id=None, now_utc=now_naive_utc) is not None:
        return True

    now_hobart_naive = now_aware_utc.astimezone(ZoneInfo("Australia/Hobart")).replace(tzinfo=None)
    active_booking = (
        db.query(CalendarEvent.id)
        .filter(
            CalendarEvent.start_time <= now_hobart_naive,
            CalendarEvent.end_time > now_hobart_naive,
            or_(
                CalendarEvent.status.is_(None),
                CalendarEvent.status.notin_(["cancelled", "canceled", "no_show"]),
            ),
        )
        .first()
    )
    return active_booking is not None


def get_user_audio_suppression_reason(
    event_type: str,
    *,
    now_utc: Optional[datetime] = None,
    cfg: Optional[Dict[str, Any]] = None,
    db: Optional[Session] = None,
    availability_cfg: Optional[Dict[str, Any]] = None,
    simulate_active_booking: bool = False,
    bypass_quiet_rules: bool = False,
) -> Optional[str]:
    """Return a suppression reason string if an audible user alert must be muted, else None."""
    if str(event_type) not in AUDIBLE_USER_ALERT_EVENT_TYPES:
        return None
    if bypass_quiet_rules:
        return None

    resolved_cfg = cfg if cfg is not None else load_user_app_config()
    eff_now_utc = now_utc if now_utc is not None else datetime.utcnow()
    if eff_now_utc.tzinfo is None:
        now_aware_utc = eff_now_utc.replace(tzinfo=timezone.utc)
        now_naive_utc = eff_now_utc
    else:
        now_aware_utc = eff_now_utc.astimezone(timezone.utc)
        now_naive_utc = now_aware_utc.replace(tzinfo=None)

    if simulate_active_booking and bool(resolved_cfg.get("muteAudioDuringActiveBooking", True)):
        return "active_booking_in_progress"

    if bool(resolved_cfg.get("notifyOnlyDuringScheduledHours", True)):
        now_hobart = now_aware_utc.astimezone(ZoneInfo("Australia/Hobart"))
        avail_cfg = availability_cfg if availability_cfg is not None else _load_availability_config_for_policy()
        before_shift_mins = max(0, min(240, int(resolved_cfg.get("audioNotifyBeforeShiftMinutes", 30))))
        if not is_within_scheduled_audio_window(
            now_hobart,
            avail_cfg,
            before_shift_minutes=before_shift_mins,
        ):
            return "scheduled_off_hours"

    if bool(resolved_cfg.get("muteAudioDuringActiveBooking", True)):
        if db is not None:
            if is_user_currently_with_client(db, now_naive_utc):
                return "active_booking_in_progress"
        else:
            with db_session() as local_db:
                if is_user_currently_with_client(local_db, now_naive_utc):
                    return "active_booking_in_progress"

    return None


def publish_user_event(
    event_type: str,
    payload: Dict[str, Any],
    alert_id: Optional[str] = None,
    *,
    simulate_active_booking: bool = False,
    bypass_quiet_rules: bool = False,
) -> Optional[int]:
    """Persist a phone-scrubbed declarative event to user_app_events and wake SSE listeners."""
    now = datetime.utcnow()
    suppression_reason = get_user_audio_suppression_reason(
        event_type,
        now_utc=now,
        simulate_active_booking=simulate_active_booking,
        bypass_quiet_rules=bypass_quiet_rules,
    )
    if suppression_reason is not None:
        logger.info("Suppressing user audio event %s (%s)", event_type, suppression_reason)
        if event_type in ("new_booking", "booking_rescheduled"):
            silent_payload: Dict[str, Any] = {
                "category": "system",
                "behavior": "none",
                "burstCount": 0,
                "forceMaxAlarmVolume": False,
                "title": "Calendar Updated",
                "bodyLines": [],
                "ackEndpoint": None,
                "deepLinkPath": "/bookings",
                "suppressedEventType": str(event_type),
                "suppressionReason": suppression_reason,
            }
            if isinstance(payload, dict) and payload.get("bookingId"):
                silent_payload["bookingId"] = payload["bookingId"]
            publish_user_event(
                event_type="calendar_refresh",
                payload=silent_payload,
                alert_id=None,
            )
        return None

    scrubbed_payload = sanitize_user_payload(dict(payload or {}))
    scrubbed_alert_id = redact_phone_numbers(alert_id) if alert_id else None
    serialized = json.dumps(scrubbed_payload, ensure_ascii=False, separators=(",", ":"))
    try:
        with db_session() as db:
            row = UserAppEvent(
                event_type=str(event_type),
                alert_id=scrubbed_alert_id,
                payload_json=serialized,
                created_at=now,
            )
            db.add(row)
            db.commit()
            event_id = int(row.id)
        _pulse_user_sse_waiters()
        return event_id
    except Exception:
        logger.exception("publish_user_event failed for event_type=%s", event_type)
        return None


def prune_old_user_events(retention_days: int = USER_EVENT_RETENTION_DAYS) -> int:
    """Delete UserAppEvent rows older than retention_days using a short-lived session."""
    cutoff = datetime.utcnow() - timedelta(days=max(1, retention_days))
    try:
        with db_session() as db:
            deleted = (
                db.query(UserAppEvent)
                .filter(UserAppEvent.created_at < cutoff)
                .delete(synchronize_session=False)
            )
            db.commit()
            return int(deleted or 0)
    except Exception as exc:
        logger.debug("Could not prune old user events: %s", type(exc).__name__)
        return 0


def _serialize_event_row(row: UserAppEvent) -> Dict[str, Any]:
    try:
        parsed = json.loads(row.payload_json or "{}")
        if not isinstance(parsed, dict):
            parsed = {}
    except (TypeError, ValueError):
        parsed = {}
    sanitized = sanitize_user_payload(parsed)
    return {
        "eventId": int(row.id),
        "eventType": row.event_type,
        "alertId": row.alert_id,
        "createdAt": row.created_at.isoformat() + "Z",
        **sanitized,
    }


def serialize_notification_test_run(run: UserNotificationTestRun) -> Dict[str, Any]:
    """Serialize a persisted UserNotificationTestRun row for Admin Settings status polling."""
    return {
        "id": run.id,
        "eventType": run.event_type,
        "alertId": run.alert_id,
        "userAppEventId": int(run.user_app_event_id) if run.user_app_event_id is not None else None,
        "simulateInBooking": bool(run.simulate_in_booking),
        "bypassQuietRules": bool(run.bypass_quiet_rules),
        "status": run.status,
        "suppressionReason": run.suppression_reason,
        "ackMode": run.ack_mode,
        "sequenceId": run.sequence_id,
        "stepIndex": int(run.step_index) if run.step_index is not None else None,
        "stepTotal": int(run.step_total) if run.step_total is not None else None,
        "createdAt": run.created_at.isoformat() + "Z" if run.created_at else None,
        "deliveredAt": run.delivered_at.isoformat() + "Z" if run.delivered_at else None,
        "acknowledgedAt": run.acknowledged_at.isoformat() + "Z" if run.acknowledged_at else None,
    }


def mark_notification_test_delivered(
    user_app_event_id: int,
    alert_id: Optional[str] = None,
) -> bool:
    """Mark a matching UserNotificationTestRun as delivered_to_phone when yielded over live SSE."""
    now = datetime.utcnow()
    with db_session() as db:
        conditions = [UserNotificationTestRun.user_app_event_id == int(user_app_event_id)]
        if alert_id and str(alert_id).startswith("test-notif:"):
            conditions.append(UserNotificationTestRun.alert_id == str(alert_id))
        run = (
            db.query(UserNotificationTestRun)
            .filter(
                or_(*conditions),
                UserNotificationTestRun.delivered_at.is_(None),
            )
            .first()
        )
        if run is None:
            return False
        if run.user_app_event_id is None:
            run.user_app_event_id = int(user_app_event_id)
        run.delivered_at = now
        if run.status not in ("acknowledged_on_phone", "declined_by_user", "cancelled_by_decline"):
            run.status = "delivered_to_phone"
        db.commit()
        return True


def fetch_user_events_since(cursor: int, limit: int = 100) -> List[Dict[str, Any]]:
    """Fetch committed UserAppEvent rows strictly after cursor using a short-lived DB session."""
    with db_session() as db:
        rows = (
            db.query(UserAppEvent)
            .filter(UserAppEvent.id > int(cursor))
            .order_by(UserAppEvent.id.asc())
            .limit(max(1, min(500, int(limit))))
            .all()
        )
        return [_serialize_event_row(row) for row in rows]


def _booking_display_label(summary: Optional[str]) -> str:
    cleaned = re.sub(r"\s*\((?:Tori|Anonymous)\)\s*$", "", str(summary or "Appointment"), flags=re.IGNORECASE).strip()
    return redact_phone_numbers(cleaned or "Appointment")


def _format_hobart_short_time(dt: Optional[datetime]) -> str:
    if not dt:
        return ""
    tz_hobart = ZoneInfo("Australia/Hobart")
    aware = dt.replace(tzinfo=tz_hobart) if dt.tzinfo is None else dt.astimezone(tz_hobart)
    return aware.strftime("%a %d %b, %I:%M %p")


def build_user_active_snapshot() -> Dict[str, Any]:
    """Return unacknowledged active arrivals, ringing incoming calls, and current max event ID."""
    prune_old_user_events()
    now_utc = datetime.utcnow()
    call_cutoff = now_utc - timedelta(seconds=CALL_RING_TIMEOUT_SECONDS)
    cfg = load_user_app_config()

    with db_session() as db:
        latest_row = db.query(UserAppEvent.id).order_by(UserAppEvent.id.desc()).first()
        latest_event_id = int(latest_row[0]) if latest_row else 0

        suppress_arrival_audio = (
            get_user_audio_suppression_reason(
                "customer_arrival",
                now_utc=now_utc,
                cfg=cfg,
                db=db,
            )
            is not None
        )
        active_session_query = db.query(ArrivalSession).filter(
            ArrivalSession.status == "active",
            ~ArrivalSession.id.like("demo-sandbox-%"),
            or_(
                ArrivalSession.acknowledged_at.is_(None),
                ArrivalSession.followup_alert_active.is_(True),
            ),
            or_(
                ArrivalSession.deferred_loud_alert_at.is_(None),
                ArrivalSession.deferred_loud_alert_at <= now_utc,
            ),
            ArrivalSession.expires_at > now_utc,
        )
        if suppress_arrival_audio:
            # The quiet policy hides ordinary arrival alarms while staff are
            # with a client.  A follow-up is different: it is raised only after
            # an arrival was acknowledged but the client still needs a message,
            # so dropping it from reconnect snapshots would lose required work.
            active_session_query = active_session_query.filter(
                ArrivalSession.followup_alert_active.is_(True)
            )
        active_sessions = (
            active_session_query
            .order_by(ArrivalSession.activated_at.asc())
            .limit(50)
            .all()
        )
        active_arrivals: List[Dict[str, Any]] = []
        for sess in active_sessions:
            booking = db.query(CalendarEvent).filter(CalendarEvent.id == sess.booking_id).first()
            label = _booking_display_label(booking.summary if booking else "Appointment")
            slot_str = _format_hobart_short_time(booking.start_time if booking else None)
            body_lines = [line for line in (label, slot_str or "Customer is waiting.") if line]
            is_followup = bool(sess.followup_alert_active)
            active_arrivals.append({
                "alertId": f"arrival:{sess.id}",
                "category": "customer_arrival",
                "behavior": "continuous_until_ack",
                "burstCount": 0,
                "forceMaxAlarmVolume": True,
                "title": "You must message the client" if is_followup else "Customer Has Arrived",
                "bodyLines": body_lines,
                "ackEndpoint": None if is_followup else f"/api/arrival/admin/sessions/{sess.id}/acknowledge",
                "alertMode": "require_message" if is_followup else "ack_or_message",
                "allowAck": not is_followup,
                "deepLinkPath": f"/arrivals?session={sess.id}",
                "sessionId": sess.id,
                "bookingId": sess.booking_id,
            })

        end_alarm_rows = (
            db.query(ArrivalSession, CalendarEvent)
            .join(CalendarEvent, CalendarEvent.id == ArrivalSession.booking_id)
            .filter(
                ~ArrivalSession.id.like("demo-sandbox-%"),
                ArrivalSession.booking_end_alarm_active.is_(True),
                ArrivalSession.booking_end_alarm_acked_at.is_(None),
                CalendarEvent.status.notin_(["cancelled", "canceled"]),
            )
            .order_by(ArrivalSession.booking_end_alarm_at.asc())
            .limit(50)
            .all()
        )
        for sess, booking in end_alarm_rows:
            label = _booking_display_label(booking.summary if booking else "Appointment")
            end_str = booking.end_time.strftime("%I:%M %p").lstrip("0") if booking and booking.end_time else ""
            detail_line = f"Ends at {end_str} (5m warning)" if end_str else "5 minutes remaining in booking."
            active_arrivals.append({
                "eventType": "booking_end_warning",
                "alertId": f"booking_end:{sess.id}",
                "category": "booking_end_warning",
                "behavior": "continuous_until_ack",
                "burstCount": 0,
                "maxDurationMs": 30000,
                "forceMaxAlarmVolume": True,
                "title": "Booking Ending Soon (5m)",
                "bodyLines": [label, detail_line],
                "ackEndpoint": f"/api/arrival/admin/sessions/{sess.id}/ack-end-warning",
                "deepLinkPath": f"/arrivals?session={sess.id}",
                "sessionId": sess.id,
                "bookingId": sess.booking_id,
                "dedupeKey": f"booking-end-warning:{sess.id}:{int(sess.booking_end_alarm_count or 1)}",
            })

        ringing_calls = (
            db.query(ArrivalCallSession)
            .filter(
                ArrivalCallSession.caller == "client",
                ArrivalCallSession.status == "ringing",
                ArrivalCallSession.created_at > call_cutoff,
            )
            .order_by(ArrivalCallSession.created_at.asc())
            .limit(20)
            .all()
        )
        active_calls: List[Dict[str, Any]] = []
        for call in ringing_calls:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == call.arrival_session_id).first()
            if not sess or sess.expires_at <= now_utc or sess.status == "closed":
                continue
            booking = db.query(CalendarEvent).filter(CalendarEvent.id == sess.booking_id).first()
            label = _booking_display_label(booking.summary if booking else "Appointment")
            active_calls.append({
                "alertId": f"call:{call.id}",
                "category": "incoming_call",
                "behavior": "continuous_until_ack",
                "burstCount": 0,
                "forceMaxAlarmVolume": True,
                "title": "Incoming Customer Call",
                "bodyLines": [label, "Tap to answer voice call in app"],
                "ackEndpoint": None,
                "deepLinkPath": f"/arrivals?session={sess.id}&call={call.id}",
                "sessionId": sess.id,
                "callId": call.id,
            })

    return {
        "latestEventId": latest_event_id,
        "configVersion": cfg["configVersion"],
        "frontendBuildId": compute_frontend_build_id(),
        "activeArrivals": active_arrivals,
        "activeCalls": active_calls,
    }


def _format_sse_frame(event_type: str, data: Dict[str, Any], event_id: Optional[int] = None) -> str:
    lines: List[str] = []
    if event_id is not None:
        lines.append(f"id: {int(event_id)}")
    lines.append(f"event: {event_type}")
    lines.append(f"data: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}")
    lines.append("")
    lines.append("")
    return "\n".join(lines)


def _is_stale_booking_end_warning_event(
    item: Dict[str, Any], now_utc: Optional[datetime] = None
) -> bool:
    if item.get("eventType") != "booking_end_warning":
        return False
    raw_created_at = item.get("createdAt")
    if not raw_created_at:
        return False
    try:
        created_at = datetime.fromisoformat(str(raw_created_at).rstrip("Z"))
        if created_at.tzinfo is not None:
            created_at = created_at.astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        return False
    ref_now = now_utc or datetime.utcnow()
    return created_at <= ref_now - timedelta(minutes=BOOKING_END_ALARM_GRACE_MINUTES)


async def stream_user_events(
    request: Any,
    last_event_id: int = 0,
    stream_timeout_seconds: Optional[float] = None,
    *,
    track_presence: bool = True,
) -> AsyncGenerator[str, None]:
    """Pool-safe async SSE generator that never holds a DB connection across awaits."""
    loop = asyncio.get_running_loop()
    waiter = asyncio.Event()
    waiter_entry = (loop, waiter)
    user_agent: Optional[str] = None
    if request is not None and hasattr(request, "headers") and request.headers is not None:
        try:
            user_agent = request.headers.get("user-agent")
        except Exception:
            user_agent = None
    device_label = _summarize_user_agent(user_agent)

    target_waiters = _user_sse_waiters if track_presence else _test_user_sse_waiters
    with _user_sse_lock:
        prev_count = len(_user_sse_waiters)
        target_waiters.add(waiter_entry)
        became_online = track_presence and prev_count == 0

    started_monotonic = time.monotonic()
    last_emit_monotonic = started_monotonic
    last_prune_monotonic = started_monotonic

    try:
        if became_online:
            try:
                await asyncio.to_thread(record_user_session_event, "online", "", device_label)
            except Exception:
                logger.exception("Failed to record user online SSE transition")

        snapshot = await asyncio.to_thread(build_user_active_snapshot)
        replay_watermark = int(snapshot["latestEventId"])
        cursor = int(last_event_id) if int(last_event_id) > 0 else replay_watermark
        yield _format_sse_frame("snapshot", snapshot, event_id=cursor if cursor > 0 else None)
        last_emit_monotonic = time.monotonic()

        while True:
            if request is not None and hasattr(request, "is_disconnected"):
                if await request.is_disconnected():
                    break

            events = await asyncio.to_thread(fetch_user_events_since, cursor)
            for item in events:
                event_id = int(item["eventId"])
                cursor = max(cursor, event_id)
                if event_id <= replay_watermark and bool(item.get("demoSandbox")):
                    continue
                if _is_stale_booking_end_warning_event(item):
                    continue
                item_alert_id = item.get("alertId")
                if track_presence and item_alert_id and str(item_alert_id).startswith("test-notif:"):
                    try:
                        await asyncio.to_thread(
                            mark_notification_test_delivered,
                            event_id,
                            str(item_alert_id),
                        )
                    except Exception:
                        logger.exception(
                            "Failed to mark notification test delivered for event_id=%s",
                            event_id,
                        )
                yield _format_sse_frame(str(item["eventType"]), item, event_id=cursor)
                last_emit_monotonic = time.monotonic()

            now_mono = time.monotonic()
            if stream_timeout_seconds is not None and (now_mono - started_monotonic) >= stream_timeout_seconds:
                break

            if (now_mono - last_emit_monotonic) >= SSE_KEEPALIVE_INTERVAL_SECONDS:
                yield ": keepalive\n\n"
                last_emit_monotonic = time.monotonic()

            if (now_mono - last_prune_monotonic) >= 3600.0:
                await asyncio.to_thread(prune_old_user_events)
                last_prune_monotonic = time.monotonic()

            wait_budget = SSE_POLL_FALLBACK_SECONDS
            if stream_timeout_seconds is not None:
                remaining = stream_timeout_seconds - (time.monotonic() - started_monotonic)
                if remaining <= 0:
                    break
                wait_budget = min(wait_budget, max(0.01, remaining))

            waiter.clear()
            try:
                await asyncio.wait_for(waiter.wait(), timeout=wait_budget)
            except asyncio.TimeoutError:
                pass
    finally:
        with _user_sse_lock:
            target_waiters.discard(waiter_entry)
            became_offline = track_presence and len(_user_sse_waiters) == 0
        if became_offline:
            try:
                record_user_session_event("offline", "", device_label)
            except Exception:
                logger.exception("Failed to record user offline SSE transition")


__all__ = [
    "USER_EVENT_RETENTION_DAYS",
    "SSE_KEEPALIVE_INTERVAL_SECONDS",
    "CALL_RING_TIMEOUT_SECONDS",
    "BOOKING_END_ALARM_GRACE_MINUTES",
    "AUDIBLE_USER_ALERT_EVENT_TYPES",
    "EXEMPT_USER_ALERT_EVENT_TYPES",
    "DEFAULT_STUN_URLS",
    "DEFAULT_VOICE_TRIGGER_PHRASE",
    "DEFAULT_VOICE_TRIGGER_MESSAGE_1",
    "DEFAULT_VOICE_TRIGGER_MESSAGE_2",
    "DEFAULT_ARRIVAL_QUICK_REPLIES",
    "redact_phone_numbers",
    "sanitize_user_payload",
    "hash_user_password",
    "verify_user_password",
    "load_user_app_config",
    "get_user_connection_count",
    "build_auth_device_label",
    "record_user_session_event",
    "record_user_login",
    "record_user_logout",
    "serialize_user_diagnostic_event",
    "record_user_diagnostic_event",
    "list_user_diagnostic_events",
    "public_user_settings_view",
    "save_user_app_config",
    "save_arrival_quick_replies",
    "save_voice_trigger_settings",
    "build_webrtc_ice_servers",
    "compute_frontend_build_id",
    "clear_android_update_manifest_cache",
    "get_android_update_metadata",
    "build_user_app_config_response",
    "is_within_scheduled_audio_window",
    "is_user_currently_with_client",
    "get_user_audio_suppression_reason",
    "publish_user_event",
    "prune_old_user_events",
    "serialize_notification_test_run",
    "mark_notification_test_delivered",
    "fetch_user_events_since",
    "build_user_active_snapshot",
    "stream_user_events",
]
