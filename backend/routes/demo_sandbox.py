"""Programmable Demo Sandbox API routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

try:
    from backend.core.database import db_session
    from backend.services.auth_service import resolve_request_identity
    from backend.services.demo_sandbox_service import (
        VALID_DEMO_SANDBOX_ACTIONS,
        get_demo_sandbox_status,
        run_demo_sandbox_action,
    )
except ImportError:
    from core.database import db_session
    from services.auth_service import resolve_request_identity
    from services.demo_sandbox_service import (
        VALID_DEMO_SANDBOX_ACTIONS,
        get_demo_sandbox_status,
        run_demo_sandbox_action,
    )

router = APIRouter()


class DemoSandboxRunInput(BaseModel):
    action: str


def _require_authenticated_user_or_admin(request: Request) -> str:
    role = getattr(request.state, "auth_role", None)
    if role in ("user", "admin"):
        return role
    identity = resolve_request_identity(request)
    if identity is not None and identity.role in ("user", "admin"):
        return identity.role
    raise HTTPException(status_code=401, detail="Authentication required.")


@router.get("/api/demo-sandbox/status")
def demo_sandbox_status(request: Request):
    """Return active [DEMO] sandbox counts and entity IDs."""
    _require_authenticated_user_or_admin(request)
    with db_session() as db:
        return get_demo_sandbox_status(db)


@router.post("/api/demo-sandbox/run")
def demo_sandbox_run(payload: DemoSandboxRunInput, request: Request):
    """Execute one of the 6 local-only Programmable Demo Sandbox actions."""
    _require_authenticated_user_or_admin(request)
    action = (payload.action or "").strip().lower()
    if action not in VALID_DEMO_SANDBOX_ACTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid demo sandbox action '{payload.action}'. Allowed actions: {', '.join(VALID_DEMO_SANDBOX_ACTIONS)}",
        )
    with db_session() as db:
        try:
            return run_demo_sandbox_action(db, action)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


__all__ = ["router", "demo_sandbox_status", "demo_sandbox_run"]
