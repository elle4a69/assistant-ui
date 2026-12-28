"""Settings, catalogue, business variables, and configuration service."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import inspect
import io
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python <3.9 fallback
    from backports.zoneinfo import ZoneInfo  # type: ignore

HOBART_TZ = ZoneInfo("Australia/Hobart")

try:
    from backend.core.config import (
        BASE_DIR, DATA_DIR, BUSINESS_VARIABLES_PATH, LINE_PROFILES_PATH,
        MESSAGE_UI_SETTINGS_PATH, QUICK_REPLIES_PATH,
        FIRST_CONTACT_AUTORESPONDER_PATH, FIRST_CONTACT_ACCOUNT_KEYS,
        DAILY_AGENT_NOTE_PATH,
        QUICK_REPLY_ACCOUNT_KEYS, QUICK_REPLY_DEFAULT_LABELS,
        MESSAGE_EXPORT_COLUMNS, FIRST_CONTACT_AUTORESPONDER_DEFAULT,
        BUSINESS_VARIABLE_DEFAULTS, CONVERSATIONAL_AI_ACCOUNT_KEYS,
        DEFAULT_CATCH_UP_LOOKBACK_DAYS,
    )
    from backend.core.constants import LINE_SERVICE_FILENAMES
    from backend.core.state import _quick_replies_lock
    from backend.core.utils import _safe_csv_cell, format_dt
    from backend.core.service_addons import service_addons_variable_value
    from backend.models.domain import Thread, Message, BlockedContact, BulkSmsOptOut
    from backend.core.clients import (
        load_line_profiles, canonical_phone_number, get_line_profile,
        resolve_provider_context, mobilemessage_service,
    )
    from backend.curator.authority import _knowledge_reason
except ImportError:
    from core.config import (
        BASE_DIR, DATA_DIR, BUSINESS_VARIABLES_PATH, LINE_PROFILES_PATH,
        MESSAGE_UI_SETTINGS_PATH, QUICK_REPLIES_PATH,
        FIRST_CONTACT_AUTORESPONDER_PATH, FIRST_CONTACT_ACCOUNT_KEYS,
        DAILY_AGENT_NOTE_PATH,
        QUICK_REPLY_ACCOUNT_KEYS, QUICK_REPLY_DEFAULT_LABELS,
        MESSAGE_EXPORT_COLUMNS, FIRST_CONTACT_AUTORESPONDER_DEFAULT,
        BUSINESS_VARIABLE_DEFAULTS, CONVERSATIONAL_AI_ACCOUNT_KEYS,
        DEFAULT_CATCH_UP_LOOKBACK_DAYS,
    )
    from core.constants import LINE_SERVICE_FILENAMES
    from core.state import _quick_replies_lock
    from core.utils import _safe_csv_cell, format_dt
    from core.service_addons import service_addons_variable_value
    from models.domain import Thread, Message, BlockedContact, BulkSmsOptOut
    from core.clients import (
        load_line_profiles, canonical_phone_number, get_line_profile,
        resolve_provider_context, mobilemessage_service,
    )
    from curator.authority import _knowledge_reason

logger = logging.getLogger(__name__)


def _dyn(name: str, fallback: Any = None) -> Any:
    """Resolve a symbol dynamically from sys.modules to support test monkeypatching."""
    import sys
    for mod_name in ("backend.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return fallback


def _line_services_path(account_key: str) -> str:
    data_dir = _dyn("DATA_DIR", DATA_DIR)
    return os.path.join(data_dir, LINE_SERVICE_FILENAMES[account_key])


def _service_addons_path() -> str:
    """Location of the add-on catalogue for the sole operator."""
    data_dir = _dyn("DATA_DIR", DATA_DIR)
    return os.path.join(data_dir, "service_addons.json")


def _service_line_key(service: Dict[str, Any]) -> str:
    return "primary"


def _read_service_catalogue(path: str) -> List[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _ensure_line_service_catalogues() -> None:
    primary_path = _line_services_path("primary")
    if os.path.exists(primary_path):
        return
    data_dir = _dyn("DATA_DIR", DATA_DIR)
    catalogues = [
        _read_service_catalogue(os.path.join(data_dir, filename))
        for filename in ("line_1_services.json", "services.json")
    ]
    services: List[Dict[str, Any]] = []
    seen = set()
    for catalogue in catalogues:
        for service in catalogue:
            normalized = {key: value for key, value in service.items() if key not in {"lineKey", "smsAccountKey"}}
            identity = str(normalized.get("id") or normalized.get("name") or "")
            if identity and identity not in seen:
                seen.add(identity)
                services.append(normalized)
    if not services:
        return
    os.makedirs(data_dir, exist_ok=True)
    temporary = f"{primary_path}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(services, handle, indent=2)
    os.replace(temporary, primary_path)


def load_line_services(account_key: str) -> List[Dict[str, Any]]:
    if account_key not in FIRST_CONTACT_ACCOUNT_KEYS:
        return []
    _ensure_line_service_catalogues()
    return _read_service_catalogue(_line_services_path(account_key))


def load_all_line_services() -> List[Dict[str, Any]]:
    return [service for key in FIRST_CONTACT_ACCOUNT_KEYS for service in load_line_services(key)]


def load_service_addons() -> List[Dict[str, Any]]:
    """Load optional extras for the sole operator."""
    return _read_service_catalogue(_service_addons_path())


def save_service_addons(addons: List[Dict[str, Any]]) -> None:
    """Atomically save the shared add-on catalogue."""
    path = _service_addons_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = f"{path}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(addons, handle, indent=2, ensure_ascii=False)
    os.replace(temporary, path)


def get_live_services_context(account_key: str = "primary") -> str:
    """Read the current Settings service catalogue for every AI reply.

    This intentionally avoids a cache: saving Settings should affect the very next
    conversation without a restart or a separate knowledge-base upload.
    """
    services = load_line_services(account_key)
    addons = load_service_addons()
    if not services and not addons:
        return ""

    summary_lines: List[str] = []
    rendered = ["[Live services and prices from Settings]"]
    for service in services:
        if not isinstance(service, dict):
            continue
        name = str(service.get("name", "")).strip()
        if not name:
            continue
        details = [name]
        service_id = str(service.get("id", "")).strip()
        if service_id:
            details.append(f"Booking service ID: {service_id}")
        price = service.get("price")
        if price is not None:
            details.append(f"Price: ${price}")
        duration = service.get("duration")
        show_duration = duration is not None and service.get("showDuration", True) is not False
        if show_duration:
            details.append(f"Duration: {duration} minutes")
        description = re.sub(
            r"\s+", " ", str(service.get("description", "")).strip()
        )
        if description:
            details.append(f"Description: {description}")
        rendered.append("\n".join(details))

        summary_label = f"{name} ({duration} mins)" if show_duration else name
        if price is not None:
            summary_lines.append(f"- {summary_label}: ${price}")
        else:
            summary_lines.append(f"- {summary_label}")

    if summary_lines:
        rendered.insert(1, "[Quick service & rate summary]\n" + "\n".join(summary_lines))

    if addons:
        rendered.append(
            "[Shared service add-ons — available to both SMS lines]\n"
            "These are optional extras to a base service, not standalone booking services."
        )
        for addon in addons:
            name = str(addon.get("name", "")).strip()
            if not name:
                continue
            details = [name]
            price = addon.get("price")
            if price is not None:
                details.append(f"Additional price: ${price}")
            duration = addon.get("duration")
            if duration:
                details.append(f"Additional time: {duration} minutes")
            description = re.sub(
                r"\s+", " ", str(addon.get("description", "")).strip()
            )
            if description:
                details.append(f"Description: {description}")
            rendered.append("\n".join(details))
    return "\n\n".join(rendered) if len(rendered) > 1 else ""


def load_business_variables() -> List[Dict[str, Any]]:
    bv_path = _dyn("BUSINESS_VARIABLES_PATH", BUSINESS_VARIABLES_PATH)
    default_meta = {d["key"]: d for d in BUSINESS_VARIABLE_DEFAULTS}
    if not os.path.exists(bv_path):
        raw_items = [dict(item) for item in BUSINESS_VARIABLE_DEFAULTS]
    else:
        try:
            with open(bv_path, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
            if not isinstance(saved, list):
                raw_items = [dict(item) for item in BUSINESS_VARIABLE_DEFAULTS]
            else:
                raw_items = saved
        except Exception as exc:
            print(f"Failed to load business variables: {exc}")
            raw_items = [dict(item) for item in BUSINESS_VARIABLE_DEFAULTS]

    # System-managed tokens are added to older saved catalogues without
    # changing the customer's existing variable values.
    if not any(str(item.get("key") or "").strip().lower() == "service_addons" for item in raw_items if isinstance(item, dict)):
        raw_items.append(next(dict(item) for item in BUSINESS_VARIABLE_DEFAULTS if item["key"] == "service_addons"))

    variables = []
    seen = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key", "")).strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9_]*", key) or key in seen:
            continue
        seen.add(key)

        meta = default_meta.get(key, {})
        label = str(item.get("label") or meta.get("label") or key.replace("_", " ").title()).strip()
        value = str(item.get("value", "")).strip()
        if key == "service_addons":
            value = service_addons_variable_value(_dyn("DATA_DIR", DATA_DIR))
        description = str(item.get("description") or meta.get("description") or f"Business detail for {label}").strip()
        is_required = bool(item.get("required") if "required" in item else meta.get("required", False))

        variables.append({
            "key": key,
            "token": f"{{{key}}}",
            "label": label,
            "value": value,
            "description": description,
            "required": is_required,
            "required_status": "required" if is_required else "optional",
            "readOnly": key == "service_addons",
        })
    return variables


def get_business_variable_values() -> Dict[str, str]:
    bv_path = _dyn("BUSINESS_VARIABLES_PATH", BUSINESS_VARIABLES_PATH)
    raw_vals = {
        item["key"]: item["value"]
        for item in load_business_variables()
        if item.get("value", "").strip()
    }
    website_val = raw_vals.get("website", "").strip() or raw_vals.get("booking_url", "").strip()
    if website_val:
        raw_vals["website"] = website_val
        raw_vals["booking_url"] = website_val

    if not os.path.exists(bv_path) and not raw_vals:
        default_public_url = (
            os.getenv("PUBLIC_APP_URL", "https://tori.passistant.biz").strip().rstrip("/")
            or "https://tori.passistant.biz"
        ) + "/"
        fallbacks = {
            "provider_name": "Tori",
            "suburb": "Melbourne",
            "website": default_public_url,
            "booking_url": default_public_url,
        }
        for k, v in fallbacks.items():
            if k not in raw_vals:
                raw_vals[k] = v

    return raw_vals


def get_line_business_variable_values(account_key: str) -> Dict[str, str]:
    """Add the selected line's identity fields without changing shared values."""
    fn = _dyn("get_line_business_variable_values", None)
    if callable(fn) and fn is not get_line_business_variable_values:
        return fn(account_key)
    try:
        from backend.core.clients import get_line_business_variable_values as _clients_glbvv
        return _clients_glbvv(account_key)
    except ImportError:
        from core.clients import get_line_business_variable_values as _clients_glbvv
        return _clients_glbvv(account_key)


def effective_line_user_prompt(account_key: str, shared_prompt: str) -> str:
    """Use an explicitly saved line prompt, falling back to the shared template."""
    fn = _dyn("effective_line_user_prompt", None)
    if callable(fn) and fn is not effective_line_user_prompt:
        return fn(account_key, shared_prompt)
    try:
        from backend.core.clients import effective_line_user_prompt as _clients_elup
        return _clients_elup(account_key, shared_prompt)
    except ImportError:
        from core.clients import effective_line_user_prompt as _clients_elup
        return _clients_elup(account_key, shared_prompt)


PRIVATE_PRE_BOOKING_VARIABLE_KEYS = frozenset({"street_address", "booking_arrival_notes"})
_SERVICE_ADDONS_QUERY_RE = re.compile(
    r"\b(?:add[\s-]*ons?|extras?|natural|bareback|raw|bb|unprotected)\b",
    re.IGNORECASE,
)
_VOLATILE_KNOWLEDGE_RE = re.compile(
    r"(?:"
    r"\$\s*\d"
    r"|\b\d+\s*(?:minutes?|mins?|hours?|hrs?)\b"
    r"|\b(?:booked\s+out|no\s+openings?|open\s+slots?|time\s+slots?)\b"
    r"|\b(?:available|free)\s+(?:at|on|from|until|till|after|before|today|tomorrow|tonight|now|later|this|next|mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?|\d)\b"
    r"|\b(?:today|tomorrow|tonight|this\s+(?:morning|afternoon|evening|week|weekend))\b.{0,24}\b(?:available|free|openings?|slots?)\b"
    r")",
    re.IGNORECASE,
)


def _query_mentions_service_addons(query: str) -> bool:
    return bool(_SERVICE_ADDONS_QUERY_RE.search(query or ""))


def get_live_business_variables_context(
    include_private_address: bool = False,
    *,
    include_service_addons: bool = False,
) -> str:
    variables = [
        item
        for item in load_business_variables()
        if item.get("value", "").strip()
        and (include_private_address or item.get("key") not in PRIVATE_PRE_BOOKING_VARIABLE_KEYS)
        and (include_service_addons or item.get("key") != "service_addons")
    ]
    if not variables:
        return ""
    rendered = ["[Authoritative business details from Settings]"]
    rendered.extend(f"{item['label']}: {item['value']}" for item in variables)
    return "\n".join(rendered)


def build_business_context(
    query: str,
    limit: int = 6,
    account_key: str = "primary",
    *,
    include_live_settings: bool = True,
) -> str:
    """Combine optional uploaded knowledge with authoritative live Settings."""
    try:
        from backend.services.knowledge_service import retrieve_knowledge_chunks, resolve_knowledge_template
    except ImportError:
        from services.knowledge_service import retrieve_knowledge_chunks, resolve_knowledge_template
    resolve_provider_context(account_key)
    output_parts = []
    matched_chunks = retrieve_knowledge_chunks(query, limit=limit, account_key=account_key)
    for result in matched_chunks:
        if result.get("type", "text") == "text":
            # Current prices, durations and availability are never learned
            # authorities. They must come from Settings or the live calendar.
            # This also protects legacy uploaded records that predate the
            # classification field.
            if _VOLATILE_KNOWLEDGE_RE.search(str(result.get("text") or "")):
                _knowledge_reason("knowledge_authority_overridden", str(result.get("id") or ""))
                continue
            # Learning templates may contain line/profile and semantic service
            # variables. Render them only for the receiving line before they
            # enter the model context; never leave historical template tokens
            # for the model to guess at.
            rendered = resolve_knowledge_template(str(result["text"]), account_key)
            if rendered is None:
                _knowledge_reason("knowledge_excluded_unresolved_template", str(result.get("id") or ""))
                continue
            output_parts.append(f"[Source: {result['source']}]\n{rendered}")

    if include_live_settings:
        fn_vars = _dyn("get_live_business_variables_context", get_live_business_variables_context)
        variables_context = ""
        if callable(fn_vars):
            try:
                var_params = inspect.signature(fn_vars).parameters
                has_var_kw = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in var_params.values()
                )
            except (ValueError, TypeError):
                var_params = {}
                has_var_kw = False
            if "include_service_addons" in var_params or has_var_kw:
                variables_context = fn_vars(
                    include_service_addons=_query_mentions_service_addons(query)
                )
            else:
                variables_context = fn_vars()
        if variables_context:
            output_parts.append(variables_context)

        fn_services = _dyn("get_live_services_context", get_live_services_context)
        services_context = fn_services(account_key) if callable(fn_services) else ""
        if services_context:
            output_parts.append(services_context)
        return "\n\n".join(output_parts) or "No relevant business records found."

    return "\n\n".join(output_parts)


def account_allows_conversational_ai(account_key: str) -> bool:
    """Allow AI only for configured SMS lines whose own responder is enabled."""
    if account_key not in CONVERSATIONAL_AI_ACCOUNT_KEYS:
        return False
    try:
        from backend.core.clients import get_line_profile
    except ImportError:
        from core.clients import get_line_profile
    return bool(get_line_profile(account_key).get("autoReplyEnabled", True))


def normalize_first_contact_autoresponder(config: Dict[str, Any]) -> Dict[str, Any]:
    normalized = dict(FIRST_CONTACT_AUTORESPONDER_DEFAULT)
    normalized.update(config)
    try:
        normalized["cooldownDays"] = max(1, min(3650, int(normalized.get("cooldownDays", 30))))
    except (TypeError, ValueError):
        normalized["cooldownDays"] = 30
    try:
        normalized["delaySeconds"] = max(0, min(3600, int(normalized.get("delaySeconds", 0))))
    except (TypeError, ValueError):
        normalized["delaySeconds"] = 0
    normalized["enabled"] = bool(normalized.get("enabled", False))
    normalized["message"] = str(normalized.get("message", "")).strip()
    return normalized


def load_first_contact_autoresponders() -> Dict[str, Dict[str, Any]]:
    ar_path = _dyn("FIRST_CONTACT_AUTORESPONDER_PATH", FIRST_CONTACT_AUTORESPONDER_PATH)
    accounts = {
        key: dict(FIRST_CONTACT_AUTORESPONDER_DEFAULT)
        for key in FIRST_CONTACT_ACCOUNT_KEYS
    }
    saved: Dict[str, Any] = {}
    if os.path.exists(ar_path):
        try:
            with open(ar_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                saved = loaded
        except Exception as e:
            print(f"Failed to read first-contact auto-responder settings: {e}")

    if isinstance(saved.get("accounts"), dict):
        for key in FIRST_CONTACT_ACCOUNT_KEYS:
            if isinstance(saved["accounts"].get(key), dict):
                accounts[key].update(saved["accounts"][key])
    elif saved:
        # The original single responder belongs to the original Tori account.
        accounts["primary"].update(saved)

    return {
        key: normalize_first_contact_autoresponder(config)
        for key, config in accounts.items()
    }


def load_first_contact_autoresponder(account_key: str = "primary") -> Dict[str, Any]:
    accounts = load_first_contact_autoresponders()
    return accounts.get(account_key, accounts["primary"])


def save_first_contact_autoresponders(accounts: Dict[str, Dict[str, Any]]) -> None:
    ar_path = _dyn("FIRST_CONTACT_AUTORESPONDER_PATH", FIRST_CONTACT_AUTORESPONDER_PATH)
    normalized = {
        key: normalize_first_contact_autoresponder(accounts.get(key, {}))
        for key in FIRST_CONTACT_ACCOUNT_KEYS
    }
    os.makedirs(os.path.dirname(ar_path), exist_ok=True)
    temp_path = f"{ar_path}.tmp"
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump({"accounts": normalized}, f, indent=2)
    os.replace(temp_path, ar_path)


def load_message_ui_settings() -> Dict[str, Any]:
    ui_path = _dyn("MESSAGE_UI_SETTINGS_PATH", MESSAGE_UI_SETTINGS_PATH)
    defaults = {
        "showMessageAvatars": True,
        "catchUpLookbackDays": DEFAULT_CATCH_UP_LOOKBACK_DAYS,
        "routineCodeDeploymentPreAuthorised": False,
    }
    if not os.path.exists(ui_path):
        return defaults
    try:
        with open(ui_path, "r", encoding="utf-8") as handle:
            saved = json.load(handle)
        if isinstance(saved, dict):
            try:
                raw_lookback_days = saved.get("catchUpLookbackDays", DEFAULT_CATCH_UP_LOOKBACK_DAYS)
                if isinstance(raw_lookback_days, bool):
                    raise ValueError
                if isinstance(raw_lookback_days, float) and not raw_lookback_days.is_integer():
                    raise ValueError
                lookback_days = int(raw_lookback_days)
                if not 1 <= lookback_days <= 30:
                    raise ValueError
            except (TypeError, ValueError):
                lookback_days = DEFAULT_CATCH_UP_LOOKBACK_DAYS
            return {
                "showMessageAvatars": bool(saved.get("showMessageAvatars", True)),
                "catchUpLookbackDays": lookback_days,
                "routineCodeDeploymentPreAuthorised": saved.get("routineCodeDeploymentPreAuthorised") is True,
            }
    except Exception:
        pass
    return defaults


def default_quick_replies() -> Dict[str, List[Dict[str, str]]]:
    return {
        account_key: [
            {"label": label, "content": ""}
            for label in QUICK_REPLY_DEFAULT_LABELS
        ]
        for account_key in QUICK_REPLY_ACCOUNT_KEYS
    }


def load_quick_replies() -> Dict[str, List[Dict[str, str]]]:
    qr_path = _dyn("QUICK_REPLIES_PATH", QUICK_REPLIES_PATH)
    defaults = default_quick_replies()
    if not os.path.exists(qr_path):
        return defaults
    try:
        with open(qr_path, "r", encoding="utf-8") as handle:
            saved = json.load(handle)
        accounts = saved.get("accounts", saved) if isinstance(saved, dict) else {}
        normalized: Dict[str, List[Dict[str, str]]] = {}
        for account_key in QUICK_REPLY_ACCOUNT_KEYS:
            account_items = accounts.get(account_key, []) if isinstance(accounts, dict) else []
            replies = []
            for index, fallback in enumerate(defaults[account_key]):
                item = account_items[index] if isinstance(account_items, list) and index < len(account_items) else {}
                label = str(item.get("label") or fallback["label"]).strip()[:8] if isinstance(item, dict) else fallback["label"]
                content = str(item.get("content") or "")[:4000] if isinstance(item, dict) else ""
                replies.append({"label": label or fallback["label"], "content": content})
            normalized[account_key] = replies
        return normalized
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return defaults


def save_quick_replies(replies: Dict[str, List[Dict[str, str]]]) -> None:
    qr_path = _dyn("QUICK_REPLIES_PATH", QUICK_REPLIES_PATH)
    os.makedirs(os.path.dirname(qr_path), exist_ok=True)
    temporary_path = f"{qr_path}.tmp"
    with open(temporary_path, "w", encoding="utf-8") as handle:
        json.dump({"accounts": replies}, handle, indent=2, ensure_ascii=False)
    os.replace(temporary_path, qr_path)


def load_public_webpage_enabled() -> bool:
    data_dir = _dyn("DATA_DIR", DATA_DIR)
    path = os.path.join(data_dir, "public_webpage.json")
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f).get("enabled", True)
        except Exception:
            pass
    return _dyn("PUBLIC_WEBPAGE_ENABLED", True)


def save_public_webpage_enabled(enabled: bool) -> None:
    data_dir = _dyn("DATA_DIR", DATA_DIR)
    path = os.path.join(data_dir, "public_webpage.json")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"enabled": enabled}, f, indent=2)
    except Exception as e:
        print(f"Failed to save public webpage setting: {e}")


DAILY_AGENT_NOTE_MAX_CHARS = 2000
DAILY_AGENT_NOTE_EXPIRES_PRESETS = frozenset({"end_of_today", "24h", "48h", "7d", "never"})


def _parse_daily_note_expiry_utc(raw_value: Optional[str]) -> Optional[datetime]:
    if not raw_value:
        return None
    text = str(raw_value).strip()
    if not text:
        return None
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=HOBART_TZ)
    return parsed.astimezone(timezone.utc)


def load_daily_agent_note() -> Dict[str, Any]:
    """Load the owner's temporary daily agent note and compute whether it is active."""
    path = _dyn("DAILY_AGENT_NOTE_PATH", DAILY_AGENT_NOTE_PATH)
    empty = {
        "note": "",
        "expiresAt": None,
        "updatedAt": None,
        "active": False,
    }
    if not os.path.exists(path):
        return empty
    try:
        with open(path, "r", encoding="utf-8") as handle:
            saved = json.load(handle)
    except (OSError, ValueError) as exc:
        logger.warning("Failed to load daily agent note from %s: %s", path, exc)
        return empty

    if not isinstance(saved, dict):
        return empty

    note = str(saved.get("note") or "")
    raw_expires_at = saved.get("expiresAt")
    expires_at = str(raw_expires_at).strip() if raw_expires_at else None
    raw_updated_at = saved.get("updatedAt")
    updated_at = str(raw_updated_at).strip() if raw_updated_at else None

    active = False
    if note.strip():
        if expires_at is None:
            active = True
        else:
            try:
                parsed_expires_at_utc = _parse_daily_note_expiry_utc(expires_at)
                active = (
                    parsed_expires_at_utc is not None
                    and datetime.now(timezone.utc) < parsed_expires_at_utc
                )
            except ValueError as exc:
                logger.warning("Invalid daily agent note expiresAt '%s': %s", expires_at, exc)
                active = False

    return {
        "note": note,
        "expiresAt": expires_at,
        "updatedAt": updated_at,
        "active": active,
    }


def save_daily_agent_note(
    note: str,
    expires_preset: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate and atomically persist the owner's temporary daily agent note."""
    cleaned_note = (note or "").strip()
    if len(cleaned_note) > DAILY_AGENT_NOTE_MAX_CHARS:
        raise ValueError(
            f"Daily agent note must be at most {DAILY_AGENT_NOTE_MAX_CHARS} characters."
        )

    normalized_preset = (expires_preset or "").strip()
    if normalized_preset and normalized_preset not in DAILY_AGENT_NOTE_EXPIRES_PRESETS:
        raise ValueError(
            f"Invalid expiresPreset '{expires_preset}'; expected one of: "
            "end_of_today, 24h, 48h, 7d, never."
        )

    now_hobart = datetime.now(HOBART_TZ)
    expires_at: Optional[str] = None
    if cleaned_note:
        if normalized_preset == "end_of_today":
            expires_at = now_hobart.replace(
                hour=23, minute=59, second=59, microsecond=0
            ).isoformat()
        elif normalized_preset == "24h":
            expires_at = (now_hobart + timedelta(hours=24)).isoformat()
        elif normalized_preset == "48h":
            expires_at = (now_hobart + timedelta(hours=48)).isoformat()
        elif normalized_preset == "7d":
            expires_at = (now_hobart + timedelta(days=7)).isoformat()
        else:
            expires_at = None

    payload = {
        "note": cleaned_note,
        "expiresAt": expires_at,
        "updatedAt": now_hobart.isoformat(),
    }

    path = _dyn("DAILY_AGENT_NOTE_PATH", DAILY_AGENT_NOTE_PATH)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = f"{path}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
    os.replace(temporary, path)
    return load_daily_agent_note()


def get_active_daily_agent_note_context() -> str:
    """Return the prompt injection block for the active daily note, or empty string."""
    data = load_daily_agent_note()
    if not data.get("active"):
        return ""
    return (
        "[Temporary Daily Note from Owner]\n"
        "Use this context naturally ONLY when relevant to what the customer asks or mentions "
        "(do not bring it up unprompted if unrelated):\n"
        + data["note"]
    )


def _parse_keyword_filter(raw: Optional[str]) -> list[str]:
    """Split comma/newline-delimited keywords into stripped, lowercased non-empty terms."""
    if not raw:
        return []
    return [part.strip().lower() for part in re.split(r"[,\r\n]+", raw) if part.strip()]


def _parse_hobart_date_bounds(
    start_date: Optional[str],
    end_date: Optional[str],
) -> tuple[Optional[datetime], Optional[datetime]]:
    """Parse YYYY-MM-DD bounds in Australia/Hobart into naive UTC [start, end_exclusive)."""
    def _parse_day(raw_value: Optional[str], label: str):
        if raw_value is None:
            return None
        cleaned = raw_value.strip()
        if not cleaned:
            return None
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
            raise ValueError(f"Invalid {label} '{raw_value}'; expected YYYY-MM-DD.")
        try:
            return datetime.strptime(cleaned, "%Y-%m-%d").date()
        except ValueError as exc:
            raise ValueError(f"Invalid {label} '{raw_value}'; expected YYYY-MM-DD.") from exc

    parsed_start = _parse_day(start_date, "startDate")
    parsed_end = _parse_day(end_date, "endDate")
    if parsed_start is not None and parsed_end is not None and parsed_start > parsed_end:
        raise ValueError("startDate must be on or before endDate.")

    start_utc = (
        datetime(parsed_start.year, parsed_start.month, parsed_start.day, 0, 0, 0, tzinfo=HOBART_TZ)
        .astimezone(timezone.utc)
        .replace(tzinfo=None)
        if parsed_start is not None
        else None
    )
    end_utc_exclusive = None
    if parsed_end is not None:
        next_day = parsed_end + timedelta(days=1)
        end_utc_exclusive = (
            datetime(next_day.year, next_day.month, next_day.day, 0, 0, 0, tzinfo=HOBART_TZ)
            .astimezone(timezone.utc)
            .replace(tzinfo=None)
        )
    return start_utc, end_utc_exclusive


def query_filtered_messages(
    db: Session,
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    include_keywords: Optional[str] = None,
    exclude_keywords: Optional[str] = None,
    sort_order: str = "asc",
    sms_account_key: Optional[str] = None,
) -> list[tuple[Message, Thread]]:
    """Query (Message, Thread) rows filtered by Hobart date bounds, keywords, account, and sort order."""
    if sort_order not in ("asc", "desc"):
        raise ValueError(f"Invalid sortOrder '{sort_order}'; expected 'asc' or 'desc'.")

    start_utc, end_utc_exclusive = _parse_hobart_date_bounds(start_date, end_date)
    include_terms = _parse_keyword_filter(include_keywords)
    exclude_terms = _parse_keyword_filter(exclude_keywords)

    query = db.query(Message, Thread).join(Thread, Thread.id == Message.thread_id)
    if start_utc is not None:
        query = query.filter(Message.at >= start_utc)
    if end_utc_exclusive is not None:
        query = query.filter(Message.at < end_utc_exclusive)
    if sms_account_key is not None:
        query = query.filter(Thread.sms_account_key == sms_account_key)

    if sort_order == "asc":
        query = query.order_by(Message.at.asc(), Message.id.asc())
    else:
        query = query.order_by(Message.at.desc(), Message.id.desc())

    rows = query.all()
    if not include_terms and not exclude_terms:
        return rows

    filtered: list[tuple[Message, Thread]] = []
    for message, thread in rows:
        text_lower = (message.text or "").lower()
        if include_terms and not any(term in text_lower for term in include_terms):
            continue
        if exclude_terms and any(term in text_lower for term in exclude_terms):
            continue
        filtered.append((message, thread))
    return filtered


def render_message_export_csv(
    db: Session,
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    include_keywords: Optional[str] = None,
    exclude_keywords: Optional[str] = None,
    sort_order: str = "asc",
) -> str:
    rows = query_filtered_messages(
        db,
        start_date=start_date,
        end_date=end_date,
        include_keywords=include_keywords,
        exclude_keywords=exclude_keywords,
        sort_order=sort_order,
    )
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(MESSAGE_EXPORT_COLUMNS)
    for message, thread in rows:
        direction = {
            "customer": "inbound",
            "agent": "outbound",
            "draft": "draft",
            "system": "system",
        }.get(message.role, message.role)
        writer.writerow(
            _safe_csv_cell(value)
            for value in (
                thread.sms_account_key,
                format_dt(message.at),
                direction,
                message.text,
                thread.id,
                thread.customer_phone,
            )
        )
    return output.getvalue()


def extract_filtered_bulk_recipients(
    db: Session,
    *,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    include_keywords: Optional[str] = None,
    exclude_keywords: Optional[str] = None,
    sort_order: str = "desc",
    sms_account_key: str = "primary",
) -> Dict[str, Any]:
    """Extract cleaned, deduplicated AU mobile bulk SMS recipients from filtered thread history."""
    if sort_order not in ("asc", "desc"):
        raise ValueError(f"Invalid sortOrder '{sort_order}'; expected 'asc' or 'desc'.")

    start_utc, end_utc_exclusive = _parse_hobart_date_bounds(start_date, end_date)
    include_terms = _parse_keyword_filter(include_keywords)
    exclude_terms = _parse_keyword_filter(exclude_keywords)

    query = (
        db.query(Message, Thread)
        .join(Thread, Thread.id == Message.thread_id)
        .filter(Thread.sms_account_key == sms_account_key)
    )
    if start_utc is not None:
        query = query.filter(Message.at >= start_utc)
    if end_utc_exclusive is not None:
        query = query.filter(Message.at < end_utc_exclusive)
    rows = query.order_by(Message.at.asc(), Message.id.asc()).all()

    mm = _dyn("mobilemessage_service", mobilemessage_service)
    grouped: Dict[str, list[Message]] = {}
    invalid_contacts: set[str] = set()

    for message, thread in rows:
        raw_phone = thread.customer_phone or ""
        normalized = mm.normalize_sms_destination(raw_phone) if mm is not None else None
        if not normalized:
            invalid_contacts.add(raw_phone.strip() or f"thread:{thread.id}")
            continue
        canonical_phone = canonical_phone_number(normalized)
        grouped.setdefault(canonical_phone, []).append(message)

    opted_out_phones = {
        canonical_phone_number(row[0])
        for row in db.query(BulkSmsOptOut.customer_phone)
        .filter(BulkSmsOptOut.sms_account_key == sms_account_key)
        .all()
        if row[0]
    }
    blocked_phones = {
        canonical_phone_number(row[0])
        for row in db.query(BlockedContact.customer_phone)
        .filter(BlockedContact.sms_account_key == sms_account_key)
        .all()
        if row[0]
    }

    excluded_opted_out = 0
    excluded_blocked = 0
    total_matched_messages = 0
    matched_entries: list[tuple[datetime, str, Dict[str, Any]]] = []

    for phone, messages in grouped.items():
        texts_lower = [(m.text or "").lower() for m in messages]
        if include_terms and not any(
            any(term in text_lower for term in include_terms)
            for text_lower in texts_lower
        ):
            continue
        if exclude_terms and any(
            any(term in text_lower for term in exclude_terms)
            for text_lower in texts_lower
        ):
            continue

        if phone in opted_out_phones:
            excluded_opted_out += 1
            continue
        if phone in blocked_phones:
            excluded_blocked += 1
            continue

        latest_msg = messages[-1]
        total_matched_messages += len(messages)
        matched_entries.append(
            (
                latest_msg.at,
                phone,
                {
                    "phone": phone,
                    "lastMessageAt": format_dt(latest_msg.at),
                    "messageCount": len(messages),
                    "sampleText": latest_msg.text or "",
                },
            )
        )

    matched_entries.sort(key=lambda item: (item[0], item[1]), reverse=(sort_order == "desc"))
    recipients = [entry for _, _, entry in matched_entries]

    return {
        "totalMatchedMessages": total_matched_messages,
        "totalCleanRecipients": len(recipients),
        "excludedOptedOut": excluded_opted_out,
        "excludedBlocked": excluded_blocked,
        "excludedInvalid": len(invalid_contacts),
        "recipients": recipients,
    }


__all__ = [
    "_line_services_path",
    "_service_addons_path",
    "_service_line_key",
    "_read_service_catalogue",
    "_ensure_line_service_catalogues",
    "load_line_services",
    "load_all_line_services",
    "load_service_addons",
    "save_service_addons",
    "get_live_services_context",
    "load_business_variables",
    "get_business_variable_values",
    "get_line_business_variable_values",
    "effective_line_user_prompt",
    "_query_mentions_service_addons",
    "get_live_business_variables_context",
    "build_business_context",
    "account_allows_conversational_ai",
    "normalize_first_contact_autoresponder",
    "load_first_contact_autoresponders",
    "load_first_contact_autoresponder",
    "save_first_contact_autoresponders",
    "load_message_ui_settings",
    "default_quick_replies",
    "load_quick_replies",
    "save_quick_replies",
    "query_filtered_messages",
    "render_message_export_csv",
    "extract_filtered_bulk_recipients",
    "load_public_webpage_enabled",
    "save_public_webpage_enabled",
    "load_daily_agent_note",
    "save_daily_agent_note",
    "get_active_daily_agent_note_context",
]
