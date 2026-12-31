"""Operations AI, agent console, and realtime session routes."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime, timezone
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

try:
    from backend.core.database import get_db, SessionLocal
    from backend.core.utils import format_dt, _dyn
    from backend.core.state import _agent_run_tasks, _agent_start_lock
    from backend.core.clients import openai_client
    from backend.core.constants import AGENT_CONSOLE_PROTOCOL_VERSION
    from backend.models.domain import (
        OperationsAction, OperationsAgentRun, OperationsAgentEvent, OperationsChatMessage, SupportTicket,
    )
    from backend.schemas.domain import (
        CodingTaskCreateInput,
        CodingTaskDeployInput,
        OperationsChatInput,
        OperationsRealtimeTurnInput,
        OperationsRealtimeToolInput,
        OperationsVoiceToolInput,
        OperationsWorkerReportInput,
    )
    from backend.services.operations_service import (
        _serialize_agent_run,
        _serialize_agent_event,
        _serialize_coding_task,
        _build_agent_conversation_context,
        _create_agent_run,
        _run_agent_console,
        _stream_agent_run,
        _agent_websocket_authenticated,
        _agent_websocket_origin_allowed,
        _prune_agent_console_history,
        _agent_task_done,
        AgentConsoleBusyError,
        AgentConsoleError,
        agent_console_enabled,
        agent_console_max_steps,
        agent_console_total_timeout_seconds,
        build_operations_ai_memory_context,
        build_operations_ai_snapshot,
        create_operations_realtime_session,
        deploy_coding_task,
        ensure_operations_owner_working_style,
        execute_operations_tool,
        execute_operations_voice_tool,
        list_coding_tasks,
        list_operations_notifications,
        mark_all_operations_notifications_read,
        mark_operations_notification_read,
        operations_ai_instructions,
        operations_code_access_available,
        persist_operations_realtime_turn,
        propose_coding_task_release,
        requeue_coding_task,
        serialize_operations_chat_message,
        OPERATIONS_AI_TOOLS,
        _operations_claim_worker_task,
        _operations_execute_code_deployment,
        _operations_handle_worker_report,
        _operations_inspect_coding_task,
        _operations_start_coding_task,
    )
    from backend.services.business_assistant_service import (
        BUSINESS_ASSISTANT_TOOLS,
        business_assistant_instructions,
        execute_business_assistant_tool,
    )
except ImportError:
    from core.database import get_db, SessionLocal
    from core.utils import format_dt, _dyn
    from core.state import _agent_run_tasks, _agent_start_lock
    from core.clients import openai_client
    from core.constants import AGENT_CONSOLE_PROTOCOL_VERSION
    from models.domain import (
        OperationsAction, OperationsAgentRun, OperationsAgentEvent, OperationsChatMessage, SupportTicket,
    )
    from schemas.domain import (
        CodingTaskCreateInput,
        CodingTaskDeployInput,
        OperationsChatInput,
        OperationsRealtimeTurnInput,
        OperationsRealtimeToolInput,
        OperationsVoiceToolInput,
        OperationsWorkerReportInput,
    )
    from services.operations_service import (
        _serialize_agent_run,
        _serialize_agent_event,
        _serialize_coding_task,
        _build_agent_conversation_context,
        _create_agent_run,
        _run_agent_console,
        _stream_agent_run,
        _agent_websocket_authenticated,
        _agent_websocket_origin_allowed,
        _prune_agent_console_history,
        _agent_task_done,
        AgentConsoleBusyError,
        AgentConsoleError,
        agent_console_enabled,
        agent_console_max_steps,
        agent_console_total_timeout_seconds,
        build_operations_ai_memory_context,
        build_operations_ai_snapshot,
        create_operations_realtime_session,
        deploy_coding_task,
        ensure_operations_owner_working_style,
        execute_operations_tool,
        execute_operations_voice_tool,
        list_coding_tasks,
        list_operations_notifications,
        mark_all_operations_notifications_read,
        mark_operations_notification_read,
        operations_ai_instructions,
        operations_code_access_available,
        persist_operations_realtime_turn,
        propose_coding_task_release,
        requeue_coding_task,
        serialize_operations_chat_message,
        OPERATIONS_AI_TOOLS,
        _operations_claim_worker_task,
        _operations_execute_code_deployment,
        _operations_handle_worker_report,
        _operations_inspect_coding_task,
        _operations_start_coding_task,
    )
    from services.business_assistant_service import (
        BUSINESS_ASSISTANT_TOOLS,
        business_assistant_instructions,
        execute_business_assistant_tool,
    )

router = APIRouter()

@router.get("/api/settings/agent-console/runs")
def list_agent_console_runs(limit: int = Query(default=20, ge=1, le=50), db: Session = Depends(get_db)):
    runs = (
        db.query(OperationsAgentRun)
        .order_by(OperationsAgentRun.created_at.desc(), OperationsAgentRun.id.desc())
        .limit(limit)
        .all()
    )
    return {
        "enabled": agent_console_enabled(),
        "runs": [_serialize_agent_run(run) for run in runs],
    }


@router.get("/api/settings/agent-console/runs/{run_id}/events")
def list_agent_console_events(
    run_id: str,
    after: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    run = db.query(OperationsAgentRun).filter(OperationsAgentRun.id == run_id).first()
    if not run:
        raise HTTPException(status_code=404, detail="Operations Console run not found.")
    events = (
        db.query(OperationsAgentEvent)
        .filter(OperationsAgentEvent.run_id == run_id, OperationsAgentEvent.sequence > after)
        .order_by(OperationsAgentEvent.sequence.asc())
        .limit(500)
        .all()
    )
    return {"run": _serialize_agent_run(run), "events": [_serialize_agent_event(event) for event in events]}


@router.websocket("/ws/agent")
async def operations_agent_websocket(websocket: WebSocket):
    if not _agent_websocket_authenticated(websocket):
        await websocket.close(code=4401, reason="Admin authentication required.")
        return
    if not _agent_websocket_origin_allowed(websocket):
        await websocket.close(code=4403, reason="WebSocket origin rejected.")
        return

    await websocket.accept()
    await websocket.send_json({
        "type": "ready",
        "protocolVersion": AGENT_CONSOLE_PROTOCOL_VERSION,
        "enabled": agent_console_enabled(),
        "limits": {
            "maxSteps": agent_console_max_steps(),
            "actionTimeoutSeconds": 30,
            "totalTimeoutSeconds": agent_console_total_timeout_seconds(),
        },
    })
    try:
        payload = await asyncio.wait_for(websocket.receive_json(), timeout=30)
    except asyncio.TimeoutError:
        await websocket.send_json({
            "type": "error", "code": "handshake_timeout",
            "message": "No objective or run attachment was received.", "retryable": True,
        })
        await websocket.close(code=4408)
        return
    except (WebSocketDisconnect, ValueError):
        return
    if not isinstance(payload, dict):
        await websocket.send_json({
            "type": "error", "code": "invalid_request",
            "message": "The Operations Console request is invalid.", "retryable": True,
        })
        await websocket.close(code=4400)
        return

    message_type = str(payload.get("type") or "")
    try:
        after_sequence = max(0, min(1_000_000, int(payload.get("afterSequence") or 0)))
    except (TypeError, ValueError):
        after_sequence = 0
    if message_type == "start":
        if not agent_console_enabled():
            await websocket.send_json({
                "type": "error", "code": "console_unavailable",
                "message": "The Operations Coding Agent is not configured.", "retryable": False,
            })
            await websocket.close(code=1013)
            return
        try:
            run, created = await asyncio.to_thread(
                _create_agent_run,
                str(payload.get("requestId") or ""),
                str(payload.get("objective") or ""),
            )
        except AgentConsoleBusyError as exc:
            await websocket.send_json({
                "type": "error", "code": "run_busy",
                "message": str(exc), "retryable": True,
            })
            await websocket.close(code=4429)
            return
        except AgentConsoleError as exc:
            await websocket.send_json({
                "type": "error", "code": "invalid_request",
                "message": str(exc), "retryable": True,
            })
            await websocket.close(code=4400)
            return
        run_id = run.id
        if created:
            task = asyncio.create_task(_run_agent_console(run.id, run.objective, run.max_steps))
            _agent_run_tasks[run.id] = task
            task.add_done_callback(lambda completed, value=run.id: _agent_task_done(value, completed))
    elif message_type in {"attach", "resume"}:
        run_id = str(payload.get("runId") or "").strip()
        if not run_id:
            await websocket.send_json({
                "type": "error", "code": "invalid_request",
                "message": "A run ID is required to reconnect.", "retryable": False,
            })
            await websocket.close(code=4400)
            return
    else:
        await websocket.send_json({
            "type": "error", "code": "invalid_request",
            "message": "Start a new run or attach to an existing run.", "retryable": True,
        })
        await websocket.close(code=4400)
        return

    await _stream_agent_run(websocket, run_id, after_sequence)
    with contextlib.suppress(RuntimeError):
        await websocket.close(code=1000)


@router.post("/api/internal/operations/worker-claim")
def claim_operations_worker_task(
    request: Request,
    response: Response,
    task_id: Optional[str] = Query(default=None),
    kind: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    """Let one verified GitHub-hosted queue run claim an audited action."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.casefold() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="The GitHub worker identity was rejected.")
    response.headers["Cache-Control"] = "no-store"
    return _operations_claim_worker_task(
        db,
        token.strip(),
        preferred_task_id=task_id,
        preferred_kind=kind,
    )


@router.post("/api/internal/operations/worker-report")
def report_operations_worker_task(
    payload: OperationsWorkerReportInput,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Receive OIDC-authenticated incremental or terminal status reports from the GitHub worker."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.casefold() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="The GitHub worker identity was rejected.")
    response.headers["Cache-Control"] = "no-store"
    return _operations_handle_worker_report(db, token.strip(), payload)


@router.get("/api/settings/coding-tasks")
def get_coding_tasks(limit: int = Query(default=50, ge=1, le=100), db: Session = Depends(get_db)):
    return list_coding_tasks(db, limit=limit)


@router.post("/api/settings/coding-tasks")
def create_coding_task(payload: CodingTaskCreateInput, db: Session = Depends(get_db)):
    acceptance_test = (payload.acceptanceTest or "").strip() or "Run backend and frontend verification checks."
    started = _operations_start_coding_task(
        db,
        payload.title,
        payload.instructions,
        acceptance_test,
        queue_if_busy=True,
        conflict_key=payload.conflictKey,
        pre_approved_for_implementation=payload.preApprovedForImplementation,
        turbo_mode=payload.turboMode,
        created_by="owner",
    )
    if started.get("status") not in {"started", "queued"}:
        raise HTTPException(status_code=400, detail=started.get("reason") or "Could not start coding task.")
    task = db.get(OperationsAction, str(started.get("task_id") or ""))
    return {
        "status": started.get("status"),
        "task": _serialize_coding_task(db, task) if task else None,
        "result": started,
    }


@router.post("/api/settings/coding-tasks/{task_id}/propose-release")
def propose_coding_task_release_route(task_id: str, db: Session = Depends(get_db)):
    return propose_coding_task_release(db, task_id, actor="owner")


@router.post("/api/settings/coding-tasks/{task_id}/deploy")
def deploy_coding_task_route(task_id: str, payload: CodingTaskDeployInput, db: Session = Depends(get_db)):
    return deploy_coding_task(db, task_id, payload.confirmation, actor="owner")


@router.post("/api/settings/coding-tasks/{task_id}/requeue")
def requeue_coding_task_route(task_id: str, db: Session = Depends(get_db)):
    return requeue_coding_task(db, task_id, actor="owner")


@router.get("/api/settings/operations-notifications")
def get_operations_notifications(limit: int = Query(default=50, ge=1, le=100), db: Session = Depends(get_db)):
    return list_operations_notifications(db, limit=limit)


@router.post("/api/settings/operations-notifications/read-all")
def read_all_operations_notifications(db: Session = Depends(get_db)):
    return mark_all_operations_notifications_read(db)


@router.post("/api/settings/operations-notifications/{notification_id}/read")
def read_operations_notification(notification_id: str, db: Session = Depends(get_db)):
    return mark_operations_notification_read(db, notification_id)


@router.get("/api/settings/operations-chat/messages")
def get_operations_chat_messages(db: Session = Depends(get_db)):
    messages = (
        db.query(OperationsChatMessage)
        .order_by(OperationsChatMessage.created_at.desc(), OperationsChatMessage.id.desc())
        .limit(200)
        .all()
    )
    messages.reverse()
    return {"messages": [serialize_operations_chat_message(item) for item in messages]}


def _serialize_support_ticket(ticket: SupportTicket, *, include_details: bool = False) -> Dict[str, Any]:
    """Serialize only the customer-safe ticket record, never private worker payloads or logs."""
    result: Dict[str, Any] = {
        "id": ticket.id,
        "source": ticket.source,
        "category": ticket.category,
        "title": ticket.title,
        "affectedArea": ticket.affected_area,
        "status": ticket.status,
        "resolutionSummary": ticket.resolution_summary,
        "codingTaskId": ticket.coding_task_id,
        "deploymentActionId": ticket.deployment_action_id,
        "createdAt": ticket.created_at.isoformat() + "Z" if ticket.created_at else None,
        "updatedAt": ticket.updated_at.isoformat() + "Z" if ticket.updated_at else None,
    }
    if include_details:
        result.update({
            "observedBehavior": ticket.observed_behavior or "",
            "userImpact": ticket.user_impact or "",
            "evidence": ticket.evidence or "",
            "desiredOutcome": ticket.desired_outcome or None,
        })
    return result


@router.get("/api/settings/support-tickets")
def list_support_tickets(limit: int = Query(default=50, ge=1, le=100), db: Session = Depends(get_db)):
    """Owner-only ticket list without private engineering instructions or worker output."""
    tickets = (
        db.query(SupportTicket)
        .order_by(SupportTicket.updated_at.desc(), SupportTicket.id.desc())
        .limit(limit)
        .all()
    )
    result = []
    for ticket in tickets:
        if ticket.coding_task_id:
            _operations_inspect_coding_task(db, ticket.coding_task_id)
            db.refresh(ticket)
        deployment_state = None
        if ticket.deployment_action_id:
            action = db.get(OperationsAction, ticket.deployment_action_id)
            deployment_state = action.status if action else None
        result.append({**_serialize_support_ticket(ticket), "deploymentState": deployment_state})
    return {"tickets": result}


@router.get("/api/settings/support-tickets/{ticket_id}")
def get_support_ticket(ticket_id: str, db: Session = Depends(get_db)):
    """Return the full safe ticket submission to an authenticated administrator."""
    ticket = db.get(SupportTicket, ticket_id)
    if not ticket:
        raise HTTPException(status_code=404, detail="Support ticket not found.")
    if ticket.coding_task_id:
        _operations_inspect_coding_task(db, ticket.coding_task_id)
        db.refresh(ticket)
    deployment_state = None
    if ticket.deployment_action_id:
        action = db.get(OperationsAction, ticket.deployment_action_id)
        deployment_state = action.status if action else None
    return {"ticket": {**_serialize_support_ticket(ticket, include_details=True), "deploymentState": deployment_state}}


@router.post("/api/settings/support-tickets/{ticket_id}/deploy")
def approve_support_ticket_deployment(ticket_id: str, db: Session = Depends(get_db)):
    """A deliberate authenticated owner click is the final production-release authorisation."""
    ticket = db.get(SupportTicket, ticket_id)
    if not ticket or not ticket.deployment_action_id:
        raise HTTPException(status_code=404, detail="That support ticket has no deployment awaiting approval.")
    result = _operations_execute_code_deployment(
        db,
        ticket.deployment_action_id,
        f"deploy {ticket.deployment_action_id}",
    )
    if result.get("status") not in {"deployment_queued", "already_queued"}:
        raise HTTPException(status_code=409, detail=result.get("reason") or "The deployment could not be approved.")
    ticket.status = "deployment_in_progress"
    db.commit()
    return result


@router.post("/api/settings/operations-chat/messages")
def send_operations_chat_message(payload: OperationsChatInput, db: Session = Depends(get_db)):
    effective_openai_client = _dyn("openai_client", openai_client)
    if not effective_openai_client:
        raise HTTPException(status_code=503, detail="The operations AI is unavailable because OpenAI is not configured.")

    content = payload.message.strip()
    if not content:
        raise HTTPException(status_code=422, detail="Message cannot be empty.")

    ensure_operations_owner_working_style(db)
    user_message = OperationsChatMessage(role="user", content=content)
    db.add(user_message)
    db.commit()
    db.refresh(user_message)

    history = (
        db.query(OperationsChatMessage)
        .order_by(OperationsChatMessage.created_at.desc(), OperationsChatMessage.id.desc())
        .limit(60)
        .all()
    )
    history.reverse()
    model_input = [
        {"role": item.role, "content": item.content}
        for item in history
    ]
    instructions = business_assistant_instructions(
        build_operations_ai_snapshot(db),
        build_operations_ai_memory_context(db),
    )
    try:
        response = effective_openai_client.responses.create(
            model="gpt-5.6-terra",
            instructions=instructions,
            input=model_input,
            tools=BUSINESS_ASSISTANT_TOOLS,
            max_output_tokens=1200,
            store=False,
        )
        tool_round = 0
        while True:
            tool_calls = [
                item for item in (getattr(response, "output", None) or [])
                if getattr(item, "type", None) == "function_call"
            ]
            if not tool_calls:
                reply = (response.output_text or "").strip()
                break
            if tool_round >= 6:
                raise RuntimeError("Operations AI exceeded its tool-step limit")
            tool_round += 1
            model_input.extend({
                "type": "function_call",
                "call_id": item.call_id,
                "name": item.name,
                "arguments": item.arguments,
            } for item in tool_calls)
            for item in tool_calls:
                try:
                    arguments = json.loads(item.arguments or "{}")
                except (TypeError, json.JSONDecodeError):
                    arguments = {}
                result = execute_business_assistant_tool(
                    db,
                    item.name,
                    arguments,
                    content,
                    pre_approved=payload.preApprovedForImplementation,
                    turbo_mode=payload.turboMode,
                )
                model_input.append({
                    "type": "function_call_output",
                    "call_id": item.call_id,
                    "output": json.dumps(result, ensure_ascii=False),
                })
            response = effective_openai_client.responses.create(
                model="gpt-5.6-terra",
                instructions=instructions,
                input=model_input,
                tools=BUSINESS_ASSISTANT_TOOLS,
                max_output_tokens=1200,
                store=False,
            )
    except Exception as exc:
        print(f"Operations AI request failed: {type(exc).__name__}")
        raise HTTPException(status_code=502, detail="The operations AI could not answer right now.") from exc
    if not reply:
        raise HTTPException(status_code=502, detail="The operations AI returned an empty answer.")

    assistant_message = OperationsChatMessage(role="assistant", content=reply)
    db.add(assistant_message)
    db.commit()
    db.refresh(assistant_message)
    return {
        "userMessage": serialize_operations_chat_message(user_message),
        "assistantMessage": serialize_operations_chat_message(assistant_message),
        "capabilities": {
            "readOnly": False,
            "liveSnapshot": True,
            "codeAccess": False,
            "logAccess": True,
            "diagnosticTools": True,
            "messageSelfDiagnosis": True,
            "webSearch": True,
            "persistentMemory": True,
            "controlledActions": True,
            "businessAssistant": True,
            "codingTools": False,
            "requiresConfirmation": True,
        },
    }


@router.post("/api/settings/operations-chat/realtime")
async def start_operations_realtime_session(request: Request, db: Session = Depends(get_db)):
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().casefold()
    if content_type != "application/sdp":
        raise HTTPException(status_code=415, detail="Realtime voice requires an application/sdp offer.")
    raw_offer = await request.body()
    try:
        sdp = raw_offer.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail="The realtime session offer is invalid.") from exc
    ensure_operations_owner_working_style(db)
    answer = create_operations_realtime_session(
        sdp,
        build_operations_ai_snapshot(db),
        build_operations_ai_memory_context(db),
        _build_agent_conversation_context(
            db,
            current_run_id=f"realtime-{uuid.uuid4()}",
            max_chars=12_000,
        ),
        instructions_override=business_assistant_instructions(
            build_operations_ai_snapshot(db),
            build_operations_ai_memory_context(db),
            _build_agent_conversation_context(
                db,
                current_run_id=f"business-realtime-{uuid.uuid4()}",
                max_chars=12_000,
            ),
            voice_mode=True,
        ),
        tool_schemas_override=BUSINESS_ASSISTANT_TOOLS,
    )
    return Response(content=answer, media_type="application/sdp")


@router.post("/api/settings/operations-chat/realtime/turns")
def save_operations_realtime_turn(
    payload: OperationsRealtimeTurnInput,
    db: Session = Depends(get_db),
):
    return persist_operations_realtime_turn(payload, db)


@router.post("/api/settings/operations-chat/realtime/tool")
def run_operations_realtime_tool(
    payload: OperationsVoiceToolInput,
    db: Session = Depends(get_db),
):
    return execute_business_assistant_tool(db, payload.name, payload.arguments, "")


__all__ = [
    "router",
    "list_agent_console_runs",
    "list_agent_console_events",
    "operations_agent_websocket",
    "claim_operations_worker_task",
    "get_operations_chat_messages",
    "send_operations_chat_message",
    "start_operations_realtime_session",
    "save_operations_realtime_turn",
    "run_operations_realtime_tool",
]
