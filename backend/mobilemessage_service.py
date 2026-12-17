import base64
import json
import logging
import os
import re
import urllib.parse
import uuid
from typing import Any, Dict, List, Optional, Tuple

import requests
from requests.auth import HTTPBasicAuth

logger = logging.getLogger(__name__)

def redact_phone_numbers(text: Optional[str]) -> str:
    """Lazy leaf delegator so mobilemessage_service never triggers circular service imports at load time."""
    if not text:
        return ""
    try:
        from backend.services.user_service import redact_phone_numbers as _svc_redact
        return _svc_redact(text)
    except ImportError:
        try:
            from services.user_service import redact_phone_numbers as _svc_redact
            return _svc_redact(text)
        except ImportError:
            return re.sub(r"(?<!\w)\+?\d[\d\s().-]{6,14}\d(?!\w)", "[redacted-phone]", str(text))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PERSIST_DIR = "/data" if os.path.exists("/data") else BASE_DIR
CONFIG_PATH = os.path.join(PERSIST_DIR, "data", "mobilemessage.json")
API_BASE_URL = "https://api.mobilemessage.com.au/v1"
SMS_ACCOUNT_KEY = "primary"
ACCOUNT_KEYS = ("primary", "secondary")
_resolved_sender: Optional[str] = None


def normalize_sms_destination(to_phone: str) -> Optional[str]:
    """Return an E.164-style destination without '+', or None when malformed."""
    digits = re.sub(r"\D", "", to_phone or "")
    if digits.startswith("6104") and len(digits) == 12:
        digits = "614" + digits[4:]
    elif digits.startswith("04") and len(digits) == 10:
        digits = "61" + digits[1:]
    elif digits.startswith("4") and len(digits) == 9:
        digits = "61" + digits

    if digits.startswith("61") and not re.fullmatch(r"614\d{8}", digits):
        return None
    if not re.fullmatch(r"[1-9]\d{7,14}", digits):
        return None
    return digits


def _parse_gateway_seed_url(raw_url: str) -> tuple[str, str, str]:
    """Extract clean base URL and optional embedded user:password credentials."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return "", "", ""
    try:
        parsed = urllib.parse.urlsplit(cleaned)
        emb_user = urllib.parse.unquote(parsed.username) if parsed.username else ""
        emb_pass = urllib.parse.unquote(parsed.password) if parsed.password else ""
        netloc = parsed.hostname or ""
        if parsed.port:
            netloc += f":{parsed.port}"
        path = parsed.path.rstrip("/")
        for wakeup_suffix in ("/ping", "/wakeup", "/doorbell"):
            if path.lower().endswith(wakeup_suffix):
                path = path[: -len(wakeup_suffix)]
                break
        clean_url = urllib.parse.urlunsplit((parsed.scheme, netloc, path, "", "")) if parsed.scheme and netloc else cleaned
        return clean_url, emb_user, emb_pass
    except Exception:
        return cleaned, "", ""


def _normalize_sim_number(val: Any) -> Optional[int]:
    if val is None or val == "" or isinstance(val, bool):
        return None
    try:
        slot = int(val)
        return slot if 1 <= slot <= 3 else None
    except (TypeError, ValueError):
        return None


def _environment_config() -> Dict[str, Any]:
    primary_agw_url = os.getenv("ANDROID_SMS_GATEWAY_URL", "").strip()
    wakeup_seed_url = os.getenv("ANDROID_GATEWAY_WAKEUP_URL", "").strip()
    seed_url_source = primary_agw_url or wakeup_seed_url
    clean_url, emb_user, emb_pass = _parse_gateway_seed_url(seed_url_source)

    agw_user = (
        os.getenv("ANDROID_SMS_GATEWAY_USER", "").strip()
        or emb_user
        or os.getenv("ANDROID_GATEWAY_WAKEUP_USER", "").strip()
    )
    agw_pass = (
        os.getenv("ANDROID_SMS_GATEWAY_PASSWORD", "").strip()
        or emb_pass
        or os.getenv("ANDROID_GATEWAY_WAKEUP_PASSWORD", "").strip()
    )
    sim_slot = _normalize_sim_number(os.getenv("ANDROID_SMS_GATEWAY_SIM_NUMBER"))
    webhook_secret = os.getenv("ANDROID_SMS_GATEWAY_WEBHOOK_SECRET", "").strip()

    mm_user = os.getenv("MOBILEMESSAGE_USERNAME") or os.getenv("SMS_API_KEY", "")
    mm_pass = os.getenv("MOBILEMESSAGE_PASSWORD") or os.getenv("SMS_API_SECRET", "")
    mm_sender = os.getenv("MOBILEMESSAGE_SENDER") or os.getenv("SMS_SENDER_NUMBER", "")

    return {
        "outboundProvider": "android_gateway",
        "androidGatewayEnabled": True,
        "androidGatewayUrl": clean_url,
        "androidGatewayUsername": agw_user,
        "androidGatewayPassword": agw_pass,
        "androidGatewaySimNumber": sim_slot,
        "androidGatewayWebhookSecret": webhook_secret,
        "mobilemessageEnabled": True,
        "username": mm_user,
        "password": mm_pass,
        "sender": mm_sender,
        "enabled": True,
    }


def load_config() -> Dict[str, Any]:
    config = _environment_config()
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved.get("accounts"), dict):
                saved = saved["accounts"].get(SMS_ACCOUNT_KEY, {})
            if isinstance(saved, dict):
                config.update(saved)
                if "mobilemessageEnabled" not in saved and "enabled" in saved:
                    config["mobilemessageEnabled"] = bool(saved["enabled"])
        except Exception as e:
            print(f"Error loading mobilemessage.json: {e}")

    raw_provider = str(config.get("outboundProvider") or "android_gateway").strip().lower()
    config["outboundProvider"] = "mobilemessage" if raw_provider == "mobilemessage" else "android_gateway"
    config["androidGatewayEnabled"] = bool(config.get("androidGatewayEnabled", True))
    clean_url, emb_user, emb_pass = _parse_gateway_seed_url(str(config.get("androidGatewayUrl") or ""))
    config["androidGatewayUrl"] = clean_url
    config["androidGatewayUsername"] = str(config.get("androidGatewayUsername") or emb_user or "").strip()
    config["androidGatewayPassword"] = str(config.get("androidGatewayPassword") or emb_pass or "").strip()
    config["androidGatewaySimNumber"] = _normalize_sim_number(config.get("androidGatewaySimNumber"))
    config["androidGatewayWebhookSecret"] = str(config.get("androidGatewayWebhookSecret") or "").strip()

    mm_flag = bool(config.get("mobilemessageEnabled", config.get("enabled", False)))
    config["mobilemessageEnabled"] = mm_flag
    config["enabled"] = bool(
        mm_flag
        and config.get("username")
        and config.get("password")
    )
    return config


def load_accounts_config() -> Dict[str, Dict[str, Any]]:
    """Return account-scoped gateway settings for legacy dual-line consumers.

    The unified gateway remains the primary outbound configuration. A saved
    legacy ``accounts`` object is still honored so inbound routing and existing
    account-scoped data remain isolated during the gateway transition.
    """
    accounts: Dict[str, Dict[str, Any]] = {"primary": load_config()}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
            saved_accounts = saved.get("accounts") if isinstance(saved, dict) else None
            if isinstance(saved_accounts, dict):
                for key in ACCOUNT_KEYS:
                    value = saved_accounts.get(key)
                    if isinstance(value, dict):
                        if key == "primary":
                            merged = dict(accounts["primary"])
                            merged.update(value)
                            accounts[key] = merged
                        else:
                            accounts[key] = dict(value)
        except (OSError, ValueError):
            pass
    return accounts


def save_config(new_config: Dict[str, Any]) -> bool:
    """Persist the unified single-line SMS gateway configuration."""
    global _resolved_sender
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        tmp_path = f"{CONFIG_PATH}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(new_config, f, indent=2)
        os.replace(tmp_path, CONFIG_PATH)
        _resolved_sender = None
        return True
    except Exception as e:
        print(f"Error saving mobilemessage.json: {e}")
        return False


def matched_account_key_for_inbound_number(to_phone: str) -> Optional[str]:
    """Match MobileMessage inbound webhooks independently of outboundProvider."""
    destination = normalize_sms_destination(to_phone)
    if not destination:
        return None
    matches = []
    for key, config in load_accounts_config().items():
        mm_enabled = config.get("mobilemessageEnabled")
        if mm_enabled is None:
            mm_enabled = config.get("enabled", False)
        sender = normalize_sms_destination(str(config.get("sender", "")))
        if bool(mm_enabled) and bool(sender) and sender == destination:
            matches.append(key)
    return matches[0] if len(matches) == 1 else None


def account_key_for_inbound_number(to_phone: str) -> str:
    """Compatibility resolver. Live webhook routing performs strict matching."""
    matched = matched_account_key_for_inbound_number(to_phone)
    if matched:
        return matched
    return "primary"


def _resolve_sender(username: str, password: str, configured_sender: str) -> Optional[str]:
    global _resolved_sender
    if configured_sender:
        return configured_sender
    if _resolved_sender:
        return _resolved_sender
    try:
        response = requests.get(
            f"{API_BASE_URL}/senders",
            auth=HTTPBasicAuth(username, password),
            timeout=10,
        )
        if not response.ok:
            print(f"MobileMessage sender lookup failed ({response.status_code}).")
            return None
        senders = response.json().get("results", [])
        selected = next((item for item in senders if item.get("is_default")), None)
        selected = selected or (senders[0] if senders else None)
        resolved = selected.get("sender") if selected else None
        if resolved:
            _resolved_sender = resolved
        return resolved
    except Exception as exc:
        print(f"MobileMessage sender lookup exception: {type(exc).__name__}")
        return None


def _normalize_gateway_message_id(idempotency_key: Optional[str]) -> Optional[str]:
    """Normalize idempotency keys to a <=36-character canonical UUID for android-sms-gateway."""
    raw = (idempotency_key or "").strip()
    if not raw:
        return None
    if len(raw) <= 36:
        try:
            parsed = uuid.UUID(raw)
            if str(parsed).lower() == raw.lower():
                return str(parsed)
        except ValueError:
            pass
    return str(uuid.uuid5(uuid.NAMESPACE_URL, raw))


def _resolve_android_gateway_endpoint(base_url: str) -> str:
    trimmed = base_url.rstrip("/")
    lower = trimmed.lower()
    if lower.endswith("/message") or lower.endswith("/messages"):
        return trimmed
    if lower.endswith("/api/3rdparty/v1"):
        return f"{trimmed}/message"
    return f"{trimmed}/api/3rdparty/v1/message"


def _resolve_android_gateway_status_endpoint(base_url: str, message_id: str) -> str:
    trimmed = (base_url or "").strip().rstrip("/")
    lower = trimmed.lower()
    for suffix in (
        "/api/3rdparty/v1/messages",
        "/api/3rdparty/v1/message",
        "/api/3rdparty/v1",
        "/messages",
        "/message",
    ):
        if lower.endswith(suffix):
            trimmed = trimmed[: -len(suffix)].rstrip("/")
            break
    encoded_id = urllib.parse.quote(str(message_id or "").strip(), safe="")
    return f"{trimmed}/api/3rdparty/v1/messages/{encoded_id}"


def _is_non_message_wakeup_url(raw_url: str) -> bool:
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return False
    try:
        path = urllib.parse.urlsplit(cleaned).path.rstrip("/").lower()
    except Exception:
        path = cleaned.rstrip("/").lower()
    return not path.endswith("/message")


def _maybe_trigger_pending_wakeup(target_key: str) -> None:
    wakeup_url = os.getenv("ANDROID_GATEWAY_WAKEUP_URL", "").strip()
    if not _is_non_message_wakeup_url(wakeup_url):
        return
    try:
        try:
            from backend.services.relay_service import trigger_gateway_wakeup
        except ImportError:
            from services.relay_service import trigger_gateway_wakeup
        trigger_gateway_wakeup(
            force=False,
            target_key=target_key,
            cooldown_seconds=120.0,
        )
    except Exception:
        pass


def get_android_gateway_message_status(message_id: str, account_key: str = "primary") -> Dict[str, Any]:
    if account_key != SMS_ACCOUNT_KEY:
        return {"ok": False, "error": "Unknown SMS account"}

    clean_id = str(message_id or "").strip()
    if not clean_id:
        return {"ok": False, "error": "Missing gateway message ID"}

    cfg = load_config()
    raw_url = str(cfg.get("androidGatewayUrl") or "").strip()
    clean_url, emb_user, emb_pass = _parse_gateway_seed_url(raw_url)
    username = str(cfg.get("androidGatewayUsername") or emb_user or "").strip()
    password = str(cfg.get("androidGatewayPassword") or emb_pass or "").strip()
    if not clean_url or not username or not password:
        return {"ok": False, "error": "Android SMS Gateway is not configured"}

    endpoint = _resolve_android_gateway_status_endpoint(clean_url, clean_id)
    try:
        resp = requests.get(
            endpoint,
            auth=HTTPBasicAuth(username, password),
            timeout=10,
        )
        if resp.ok:
            data: Dict[str, Any] = {}
            try:
                parsed_json = resp.json()
                if isinstance(parsed_json, dict):
                    data = parsed_json
            except ValueError:
                data = {}
            top_state = str(data.get("state") or "").strip().lower()
            return {"ok": True, "state": top_state, "data": data}
        return {
            "ok": False,
            "error": f"HTTP {resp.status_code}: {redact_phone_numbers(resp.text)[:200]}",
        }
    except Exception as exc:
        return {"ok": False, "error": redact_phone_numbers(str(exc))}


def apply_gateway_dispatch_metadata(msg: Any, dispatch_result: Optional[Dict[str, Any]]) -> None:
    if msg is None or not isinstance(dispatch_result, dict):
        return
    if dispatch_result.get("status") != "success":
        return
    gateway_msg_id = str(dispatch_result.get("gatewayMessageId") or "").strip()
    if not gateway_msg_id:
        return
    msg.gateway_message_id = gateway_msg_id
    gateway_state = str(dispatch_result.get("gatewayState") or "").strip().lower()
    msg.delivery_status = gateway_state or None


def _parse_android_gateway_duplicate_id_conflict(
    resp: Any,
    msg_id: Optional[str],
) -> Optional[Dict[str, Any]]:
    """Treat HTTP 409 duplicate message ID on an idempotent send as already-accepted success."""
    if getattr(resp, "status_code", None) != 409 or not msg_id:
        return None
    data: Dict[str, Any] = {}
    try:
        parsed_json = resp.json()
        if isinstance(parsed_json, dict):
            data = parsed_json
    except ValueError:
        data = {}

    detail_parts = [
        str(data.get("message") or ""),
        str(data.get("error") or ""),
        str(data.get("detail") or ""),
        str(getattr(resp, "text", "") or ""),
    ]
    combined = " ".join(part for part in detail_parts if part).lower()
    if "already exists" not in combined and "same id" not in combined:
        return None

    logger.info(
        "Android SMS Gateway returned HTTP 409 duplicate message ID (%s); treating as idempotent already-accepted send.",
        msg_id,
    )
    return {
        "status": "success",
        "provider": "android_gateway",
        "gatewayState": "",
        "gatewayMessageId": msg_id,
        "already_exists": True,
        "idempotent_duplicate": True,
        "data": data,
    }


def _send_via_android_gateway(
    cfg: Dict[str, Any],
    clean_to: str,
    message: str,
    idempotency_key: Optional[str],
) -> Dict[str, Any]:
    if not cfg.get("androidGatewayEnabled", True):
        return {
            "status": "error",
            "provider": "android_gateway",
            "reason": "Android SMS Gateway is disabled",
        }

    raw_url = str(cfg.get("androidGatewayUrl") or "").strip()
    clean_url, emb_user, emb_pass = _parse_gateway_seed_url(raw_url)
    username = str(cfg.get("androidGatewayUsername") or emb_user or "").strip()
    password = str(cfg.get("androidGatewayPassword") or emb_pass or "").strip()

    if not clean_url or not username or not password:
        return {
            "status": "error",
            "provider": "android_gateway",
            "reason": "Android SMS Gateway is not configured",
        }

    endpoint = _resolve_android_gateway_endpoint(clean_url)
    payload: Dict[str, Any] = {
        "message": message,
        "phoneNumbers": [f"+{clean_to}"],
    }
    msg_id = _normalize_gateway_message_id(idempotency_key)
    if msg_id:
        payload["id"] = msg_id

    sim_slot = _normalize_sim_number(cfg.get("androidGatewaySimNumber"))
    if sim_slot is not None:
        payload["simNumber"] = sim_slot

    try:
        resp = requests.post(
            endpoint,
            json=payload,
            auth=HTTPBasicAuth(username, password),
            timeout=15,
        )
        if resp.status_code in (200, 201, 202):
            data: Dict[str, Any] = {}
            try:
                parsed_json = resp.json()
                if isinstance(parsed_json, dict):
                    data = parsed_json
            except ValueError:
                data = {}

            top_state = str(data.get("state") or "").strip().lower()
            gateway_msg_id = str(data.get("id") or payload.get("id") or "").strip()
            recipients = data.get("recipients")
            has_failed_recipient = isinstance(recipients, list) and any(
                isinstance(item, dict) and str(item.get("state") or "").strip().lower() == "failed"
                for item in recipients
            )
            if top_state == "failed" or has_failed_recipient:
                detail = redact_phone_numbers(json.dumps(data, ensure_ascii=True))
                return {
                    "status": "error",
                    "provider": "android_gateway",
                    "code": resp.status_code,
                    "detail": detail,
                }
            if top_state == "pending":
                target_key = f"pending_sms:{gateway_msg_id}" if gateway_msg_id else "pending_sms"
                _maybe_trigger_pending_wakeup(target_key)
            return {
                "status": "success",
                "provider": "android_gateway",
                "gatewayState": top_state,
                "gatewayMessageId": gateway_msg_id,
                "data": data,
            }
        duplicate_result = _parse_android_gateway_duplicate_id_conflict(resp, msg_id)
        if duplicate_result is not None:
            return duplicate_result
        return {
            "status": "error",
            "provider": "android_gateway",
            "code": resp.status_code,
            "detail": redact_phone_numbers(resp.text),
        }
    except Exception as exc:
        return {
            "status": "error",
            "provider": "android_gateway",
            "detail": redact_phone_numbers(str(exc)),
        }


def _send_via_mobilemessage(
    cfg: Dict[str, Any],
    clean_to: str,
    message: str,
    custom_sender: Optional[str],
    idempotency_key: Optional[str],
) -> Dict[str, Any]:
    username = str(cfg.get("username") or "").strip()
    password = str(cfg.get("password") or "").strip()
    mm_enabled = cfg.get("mobilemessageEnabled")
    if mm_enabled is None:
        mm_enabled = cfg.get("enabled", False)

    if not username or not password:
        return {
            "status": "error",
            "provider": "mobilemessage",
            "reason": "MobileMessage is not configured",
        }
    if not mm_enabled:
        return {
            "status": "error",
            "provider": "mobilemessage",
            "reason": "MobileMessage gateway is disabled",
        }

    configured_sender = str(cfg.get("sender", "")).strip()
    if custom_sender and configured_sender:
        requested_sender = normalize_sms_destination(custom_sender)
        expected_sender = normalize_sms_destination(configured_sender)
        if requested_sender != expected_sender:
            return {
                "status": "error",
                "provider": "mobilemessage",
                "reason": "Sender does not belong to the selected SMS account",
            }
    sender_id = _resolve_sender(
        username,
        password,
        (custom_sender or configured_sender).strip(),
    )
    if not sender_id:
        return {
            "status": "error",
            "provider": "mobilemessage",
            "reason": "No registered sender available",
        }

    payload_msg: Dict[str, Any] = {
        "to": clean_to,
        "message": message,
        "sender": sender_id,
    }
    headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None
    try:
        resp = requests.post(
            f"{API_BASE_URL}/messages",
            json={"messages": [payload_msg]},
            auth=HTTPBasicAuth(username, password),
            headers=headers,
            timeout=10,
        )
        if resp.ok:
            data = resp.json()
            results = data.get("results", [])
            accepted = bool(results) and all(item.get("status") == "success" for item in results)
            if accepted:
                return {"status": "success", "provider": "mobilemessage", "data": data}
            detail = redact_phone_numbers(json.dumps(data, ensure_ascii=True))
            return {"status": "error", "provider": "mobilemessage", "code": resp.status_code, "detail": detail}
        return {
            "status": "error",
            "provider": "mobilemessage",
            "code": resp.status_code,
            "detail": redact_phone_numbers(resp.text),
        }
    except Exception as exc:
        return {
            "status": "error",
            "provider": "mobilemessage",
            "detail": redact_phone_numbers(str(exc)),
        }


def send_sms(
    to_phone: str,
    message: str,
    custom_sender: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    account_key: str = "primary",
) -> Dict[str, Any]:
    if account_key != SMS_ACCOUNT_KEY:
        return {"status": "error", "reason": "Unknown SMS account"}

    clean_to = normalize_sms_destination(to_phone)
    if not clean_to:
        return {
            "status": "error",
            "reason": (
                "Invalid destination phone number. Use an Australian mobile in "
                "04xx xxx xxx or +614xx xxx xxx format."
            ),
        }

    cfg = load_config()
    provider = str(cfg.get("outboundProvider") or "android_gateway").strip().lower()
    if provider == "mobilemessage":
        return _send_via_mobilemessage(cfg, clean_to, message, custom_sender, idempotency_key)
    return _send_via_android_gateway(cfg, clean_to, message, idempotency_key)


def _send_via_android_gateway_mms(
    cfg: Dict[str, Any],
    clean_to: str,
    text: str,
    attachments: List[Dict[str, str]],
    idempotency_key: Optional[str],
) -> Dict[str, Any]:
    if not cfg.get("androidGatewayEnabled", True):
        return {
            "status": "error",
            "provider": "android_gateway",
            "reason": "Android SMS Gateway is disabled",
        }

    raw_url = str(cfg.get("androidGatewayUrl") or "").strip()
    clean_url, emb_user, emb_pass = _parse_gateway_seed_url(raw_url)
    username = str(cfg.get("androidGatewayUsername") or emb_user or "").strip()
    password = str(cfg.get("androidGatewayPassword") or emb_pass or "").strip()

    if not clean_url or not username or not password:
        return {
            "status": "error",
            "provider": "android_gateway",
            "reason": "Android SMS Gateway is not configured",
        }

    endpoint = _resolve_android_gateway_endpoint(clean_url)
    payload: Dict[str, Any] = {
        "phoneNumbers": [f"+{clean_to}"],
        "mmsMessage": {
            "text": text,
            "attachments": attachments,
        },
    }
    msg_id = _normalize_gateway_message_id(idempotency_key)
    if msg_id:
        payload["id"] = msg_id

    sim_slot = _normalize_sim_number(cfg.get("androidGatewaySimNumber"))
    if sim_slot is not None:
        payload["simNumber"] = sim_slot

    try:
        resp = requests.post(
            endpoint,
            json=payload,
            auth=HTTPBasicAuth(username, password),
            timeout=30,
        )
        if resp.status_code in (200, 201, 202):
            data: Dict[str, Any] = {}
            try:
                parsed_json = resp.json()
                if isinstance(parsed_json, dict):
                    data = parsed_json
            except ValueError:
                data = {}

            top_state = str(data.get("state") or "").strip().lower()
            gateway_msg_id = str(data.get("id") or payload.get("id") or "").strip()
            recipients = data.get("recipients")
            has_failed_recipient = isinstance(recipients, list) and any(
                isinstance(item, dict) and str(item.get("state") or "").strip().lower() == "failed"
                for item in recipients
            )
            if top_state == "failed" or has_failed_recipient:
                detail = redact_phone_numbers(json.dumps(data, ensure_ascii=True))
                return {
                    "status": "error",
                    "provider": "android_gateway",
                    "code": resp.status_code,
                    "detail": detail,
                }
            if top_state == "pending":
                target_key = f"pending_sms:{gateway_msg_id}" if gateway_msg_id else "pending_sms"
                _maybe_trigger_pending_wakeup(target_key)
            return {
                "status": "success",
                "provider": "android_gateway",
                "gatewayState": top_state,
                "gatewayMessageId": gateway_msg_id,
                "data": data,
            }
        duplicate_result = _parse_android_gateway_duplicate_id_conflict(resp, msg_id)
        if duplicate_result is not None:
            return duplicate_result
        return {
            "status": "error",
            "provider": "android_gateway",
            "code": resp.status_code,
            "detail": redact_phone_numbers(resp.text),
        }
    except Exception as exc:
        return {
            "status": "error",
            "provider": "android_gateway",
            "detail": redact_phone_numbers(str(exc)),
        }


def _prepare_mms_attachments(
    attachments: List[Dict[str, str]],
) -> Tuple[Optional[List[Dict[str, str]]], Optional[str]]:
    """Validate and resize/compress outbound MMS attachments without mutating caller inputs."""
    if not attachments:
        return [], None

    try:
        from backend.services.media_asset_service import (
            MMS_MAX_TOTAL_IMAGE_BYTES,
            ImageTooLargeError,
            UnsupportedImageError,
            optimize_mms_image_attachment,
        )
    except ImportError:
        from services.media_asset_service import (
            MMS_MAX_TOTAL_IMAGE_BYTES,
            ImageTooLargeError,
            UnsupportedImageError,
            optimize_mms_image_attachment,
        )

    per_budget = max(1, MMS_MAX_TOTAL_IMAGE_BYTES // len(attachments))
    prepared: List[Dict[str, str]] = []

    for att in attachments:
        if not isinstance(att, dict):
            return None, "Invalid MMS attachment data."
        raw_b64 = att.get("data")
        if not isinstance(raw_b64, str) or not raw_b64:
            return None, "Invalid MMS attachment data."
        try:
            raw_bytes = base64.b64decode(raw_b64, validate=True)
        except (ValueError, TypeError):
            return None, "Invalid MMS attachment data."

        try:
            out_bytes, out_ext, out_mime = optimize_mms_image_attachment(
                raw_bytes, max_bytes=per_budget
            )
        except (UnsupportedImageError, ImageTooLargeError) as exc:
            return None, str(exc)

        orig_name = str(att.get("name") or "attachment")
        stem, existing_ext = os.path.splitext(orig_name)
        orig_ext = existing_ext.lstrip(".").lower()
        new_ext = f".{out_ext}" if out_ext != orig_ext else (existing_ext or f".{out_ext}")
        prepared.append(
            {
                "contentType": out_mime,
                "name": (stem or "attachment") + new_ext,
                "data": base64.b64encode(out_bytes).decode("ascii"),
            }
        )

    total_bytes = sum(len(base64.b64decode(item["data"])) for item in prepared)
    if total_bytes > MMS_MAX_TOTAL_IMAGE_BYTES:
        return None, f"Total MMS attachment size exceeds {MMS_MAX_TOTAL_IMAGE_BYTES} bytes."

    return prepared, None


def send_mms(
    to_phone: str,
    text: str,
    attachments: List[Dict[str, str]],
    idempotency_key: Optional[str] = None,
    account_key: str = "primary",
) -> Dict[str, Any]:
    if account_key != SMS_ACCOUNT_KEY:
        return {"status": "error", "reason": "Unknown SMS account"}

    clean_to = normalize_sms_destination(to_phone)
    if not clean_to:
        return {
            "status": "error",
            "reason": (
                "Invalid destination phone number. Use an Australian mobile in "
                "04xx xxx xxx or +614xx xxx xxx format."
            ),
        }

    cfg = load_config()
    provider = str(cfg.get("outboundProvider") or "android_gateway").strip().lower()
    if provider == "mobilemessage":
        return {
            "status": "error",
            "provider": "mobilemessage",
            "reason": "MMS is not supported by MobileMessage; switch outbound provider to Android SMS Gateway.",
        }
    prepared_attachments, err = _prepare_mms_attachments(attachments)
    if err is not None or prepared_attachments is None:
        return {
            "status": "error",
            "provider": "android_gateway",
            "reason": err or "Invalid MMS attachment data.",
        }
    return _send_via_android_gateway_mms(cfg, clean_to, text, prepared_attachments, idempotency_key)


def delivery_error(result: Dict[str, Any]) -> Optional[str]:
    """Return a phone-scrubbed operator-facing error when the gateway did not accept the SMS."""
    if result.get("status") == "success":
        return None
    code = result.get("code")
    provider = result.get("provider")
    label = "Android SMS Gateway" if provider == "android_gateway" else "MobileMessage"
    reason = result.get("reason") or result.get("detail") or "Unknown gateway error"
    prefix = f"{label} HTTP {code}" if code else label
    return redact_phone_numbers(f"{prefix}: {reason}")
