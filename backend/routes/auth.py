"""Authentication and health routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

try:
    from backend.core.config import AUTH_COOKIE_NAME, AUTH_PASSWORD
    from backend.schemas.domain import AdminLoginInput
    from backend.services.auth_service import (
        _set_admin_session_cookie,
        _set_employee_session_cookie,
        _valid_admin_credentials,
        _valid_employee_credentials,
        resolve_request_role,
    )
except ImportError:
    from core.config import AUTH_COOKIE_NAME, AUTH_PASSWORD
    from schemas.domain import AdminLoginInput
    from services.auth_service import (
        _set_admin_session_cookie,
        _set_employee_session_cookie,
        _valid_admin_credentials,
        _valid_employee_credentials,
        resolve_request_role,
    )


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
    if role in {"admin", "employee"}:
        return {"authenticated": True, "role": role}
    return {"authenticated": False, "role": None}


@router.post("/api/auth/login")
def admin_auth_login(payload: AdminLoginInput, request: Request, response: Response):
    if _valid_admin_credentials(payload.username, payload.password):
        _set_admin_session_cookie(response, request)
        return {"authenticated": True, "role": "admin"}
    if _valid_employee_credentials(payload.username, payload.password):
        _set_employee_session_cookie(response, request)
        return {"authenticated": True, "role": "employee"}
    raise HTTPException(status_code=401, detail="Incorrect username or password.")


@router.post("/api/auth/logout")
def admin_auth_logout(response: Response):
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
