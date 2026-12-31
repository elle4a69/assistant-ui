"""Authentication and health routes."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional, Tuple
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Body, HTTPException, Request, Response

try:
    from backend.core.config import AUTH_COOKIE_NAME, AUTH_PASSWORD, AUTH_USERNAME
    from backend.core.database import db_session
    from backend.schemas.domain import AdminLoginInput, LogoutMetadataInput
    from backend.services.auth_service import (
        _set_admin_session_cookie,
        _set_user_session_cookie,
        _valid_admin_credentials,
        _valid_test_user_credentials,
        _valid_user_credentials,
        resolve_request_identity,
        resolve_request_role,
    )
    from backend.services.notification_service import build_notification_url, send_notification
    from backend.services.user_service import (
        build_auth_device_label,
        record_user_diagnostic_event,
        record_user_login,
        record_user_logout,
    )
except ImportError:
    from core.config import AUTH_COOKIE_NAME, AUTH_PASSWORD, AUTH_USERNAME
    from core.database import db_session
    from schemas.domain import AdminLoginInput, LogoutMetadataInput
    from services.auth_service import (
        _set_admin_session_cookie,
        _set_user_session_cookie,
        _valid_admin_credentials,
        _valid_test_user_credentials,
        _valid_user_credentials,
        resolve_request_identity,
        resolve_request_role,
    )
    from services.notification_service import build_notification_url, send_notification
    from services.user_service import (
        build_auth_device_label,
        record_user_diagnostic_event,
        record_user_login,
        record_user_logout,
    )

logger = logging.getLogger(__name__)


def _dyn(name: str, fallback: Any = None) -> Any:
    import sys
    for mod_name in ("backend.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return fallback


router = APIRouter()


@router.get("/api/health")
def health_check():
    """Public process-readiness response used by Fly and deployment monitoring."""
    return {"status": "ok", "service": "assistant-ui"}


@router.get("/api/auth/status")
def admin_auth_status(request: Request, response: Response):
    auth_password = _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    if not auth_password:
        auth_username = str(_dyn("AUTH_USERNAME", AUTH_USERNAME) or "admin")
        return {"authenticated": True, "role": "admin", "username": auth_username, "canLogout": True}
    identity = resolve_request_identity(request)
    if identity and identity.role == "user":
        _set_user_session_cookie(response, request, is_test_user=identity.is_test_user)
        return {
            "authenticated": True,
            "role": "user",
            "username": identity.username,
            "canLogout": identity.can_logout,
        }
    if identity and identity.role == "admin":
        return {
            "authenticated": True,
            "role": "admin",
            "username": identity.username,
            "canLogout": identity.can_logout,
        }
    return {"authenticated": False, "role": None, "username": None, "canLogout": False}


def _extract_auth_client_meta(
    request: Request,
    payload: Optional[Any] = None,
) -> Tuple[str, Optional[str], Optional[str]]:
    raw_device = getattr(payload, "device", None) if payload is not None else None
    raw_app_version = getattr(payload, "appVersion", None) if payload is not None else None
    raw_os_version = getattr(payload, "osVersion", None) if payload is not None else None
    raw_install_id = getattr(payload, "installId", None) if payload is not None else None

    device = str(raw_device or request.headers.get("x-device-label") or "").strip() or None
    app_version = str(raw_app_version or request.headers.get("x-app-version") or "").strip()[:80] or None
    os_version = str(raw_os_version or request.headers.get("x-os-version") or "").strip()[:80] or None
    install_id = str(raw_install_id or request.headers.get("x-install-id") or "").strip()[:40] or None

    device_label = build_auth_device_label(
        request.headers.get("user-agent"),
        device=device,
        install_id=install_id,
    )
    return device_label, app_version, os_version


@router.post("/api/auth/login")
def admin_auth_login(
    payload: AdminLoginInput,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
):
    device_label, app_version, os_version = _extract_auth_client_meta(request, payload)
    if _valid_admin_credentials(payload.username, payload.password):
        _set_admin_session_cookie(response, request)
        auth_username = str(_dyn("AUTH_USERNAME", AUTH_USERNAME) or payload.username or "admin")
        try:
            with db_session() as db:
                record_user_diagnostic_event(
                    db,
                    event_type="login",
                    severity="info",
                    reason="ADMIN_LOGIN",
                    username=auth_username,
                    device=device_label,
                    app_version=app_version,
                    os_version=os_version,
                    detail=f"Admin {auth_username} logged in on {device_label}",
                )
        except Exception:
            logger.exception("Failed to record admin login diagnostic")
        return {"authenticated": True, "role": "admin", "username": auth_username, "canLogout": True}
    if _valid_test_user_credentials(payload.username, payload.password):
        _set_user_session_cookie(response, request, is_test_user=True)
        return {"authenticated": True, "role": "user", "username": payload.username, "canLogout": True}
    if _valid_user_credentials(payload.username, payload.password):
        _set_user_session_cookie(response, request, is_test_user=False)
        login_entry = None
        try:
            login_entry = record_user_login(
                payload.username,
                request.headers.get("user-agent"),
                device=device_label,
                app_version=app_version,
                os_version=os_version,
            )
        except Exception:
            logger.exception("Failed to record user login")
        resolved_device = (login_entry or {}).get("device") or device_label or "Unknown device"
        now_at = (login_entry or {}).get("at") or datetime.now(ZoneInfo("Australia/Hobart")).isoformat()
        background_tasks.add_task(
            send_notification,
            notification_type="user_login",
            title="User App Login",
            message=f"{payload.username} logged in ({resolved_device})",
            click_url=build_notification_url("/settings"),
            priority=2,
            dedupe_key=f"user-login:{now_at}",
        )
        return {"authenticated": True, "role": "user", "username": payload.username, "canLogout": False}
    raise HTTPException(status_code=401, detail="Incorrect username or password.")


@router.post("/api/auth/logout")
def admin_auth_logout(
    request: Request,
    response: Response,
    payload: Optional[LogoutMetadataInput] = Body(default=None),
):
    identity = resolve_request_identity(request)
    if identity and identity.role == "user" and not identity.can_logout:
        raise HTTPException(status_code=403, detail="User logout is disabled.")
    if identity and not identity.is_test_user:
        device_label, app_version, os_version = _extract_auth_client_meta(request, payload)
        if identity.role == "admin":
            try:
                with db_session() as db:
                    record_user_diagnostic_event(
                        db,
                        event_type="logout",
                        severity="info",
                        reason="ADMIN_LOGOUT",
                        username=identity.username,
                        device=device_label,
                        app_version=app_version,
                        os_version=os_version,
                        detail="Explicit logout by admin",
                    )
            except Exception:
                logger.exception("Failed to record admin logout diagnostic")
        elif identity.role == "user" and identity.can_logout:
            try:
                record_user_logout(
                    identity.username,
                    request.headers.get("user-agent"),
                    device=device_label,
                    app_version=app_version,
                    os_version=os_version,
                )
            except Exception:
                logger.exception("Failed to record user logout")
    cookie_name = _dyn("AUTH_COOKIE_NAME", AUTH_COOKIE_NAME)
    response.delete_cookie(cookie_name, path="/")
    return {"authenticated": False, "role": None, "username": None, "canLogout": False}


__all__ = [
    "router",
    "health_check",
    "admin_auth_status",
    "admin_auth_login",
    "admin_auth_logout",
]
