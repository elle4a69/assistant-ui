"""Authentication, role-based access control (RBAC), and authority context domain service module."""

from __future__ import annotations

import base64
import hashlib
import hmac
import inspect
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Tuple

from fastapi import Request, Response

try:
    from backend.core.config import (
        AUTH_COOKIE_NAME,
        AUTH_PASSWORD,
        AUTH_SESSION_MAX_AGE,
        AUTH_USERNAME,
        TEST_USER_PASSWORD,
        TEST_USER_USERNAME,
    )
    from backend.core.constants import (
        PORTAL_SPA_PATHS,
        PUBLIC_EXACT_PATHS,
    )
    from backend.core.clients import resolve_provider_context
    from backend.services.settings_service import _query_mentions_service_addons
    from backend.services.user_service import (
        load_user_app_config,
        verify_user_password,
    )
except ImportError:
    from core.config import (
        AUTH_COOKIE_NAME,
        AUTH_PASSWORD,
        AUTH_SESSION_MAX_AGE,
        AUTH_USERNAME,
        TEST_USER_PASSWORD,
        TEST_USER_USERNAME,
    )
    from core.constants import (
        PORTAL_SPA_PATHS,
        PUBLIC_EXACT_PATHS,
    )
    from core.clients import resolve_provider_context
    from services.settings_service import _query_mentions_service_addons
    from services.user_service import (
        load_user_app_config,
        verify_user_password,
    )


_USER_ARRIVAL_ROUTE_PATTERNS = (
    ("GET", re.compile(r"^/api/user/voice-trigger-settings$")),
    ("PUT", re.compile(r"^/api/user/voice-trigger-settings$")),
    ("GET", re.compile(r"^/api/employee/voice-trigger-settings$")),
    ("PUT", re.compile(r"^/api/employee/voice-trigger-settings$")),
    ("GET", re.compile(r"^/api/user/test-notifications/pending$")),
    ("GET", re.compile(r"^/api/employee/test-notifications/pending$")),
    ("POST", re.compile(r"^/api/user/test-notification-receipt/[^/]+/ack$")),
    ("POST", re.compile(r"^/api/employee/test-notification-receipt/[^/]+/ack$")),
    ("POST", re.compile(r"^/api/user/app-diagnostics$")),
    ("POST", re.compile(r"^/api/employee/app-diagnostics$")),
    ("PUT", re.compile(r"^/api/arrival/admin/quick-replies$")),
    ("POST", re.compile(r"^/api/arrival/admin/quick-replies/[0-5]/image$")),
    ("DELETE", re.compile(r"^/api/arrival/admin/quick-replies/[0-5]/image$")),
    ("GET", re.compile(r"^/api/arrival/admin/sessions$")),
    ("GET", re.compile(r"^/api/arrival/admin/sessions/[^/]+$")),
    ("POST", re.compile(r"^/api/arrival/admin/sessions/for-booking/[^/]+$")),
    ("POST", re.compile(r"^/api/arrival/admin/sessions/[^/]+/acknowledge$")),
    ("POST", re.compile(r"^/api/arrival/admin/sessions/[^/]+/ack-end-warning$")),
    ("POST", re.compile(r"^/api/arrival/admin/sessions/[^/]+/messages$")),
    ("POST", re.compile(r"^/api/arrival/admin/sessions/[^/]+/close$")),
    ("GET", re.compile(r"^/api/arrival/admin/sessions/[^/]+/call$")),
    ("POST", re.compile(r"^/api/arrival/admin/sessions/[^/]+/call/offer$")),
    ("POST", re.compile(r"^/api/arrival/admin/sessions/[^/]+/call/[^/]+/answer$")),
    ("POST", re.compile(r"^/api/arrival/admin/sessions/[^/]+/call/[^/]+/ice$")),
    ("POST", re.compile(r"^/api/arrival/admin/sessions/[^/]+/call/[^/]+/hangup$")),
    ("GET", re.compile(r"^/api/appointment-assistant/messages$")),
    ("POST", re.compile(r"^/api/appointment-assistant/messages$")),
    ("POST", re.compile(r"^/api/appointment-assistant/cases/[^/]+/action$")),
    ("POST", re.compile(r"^/api/appointment-assistant/alerts/ack$")),
    ("GET", re.compile(r"^/api/appointment-assistant/bookings/[^/]+/audit$")),
    ("GET", re.compile(r"^/api/appointment-assistant/information-requests$")),
    ("POST", re.compile(r"^/api/appointment-assistant/information-requests/[^/]+/respond$")),
    ("GET", re.compile(r"^/api/ui-agent/voice/providers$")),
    ("POST", re.compile(r"^/api/ui-agent/voice/openai/session$")),
    ("POST", re.compile(r"^/api/ui-agent/voice/tts$")),
    ("POST", re.compile(r"^/api/ui-agent/chat/stream$")),
    ("GET", re.compile(r"^/api/ui-agent/diagnostics$")),
    ("GET", re.compile(r"^/api/ui-agent/diagnostic-mode$")),
    ("PATCH", re.compile(r"^/api/ui-agent/diagnostic-mode$")),
    ("POST", re.compile(r"^/api/ui-agent/client-state$")),
    ("POST", re.compile(r"^/api/ui-agent/diagnostics/run$")),
    ("GET", re.compile(r"^/api/ui-agent/tickets$")),
    ("GET", re.compile(r"^/api/demo-sandbox/status$")),
    ("POST", re.compile(r"^/api/demo-sandbox/run$")),
)


_PUBLIC_QUICK_REPLY_IMAGE_RE = re.compile(r"^/api/public/arrival-quick-reply-image/[0-5]$")
_PUBLIC_ARRIVAL_CHAT_IMAGE_RE = re.compile(r"^/api/public/arrival-chat-image/[0-9a-fA-F-]{36}$")
_PUBLIC_LANDING_MEDIA_RE = re.compile(r"^/api/public/landing-media/(hero|gallery_[1-6]|video_[12])$")


def _is_public_arrival_image_path(path: str) -> bool:
    return bool(
        _PUBLIC_QUICK_REPLY_IMAGE_RE.fullmatch(path)
        or _PUBLIC_ARRIVAL_CHAT_IMAGE_RE.fullmatch(path)
    )


def _is_public_landing_media_path(path: str) -> bool:
    return bool(_PUBLIC_LANDING_MEDIA_RE.fullmatch(path))


def _dyn(name: str, fallback: Any = None) -> Any:
    """Resolve a symbol dynamically from sys.modules to support test monkeypatching."""
    import sys
    for mod_name in ("backend.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return fallback


def _valid_admin_credentials(username: str, password: str) -> bool:
    auth_password = _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    auth_username = _dyn("AUTH_USERNAME", AUTH_USERNAME)
    return bool(
        auth_password
        and hmac.compare_digest(username or "", auth_username)
        and hmac.compare_digest(password or "", auth_password)
    )


def _admin_hmac_key(auth_password: str) -> bytes:
    return f"admin:{auth_password}".encode("utf-8")


def _user_hmac_key(auth_password: str, password_hash: str) -> bytes:
    return f"user:{auth_password}:{password_hash}".encode("utf-8")


def _legacy_employee_hmac_key(auth_password: str, password_hash: str) -> bytes:
    return f"employee:{auth_password}:{password_hash}".encode("utf-8")


def _admin_session_token(expires_at: int) -> str:
    auth_password = _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    auth_username = _dyn("AUTH_USERNAME", AUTH_USERNAME)
    payload = f"admin:{auth_username}:{expires_at}"
    signature = hmac.new(
        _admin_hmac_key(auth_password),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}:{signature}".encode("utf-8")).decode("ascii")


def _valid_admin_session(token: str) -> bool:
    auth_password = _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    auth_username = _dyn("AUTH_USERNAME", AUTH_USERNAME)
    if not auth_password or not token:
        return False
    try:
        decoded = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return False

    parts = decoded.split(":")
    now_ts = int(datetime.now(timezone.utc).timestamp())
    if len(parts) == 4:
        role, username, expires_text, signature = parts
        if role != "admin":
            return False
        try:
            expires_at = int(expires_text)
        except ValueError:
            return False
        if expires_at <= now_ts:
            return False
        payload = f"admin:{username}:{expires_at}"
        expected = hmac.new(
            _admin_hmac_key(auth_password),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(username, auth_username) and hmac.compare_digest(signature, expected)

    if len(parts) == 3:
        username, expires_text, signature = parts
        try:
            expires_at = int(expires_text)
        except ValueError:
            return False
        if expires_at <= now_ts:
            return False
        payload = f"{username}:{expires_at}"
        expected = hmac.new(
            auth_password.encode("utf-8"),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(username, auth_username) and hmac.compare_digest(signature, expected)

    return False


def _valid_user_credentials(username: str, password: str) -> bool:
    auth_password = _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    auth_username = _dyn("AUTH_USERNAME", AUTH_USERNAME)
    if not auth_password or not username or not password:
        return False
    if hmac.compare_digest(username, auth_username):
        return False
    cfg_loader = _dyn("load_user_app_config", load_user_app_config)
    cfg = cfg_loader()
    if not cfg.get("userEnabled") or not cfg.get("userPasswordHash"):
        return False
    expected_user = str(cfg.get("userUsername") or "")
    if not expected_user or not hmac.compare_digest(username, expected_user):
        return False
    return verify_user_password(password, str(cfg["userPasswordHash"]))


def _user_session_token(expires_at: int) -> str:
    auth_password = _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    cfg_loader = _dyn("load_user_app_config", load_user_app_config)
    cfg = cfg_loader()
    usr_user = str(cfg.get("userUsername") or "user")
    usr_epoch = int(cfg.get("authEpoch") or 1)
    usr_hash = str(cfg.get("userPasswordHash") or "")
    payload = f"user:{usr_user}:{usr_epoch}:{expires_at}"
    signature = hmac.new(
        _user_hmac_key(auth_password, usr_hash),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}:{signature}".encode("utf-8")).decode("ascii")


def _valid_user_session(token: str) -> bool:
    auth_password = _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    auth_username = _dyn("AUTH_USERNAME", AUTH_USERNAME)
    if not auth_password or not token:
        return False
    cfg_loader = _dyn("load_user_app_config", load_user_app_config)
    cfg = cfg_loader()
    usr_hash = str(cfg.get("userPasswordHash") or "")
    usr_user = str(cfg.get("userUsername") or "")
    usr_epoch = int(cfg.get("authEpoch") or 1)
    if not cfg.get("userEnabled") or not usr_hash or not usr_user:
        return False
    if hmac.compare_digest(usr_user, auth_username):
        return False
    try:
        decoded = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8")
        role, username, epoch_text, expires_text, signature = decoded.split(":", 4)
        token_epoch = int(epoch_text)
        expires_at = int(expires_text)
    except (ValueError, UnicodeDecodeError):
        return False
    if role not in {"user", "employee"} or token_epoch != usr_epoch:
        return False
    if expires_at <= int(datetime.now(timezone.utc).timestamp()):
        return False
    payload = f"{role}:{username}:{token_epoch}:{expires_at}"
    hmac_key = (
        _user_hmac_key(auth_password, usr_hash)
        if role == "user"
        else _legacy_employee_hmac_key(auth_password, usr_hash)
    )
    expected = hmac.new(
        hmac_key,
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(username, usr_user) and hmac.compare_digest(signature, expected)


def _set_admin_session_cookie(response: Response, request: Request) -> None:
    forwarded_proto = request.headers.get("x-forwarded-proto", "")
    secure = request.url.scheme == "https" or forwarded_proto.lower() == "https"
    max_age = _dyn("AUTH_SESSION_MAX_AGE", AUTH_SESSION_MAX_AGE)
    cookie_name = _dyn("AUTH_COOKIE_NAME", AUTH_COOKIE_NAME)
    expires_at = int(datetime.now(timezone.utc).timestamp()) + max_age
    response.set_cookie(
        cookie_name,
        _admin_session_token(expires_at),
        max_age=max_age,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )


@dataclass(frozen=True)
class AuthIdentity:
    """Resolved authenticated identity with role, normalized username, logout policy, and test-user flag."""
    role: str
    username: str
    can_logout: bool
    is_test_user: bool = False


def _test_user_config() -> Optional[Tuple[str, str]]:
    """Return (username, password) when the isolated test-user account is enabled and non-colliding."""
    auth_password = _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    auth_username = str(_dyn("AUTH_USERNAME", AUTH_USERNAME) or "").strip()
    test_username = str(_dyn("TEST_USER_USERNAME", TEST_USER_USERNAME) or "").strip()
    test_password = str(_dyn("TEST_USER_PASSWORD", TEST_USER_PASSWORD) or "")
    if not auth_password or not test_username or not test_password:
        return None
    if test_username.lower() == auth_username.lower():
        return None
    cfg_loader = _dyn("load_user_app_config", load_user_app_config)
    cfg = cfg_loader() if callable(cfg_loader) else {}
    tori_username = str((cfg or {}).get("userUsername") or "").strip()
    if tori_username and test_username.lower() == tori_username.lower():
        return None
    return (test_username, test_password)


def _test_user_hmac_key(auth_password: str, test_password: str) -> bytes:
    return f"test_user:{auth_password}:{test_password}".encode("utf-8")


def _valid_test_user_credentials(username: str, password: str) -> bool:
    test_cfg = _test_user_config()
    if not test_cfg or not username or not password:
        return False
    expected_user, expected_pass = test_cfg
    return hmac.compare_digest(username, expected_user) and hmac.compare_digest(password, expected_pass)


def _test_user_session_token(expires_at: int) -> str:
    auth_password = _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    test_cfg = _test_user_config()
    if not auth_password or not test_cfg:
        raise ValueError("Test user session cannot be created when test user is disabled.")
    test_user, test_pass = test_cfg
    payload = f"test_user:{test_user}:1:{expires_at}"
    signature = hmac.new(
        _test_user_hmac_key(auth_password, test_pass),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}:{signature}".encode("utf-8")).decode("ascii")


def _valid_test_user_session(token: str) -> bool:
    auth_password = _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    test_cfg = _test_user_config()
    if not auth_password or not test_cfg or not token:
        return False
    test_user, test_pass = test_cfg
    try:
        decoded = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8")
        role, username, epoch_text, expires_text, signature = decoded.split(":", 4)
        token_epoch = int(epoch_text)
        expires_at = int(expires_text)
    except (ValueError, UnicodeDecodeError):
        return False
    if role != "test_user" or token_epoch != 1:
        return False
    if expires_at <= int(datetime.now(timezone.utc).timestamp()):
        return False
    payload = f"test_user:{username}:1:{expires_at}"
    expected = hmac.new(
        _test_user_hmac_key(auth_password, test_pass),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(username, test_user) and hmac.compare_digest(signature, expected)


def _set_user_session_cookie(response: Response, request: Request, *, is_test_user: bool = False) -> None:
    forwarded_proto = request.headers.get("x-forwarded-proto", "")
    secure = request.url.scheme == "https" or forwarded_proto.lower() == "https"
    max_age = _dyn("AUTH_SESSION_MAX_AGE", AUTH_SESSION_MAX_AGE)
    cookie_name = _dyn("AUTH_COOKIE_NAME", AUTH_COOKIE_NAME)
    expires_at = int(datetime.now(timezone.utc).timestamp()) + max_age
    token = _test_user_session_token(expires_at) if is_test_user else _user_session_token(expires_at)
    response.set_cookie(
        cookie_name,
        token,
        max_age=max_age,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )


def resolve_request_identity(request: Request) -> Optional[AuthIdentity]:
    """Return resolved AuthIdentity or None from session cookie or HTTP Basic auth."""
    cookie_name = _dyn("AUTH_COOKIE_NAME", AUTH_COOKIE_NAME)
    auth_username = str(_dyn("AUTH_USERNAME", AUTH_USERNAME) or "admin").strip() or "admin"
    token = request.cookies.get(cookie_name, "")
    if token:
        validate_admin_sess = _dyn("_valid_admin_session", _valid_admin_session)
        if callable(validate_admin_sess) and validate_admin_sess(token):
            return AuthIdentity(role="admin", username=auth_username, can_logout=True, is_test_user=False)
        validate_test_sess = _dyn("_valid_test_user_session", _valid_test_user_session)
        if callable(validate_test_sess) and validate_test_sess(token):
            test_cfg = _test_user_config()
            test_username = test_cfg[0] if test_cfg else str(_dyn("TEST_USER_USERNAME", TEST_USER_USERNAME) or "frank")
            return AuthIdentity(role="user", username=test_username, can_logout=True, is_test_user=True)
        validate_usr_sess = _dyn("_valid_user_session", _valid_user_session)
        if callable(validate_usr_sess) and validate_usr_sess(token):
            cfg_loader = _dyn("load_user_app_config", load_user_app_config)
            cfg = cfg_loader() if callable(cfg_loader) else {}
            usr_name = str((cfg or {}).get("userUsername") or "user").strip() or "user"
            return AuthIdentity(role="user", username=usr_name, can_logout=False, is_test_user=False)

    authorization = request.headers.get("Authorization", "")
    scheme, _, encoded = authorization.partition(" ")
    if scheme.lower() == "basic" and encoded:
        try:
            decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
            supplied_username, separator, supplied_password = decoded.partition(":")
            if separator:
                validate_admin_creds = _dyn("_valid_admin_credentials", _valid_admin_credentials)
                if callable(validate_admin_creds) and validate_admin_creds(supplied_username, supplied_password):
                    return AuthIdentity(role="admin", username=auth_username, can_logout=True, is_test_user=False)
                validate_test_creds = _dyn("_valid_test_user_credentials", _valid_test_user_credentials)
                if callable(validate_test_creds) and validate_test_creds(supplied_username, supplied_password):
                    test_cfg = _test_user_config()
                    test_username = test_cfg[0] if test_cfg else supplied_username
                    return AuthIdentity(role="user", username=test_username, can_logout=True, is_test_user=True)
                validate_usr_creds = _dyn("_valid_user_credentials", _valid_user_credentials)
                if callable(validate_usr_creds) and validate_usr_creds(supplied_username, supplied_password):
                    cfg_loader = _dyn("load_user_app_config", load_user_app_config)
                    cfg = cfg_loader() if callable(cfg_loader) else {}
                    usr_name = str((cfg or {}).get("userUsername") or supplied_username or "user").strip() or "user"
                    return AuthIdentity(role="user", username=usr_name, can_logout=False, is_test_user=False)
        except Exception:
            pass
    return None


def resolve_request_role(request: Request) -> Optional[str]:
    """Return 'admin', 'user', or None from session cookie or HTTP Basic auth."""
    identity = resolve_request_identity(request)
    return identity.role if identity else None


def is_admin_request(request: Request) -> bool:
    """Return True strictly when the request comes from an authenticated admin."""
    return resolve_request_role(request) == "admin"


def is_user_allowed_request(request: Request) -> bool:
    """Default-deny RBAC allowlist for authenticated user sessions."""
    path = request.url.path.rstrip("/") or "/"
    method = request.method.upper()

    if not path.startswith("/api/"):
        return method in {"GET", "HEAD"} and is_public_request(request)

    if method == "OPTIONS":
        return True

    if method in {"GET", "HEAD"} and (
        path in {"/api/public/provider-avatar", "/api/public/parking-image"}
        or _is_public_arrival_image_path(path)
        or _is_public_landing_media_path(path)
    ):
        return True

    if method == "GET" and path in {
        "/api/health",
        "/api/auth/status",
        "/api/calendar/bookings",
        "/api/calendar/freebusy",
        "/api/service-addons",
        "/api/settings/availability",
        "/api/settings/working-hours",
        "/api/user/app-config",
        "/api/user/events",
        "/api/employee/app-config",
        "/api/employee/events",
    }:
        return True

    if method == "POST" and path in {
        "/api/auth/login",
        "/api/auth/logout",
        "/api/settings/availability",
    }:
        return True

    for allowed_method, pattern in _USER_ARRIVAL_ROUTE_PATTERNS:
        if method == allowed_method and pattern.fullmatch(path):
            return True

    return False


def is_public_request(request: Request) -> bool:
    """Keep the public website, booking widget, arrival portal, and required integrations open."""
    path = request.url.path.rstrip("/") or "/"
    method = request.method.upper()

    public_exact_paths = _dyn("PUBLIC_EXACT_PATHS", PUBLIC_EXACT_PATHS)
    portal_spa_paths = _dyn("PORTAL_SPA_PATHS", PORTAL_SPA_PATHS)

    if path in public_exact_paths:
        return True
    if method == "GET" and path in portal_spa_paths:
        return True
    if path == "/v2" or path.startswith("/v2/"):
        return True
    if path == "/anon":
        return True
    if path.startswith("/images/") or path.startswith("/assets/"):
        return True
    if path.startswith("/a/") or path.startswith("/c/"):
        return True
    if (
        path in {
            "/api/arrival/activate",
            "/api/arrival/status",
            "/api/arrival/slots",
            "/api/arrival/reschedule",
            "/api/arrival/cancel",
        }
        or path.startswith("/api/arrival/client/")
    ):
        return True
    if path == "/api/v1/relay/telemetry" or path.startswith("/api/v1/relay/telemetry/"):
        return True

    if method in {"GET", "HEAD"} and (
        path in {"/api/public/provider-avatar", "/api/public/parking-image"}
        or _is_public_arrival_image_path(path)
        or _is_public_landing_media_path(path)
    ):
        return True

    if method == "GET" and path in {"/api/anon/content", "/api/anon/image"}:
        return True

    public_booking_api_paths = {
        "/api/services",
        "/api/service-addons",
        "/api/calendar/freebusy",
        "/api/calendar/bookings",
    }
    if method == "OPTIONS" and path in public_booking_api_paths:
        return True
    if method == "GET" and path in {
        "/api/services",
        "/api/service-addons",
        "/api/calendar/freebusy",
    }:
        return True
    if method == "POST" and path == "/api/calendar/bookings":
        return True

    return False


def build_authority_context(query: str, account_key: str, *, booking_or_availability: bool) -> str:
    """Assemble only the source classes permitted to influence a customer reply."""
    _res_provider = _dyn("resolve_provider_context", resolve_provider_context)
    _res_provider(account_key)
    if booking_or_availability:
        k_reason = _dyn("_knowledge_reason", None)
        if callable(k_reason):
            k_reason("knowledge_authority_overridden")
        header = (
            "[Authority matrix]\n"
            "Availability and time slots: current live calendar only.\n"
            "Service names, prices and durations: current account Settings catalogue only.\n"
            "Durable policy and FAQ knowledge is filtered to exclude prices, durations and availability."
        )
        parts = [header]
        get_live = _dyn("get_live_services_context", None)
        live_services = get_live(account_key) if callable(get_live) else ""
        if live_services:
            parts.append(live_services)
        get_live_vars = _dyn("get_live_business_variables_context", None)
        live_vars = ""
        if callable(get_live_vars):
            try:
                var_params = inspect.signature(get_live_vars).parameters
                has_var_kw = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in var_params.values()
                )
            except (ValueError, TypeError):
                var_params = {}
                has_var_kw = False
            if "include_service_addons" in var_params or has_var_kw:
                live_vars = get_live_vars(
                    include_service_addons=_query_mentions_service_addons(query)
                )
            else:
                live_vars = get_live_vars()
        if live_vars:
            parts.append(live_vars)
        build_biz = _dyn("build_business_context", None)
        if callable(build_biz):
            try:
                sig = inspect.signature(build_biz)
                params = sig.parameters
                has_var_kw = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
                )
            except (ValueError, TypeError):
                params = {}
                has_var_kw = False
            if "include_live_settings" in params or has_var_kw:
                biz_kwargs: dict[str, Any] = {"include_live_settings": False}
                if "account_key" in params or has_var_kw:
                    biz_kwargs["account_key"] = account_key
                safe_knowledge = build_biz(query, **biz_kwargs)
                if safe_knowledge:
                    parts.append(safe_knowledge)
        return "\n\n".join(parts)
    build_biz = _dyn("build_business_context", None)
    business_context = ""
    if callable(build_biz):
        business_context = (
            build_biz(query)
            if account_key == "primary"
            else build_biz(query, account_key=account_key)
        )
    return "[Authority matrix]\nDurable policy and wording: approved active knowledge only.\n\n" + business_context


__all__ = [
    "AuthIdentity",
    "_valid_admin_credentials",
    "_admin_session_token",
    "_valid_admin_session",
    "_set_admin_session_cookie",
    "_valid_user_credentials",
    "_user_session_token",
    "_valid_user_session",
    "_valid_test_user_credentials",
    "_test_user_session_token",
    "_valid_test_user_session",
    "_set_user_session_cookie",
    "resolve_request_identity",
    "resolve_request_role",
    "is_user_allowed_request",
    "is_public_request",
    "build_authority_context",
    "is_admin_request",
]
