"""Authentication and health routes."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response

try:
    from backend.core.config import AUTH_COOKIE_NAME, AUTH_PASSWORD
    from backend.schemas.domain import AdminLoginInput
    from backend.services.auth_service import (
        _set_admin_session_cookie,
        _set_user_session_cookie,
        _valid_admin_credentials,
        _valid_user_credentials,
        resolve_request_role,
    )
    from backend.services.notification_service import build_notification_url, send_notification
    from backend.services.user_service import (
        load_user_app_config,
        record_user_login,
        record_user_logout,
    )
except ImportError:
    from core.config import AUTH_COOKIE_NAME, AUTH_PASSWORD
    from schemas.domain import AdminLoginInput
    from services.auth_service import (
        _set_admin_session_cookie,
        _set_user_session_cookie,
        _valid_admin_credentials,
        _valid_user_credentials,
        resolve_request_role,
    )
    from services.notification_service import build_notification_url, send_notification
    from services.user_service import (
        load_user_app_config,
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
def admin_auth_status(request: Request):
    auth_password = _dyn("AUTH_PASSWORD", AUTH_PASSWORD)
    if not auth_password:
        return {"authenticated": True, "role": "admin"}
    role = resolve_request_role(request)
    if role in {"admin", "user"}:
        return {"authenticated": True, "role": role}
    return {"authenticated": False, "role": None}


@router.post("/api/auth/login")
def admin_auth_login(
    payload: AdminLoginInput,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
):
    if _valid_admin_credentials(payload.username, payload.password):
        _set_admin_session_cookie(response, request)
        return {"authenticated": True, "role": "admin"}
    if _valid_user_credentials(payload.username, payload.password):
        _set_user_session_cookie(response, request)
        login_entry = None
        try:
            login_entry = record_user_login(payload.username, request.headers.get("user-agent"))
        except Exception:
            logger.exception("Failed to record user login")
        device_label = (login_entry or {}).get("device") or "Unknown device"
        now_at = (login_entry or {}).get("at") or datetime.now(ZoneInfo("Australia/Hobart")).isoformat()
        background_tasks.add_task(
            send_notification,
            notification_type="user_login",
            title="User App Login",
            message=f"{payload.username} logged in ({device_label})",
            click_url=build_notification_url("/settings"),
            priority=2,
            dedupe_key=f"user-login:{now_at}",
        )
        return {"authenticated": True, "role": "user"}
    raise HTTPException(status_code=401, detail="Incorrect username or password.")


@router.post("/api/auth/logout")
def admin_auth_logout(request: Request, response: Response):
    role = resolve_request_role(request)
    if role == "user":
        try:
            cfg = load_user_app_config()
            record_user_logout(
                cfg.get("userUsername") or "user",
                request.headers.get("user-agent"),
            )
        except Exception:
            logger.exception("Failed to record user logout")
    cookie_name = _dyn("AUTH_COOKIE_NAME", AUTH_COOKIE_NAME)
    response.delete_cookie(cookie_name, path="/")
    return {"authenticated": False, "role": None}


__all__ = [
    "router",
    "health_check",
    "admin_auth_status",
    "admin_auth_login",
    "admin_auth_logout",
]
