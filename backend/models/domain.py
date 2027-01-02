"""SQLAlchemy domain ORM models leaf module.

Contains all database entity definitions.
This module MUST NOT import anything from `backend.main`, `main`, or any route module.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

try:
    from backend.core.database import Base
except ImportError:
    from core.database import Base


class Thread(Base):
    __tablename__ = "threads"
    __table_args__ = (
        UniqueConstraint("sms_account_key", "customer_phone", name="uq_threads_sms_account_phone"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    customer_phone = Column(String, nullable=False, index=True)
    sms_account_key = Column(String, default="primary", nullable=False, index=True)
    state = Column(String, default="auto-reply", nullable=False)  # auto-reply | needs-review | taken-over | escalated | resolved
    priority = Column(String, default="medium", nullable=False)  # low | medium | high
    assigned_agent_id = Column(String, nullable=True)
    sla_due_at = Column(DateTime, nullable=False)
    unread_count = Column(Integer, default=0, nullable=False)
    auto_reply_enabled = Column(Boolean, default=True, nullable=False)
    pinned = Column(Boolean, default=False, nullable=False)
    pending_slots = Column(Text, nullable=True)  # Legacy field; availability options are never retained.
    pending_booking = Column(Text, nullable=True)  # JSON proposal awaiting explicit customer confirmation
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    messages = relationship("Message", back_populates="thread", cascade="all, delete-orphan")
    notes = relationship("Note", back_populates="thread", cascade="all, delete-orphan")
    events = relationship("ThreadEvent", back_populates="thread", cascade="all, delete-orphan")


class BlockedContact(Base):
    __tablename__ = "blocked_contacts"
    __table_args__ = (
        UniqueConstraint("sms_account_key", "customer_phone", name="uq_blocked_contacts_account_phone"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    sms_account_key = Column(String, nullable=False, index=True)
    customer_phone = Column(String, nullable=False, index=True)
    blocked_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class Message(Base):
    __tablename__ = "messages"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    thread_id = Column(String, ForeignKey("threads.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String, nullable=False)  # customer | agent | system
    text = Column(Text, nullable=False)
    provider_message_id = Column(String, nullable=True)
    delivery_status = Column(String, nullable=True)
    gateway_message_id = Column(String, nullable=True)
    image_url = Column(String, nullable=True)
    at = Column(DateTime, default=datetime.utcnow, nullable=False)

    thread = relationship("Thread", back_populates="messages")


class OutboundSmsRetry(Base):
    """Durable, one-shot claim and outcome for an operator SMS retry."""
    __tablename__ = "outbound_sms_retries"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    source_message_id = Column(String, nullable=False, unique=True, index=True)
    retry_message_id = Column(String, nullable=False, unique=True)
    thread_id = Column(String, nullable=False, index=True)
    sms_account_key = Column(String, nullable=False)
    status = Column(String, nullable=False, default="claimed", index=True)
    error = Column(Text, nullable=True)
    gateway_message_id = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    completed_at = Column(DateTime, nullable=True)


class InboundWebhookReceipt(Base):
    """Atomic claim preventing a provider webhook from being processed twice."""
    __tablename__ = "inbound_webhook_receipts"

    provider_message_id = Column(String, primary_key=True)
    from_phone = Column(String, nullable=True)
    received_at = Column(DateTime, nullable=False)
    claimed_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class Note(Base):
    __tablename__ = "notes"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    thread_id = Column(String, ForeignKey("threads.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(String, nullable=False)
    text = Column(Text, nullable=False)
    at = Column(DateTime, default=datetime.utcnow, nullable=False)

    thread = relationship("Thread", back_populates="notes")


class ThreadEvent(Base):
    __tablename__ = "thread_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    thread_id = Column(String, ForeignKey("threads.id", ondelete="CASCADE"), nullable=False, index=True)
    type = Column(String, nullable=False)
    agent_id = Column(String, nullable=True)
    at = Column(DateTime, default=datetime.utcnow, nullable=False)
    meta = Column(Text, nullable=True)

    thread = relationship("Thread", back_populates="events")


class CalendarEvent(Base):
    __tablename__ = "calendar_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    summary = Column(String, nullable=False)
    customer_phone = Column(String, nullable=True)
    sms_account_key = Column(String, nullable=True, default="primary", index=True)
    thread_id = Column(String, nullable=True, index=True)
    start_time = Column(DateTime, nullable=False)
    end_time = Column(DateTime, nullable=False)
    status = Column(String, default="scheduled", nullable=False)
    notes = Column(Text, nullable=True)
    amount = Column(Integer, nullable=True)
    reschedule_count = Column(Integer, nullable=False, default=0)
    buffer_minutes = Column(Integer, nullable=False, default=0)
    show_duration = Column(Boolean, nullable=True, default=None)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ArrivalSession(Base):
    """Reusable customer arrival link with an idempotent check-in action."""
    __tablename__ = "arrival_sessions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    booking_id = Column(String, nullable=False, index=True)
    thread_id = Column(String, ForeignKey("threads.id", ondelete="SET NULL"), nullable=True, index=True)
    sms_account_key = Column(String, nullable=True, default="primary", index=True)
    invite_token_hash = Column(String, nullable=False, unique=True, index=True)
    client_token_hash = Column(String, nullable=True, unique=True, index=True)
    link_nonce = Column(String, nullable=True)
    arrival_event_id = Column(String, nullable=True, unique=True, index=True)
    status = Column(String, nullable=False, default="invited", index=True)
    expires_at = Column(DateTime, nullable=False, index=True)
    activated_at = Column(DateTime, nullable=True)
    room_details_sent_at = Column(DateTime, nullable=True)
    acknowledged_at = Column(DateTime, nullable=True, index=True)
    last_alert_at = Column(DateTime, nullable=True)
    next_alert_at = Column(DateTime, nullable=True, index=True)
    deferred_loud_alert_at = Column(DateTime, nullable=True, index=True)
    deferred_wait_msg_due_at = Column(DateTime, nullable=True, index=True)
    deferred_ai_reply_due_at = Column(DateTime, nullable=True, index=True)
    provider_manual_reply_at = Column(DateTime, nullable=True)
    followup_alert_at = Column(DateTime, nullable=True, index=True)
    followup_reason = Column(String(64), nullable=True)
    followup_alert_active = Column(Boolean, nullable=False, default=False)
    alert_count = Column(Integer, nullable=False, default=0)
    booking_end_alarm_at = Column(DateTime, nullable=True, index=True)
    booking_end_alarm_active = Column(Boolean, nullable=False, default=False)
    booking_end_alarm_acked_at = Column(DateTime, nullable=True)
    booking_end_alarm_count = Column(Integer, nullable=False, default=0)
    voice_guard_until = Column(DateTime, nullable=True, index=True)
    closed_at = Column(DateTime, nullable=True)
    client_last_seen_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_activity_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class ArrivalChatMessage(Base):
    __tablename__ = "arrival_chat_messages"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id = Column(String, ForeignKey("arrival_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    sender = Column(String, nullable=False)
    text = Column(Text, nullable=False)
    image_url = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class ArrivalCallSession(Base):
    """Ephemeral anonymized WebRTC voice call signaling session bound to an ArrivalSession."""
    __tablename__ = "arrival_call_sessions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    arrival_session_id = Column(
        String,
        ForeignKey("arrival_sessions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    caller = Column(String, nullable=False)
    status = Column(String, nullable=False, default="ringing", index=True)
    offer_sdp = Column(Text, nullable=False)
    answer_sdp = Column(Text, nullable=True)
    client_candidates_json = Column(Text, nullable=False, default="[]")
    provider_candidates_json = Column(Text, nullable=False, default="[]")
    sms_wake_sent = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    answered_at = Column(DateTime, nullable=True)
    ended_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class UserAppEvent(Base):
    """Durable phone-scrubbed SSE event ledger for the User App."""
    __tablename__ = "user_app_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_type = Column(String, nullable=False, index=True)
    alert_id = Column(String, nullable=True, index=True)
    payload_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class UserAppDiagnosticEvent(Base):
    """Durable phone-scrubbed crash, OS exit reason, WebView error, and auth event log for the User App."""
    __tablename__ = "user_app_diagnostic_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    event_type = Column(String, nullable=False, index=True)
    severity = Column(String, default="info", nullable=False)
    reason = Column(String, nullable=True)
    detail = Column(Text, nullable=True)
    username = Column(String, nullable=True)
    device = Column(String, nullable=True)
    app_version = Column(String, nullable=True)
    os_version = Column(String, nullable=True)
    occurred_at = Column(DateTime, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class UserNotificationTestRun(Base):
    """Persistent ledger for Admin Settings phone notification test triggers and live delivery/ack receipts."""
    __tablename__ = "user_notification_test_runs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    event_type = Column(String, nullable=False, index=True)
    alert_id = Column(String, nullable=False, index=True)
    user_app_event_id = Column(Integer, nullable=True, index=True)
    simulate_in_booking = Column(Boolean, nullable=False, default=False)
    bypass_quiet_rules = Column(Boolean, nullable=False, default=False)
    status = Column(String, nullable=False, default="sent", index=True)  # queued | sent | suppressed | delivered_to_phone | acknowledged_on_phone | declined_by_user | cancelled_by_decline
    suppression_reason = Column(String, nullable=True)
    ack_mode = Column(String, nullable=True)  # popup_only | popup_and_audio | accepted | declined | None
    sequence_id = Column(String, nullable=True, index=True)
    step_index = Column(Integer, nullable=True)
    step_total = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    delivered_at = Column(DateTime, nullable=True)
    acknowledged_at = Column(DateTime, nullable=True)


class PushSubscription(Base):
    """An admin device authorized to receive operational Web Push alerts."""
    __tablename__ = "push_subscriptions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    endpoint = Column(Text, nullable=False, unique=True)
    p256dh = Column(Text, nullable=False)
    auth = Column(Text, nullable=False)
    user_agent = Column(Text, nullable=True)
    active = Column(Boolean, nullable=False, default=True, index=True)
    failure_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_success_at = Column(DateTime, nullable=True)


class NotificationDelivery(Base):
    """One durable claim for an externally visible operational alert.

    The row intentionally records only a stable application event key and type;
    notification bodies can contain customer information and do not belong in a
    delivery ledger.
    """
    __tablename__ = "notification_deliveries"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    dedupe_key = Column(String, nullable=False, unique=True, index=True)
    notification_type = Column(String, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class OperationsChatMessage(Base):
    """Persistent, admin-only conversation with the operations adviser."""
    __tablename__ = "operations_chat_messages"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    role = Column(String, nullable=False)  # user | assistant
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class OperationsAction(Base):
    """Audited, narrowly scoped maintenance action proposed by Operations AI."""
    __tablename__ = "operations_actions"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    action_type = Column(String, nullable=False)
    payload = Column(Text, nullable=False, default="{}")
    reason = Column(Text, nullable=False)
    status = Column(String, nullable=False, default="pending")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    executed_at = Column(DateTime, nullable=True)


class OperationsNotification(Base):
    """Durable operational notification for coding task and deployment lifecycle transitions."""
    __tablename__ = "operations_notifications"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    task_id = Column(String, nullable=False, index=True)
    event_type = Column(String, nullable=False)
    title = Column(String, nullable=False)
    message = Column(Text, nullable=False)
    severity = Column(String, default="info", nullable=False)
    read_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class SupportTicket(Base):
    """A customer-safe request with an optional private engineering hand-off.

    The ticket deliberately stores the customer-facing problem separately from
    the coding runner's action payload.  That lets a future customer portal
    expose status without ever exposing branch names, commits, worker logs, or
    other implementation detail.
    """
    __tablename__ = "support_tickets"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    source = Column(String, nullable=False, default="business_assistant", index=True)
    category = Column(String, nullable=False, default="bug", index=True)
    title = Column(String, nullable=False)
    observed_behavior = Column(Text, nullable=False)
    affected_area = Column(String, nullable=False)
    user_impact = Column(Text, nullable=False)
    evidence = Column(Text, nullable=False, default="")
    # Nullable so tickets created before this field was persisted remain readable.
    desired_outcome = Column(Text, nullable=True)
    status = Column(String, nullable=False, default="received", index=True)
    coding_task_id = Column(String, nullable=True, index=True)
    deployment_action_id = Column(String, nullable=True, index=True)
    resolution_summary = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class ValidationIncident(Base):
    """Redacted record of a deterministic AI-response validation rejection."""
    __tablename__ = "validation_incidents"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    thread_id = Column(String, nullable=False, index=True)
    sms_account_key = Column(String, nullable=False, index=True)
    source_message_id = Column(String, nullable=True, index=True)
    support_ticket_id = Column(String, nullable=True, index=True)
    validator_name = Column(String, nullable=False, index=True)
    rejection_reason = Column(Text, nullable=False)
    validation_parameters = Column(Text, nullable=False, default="{}")
    evidence = Column(Text, nullable=False, default="{}")
    attempt_number = Column(Integer, nullable=False, default=1)
    adjudication_decision = Column(String, nullable=True)
    adjudication_reasoning = Column(Text, nullable=True)
    correction_instructions = Column(Text, nullable=True)
    outcome = Column(String, nullable=False, default="pending", index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class OperationsMemory(Base):
    """Durable, non-secret operating knowledge curated by Operations AI."""
    __tablename__ = "operations_memories"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    category = Column(String, nullable=False, default="behavior", index=True)
    title = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    evidence = Column(Text, nullable=False, default="")
    active = Column(Boolean, nullable=False, default=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class OperationsAgentRun(Base):
    """One authenticated, bounded autonomous Operations Console run."""
    __tablename__ = "operations_agent_runs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    request_id = Column(String, nullable=False, unique=True, index=True)
    actor = Column(String, nullable=False)
    objective = Column(Text, nullable=False)
    status = Column(String, nullable=False, default="starting", index=True)
    step_count = Column(Integer, nullable=False, default=0)
    max_steps = Column(Integer, nullable=False, default=200)
    cancel_requested = Column(Boolean, nullable=False, default=False)
    final_summary = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    completed_at = Column(DateTime, nullable=True)


class OperationsAgentEvent(Base):
    """Ordered, replayable and redacted output from an Operations Console run."""
    __tablename__ = "operations_agent_events"
    __table_args__ = (
        UniqueConstraint("run_id", "sequence", name="uq_operations_agent_event_sequence"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    run_id = Column(String, ForeignKey("operations_agent_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    sequence = Column(Integer, nullable=False)
    event_type = Column(String, nullable=False)
    message = Column(Text, nullable=False, default="")
    step = Column(Integer, nullable=True)
    meta = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class OutboundQueueMessage(Base):
    """Outbound SMS message queue for relay shortcuts and provider dispatch."""
    __tablename__ = "outbound_queue"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    phone = Column(String, nullable=False, index=True)
    message = Column(Text, nullable=False)
    image_url = Column(String, nullable=True)
    client_id = Column(String, nullable=True, index=True)
    status = Column(String, default="pending", nullable=False, index=True)  # pending | dispatched | failed
    retry_count = Column(Integer, default=0, nullable=True)
    calendar_data = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    dispatched_at = Column(DateTime, nullable=True)
    delivered_at = Column(DateTime, nullable=True)


class DeviceTelemetry(Base):
    """Device health, battery level, network, and telemetry heartbeat."""
    __tablename__ = "device_telemetry"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    token = Column(String, nullable=False, index=True)
    phone = Column(String, nullable=True, index=True)
    battery_level = Column(Float, nullable=True)
    wifi_network = Column(String, nullable=True)
    ip_address = Column(String, nullable=True)
    source = Column(String, default="ios_shortcut", nullable=False)
    last_seen_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    raw_payload = Column(Text, nullable=True)


class EmergencyEvent(Base):
    """Personal safety and emergency panic beacon events with live GPS coordinates."""
    __tablename__ = "emergency_events"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    token = Column(String, nullable=True, index=True)
    phone = Column(String, nullable=True, index=True)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    altitude = Column(Float, nullable=True)
    battery_level = Column(Float, nullable=True)
    maps_url = Column(String, nullable=False)
    status = Column(String, default="active", nullable=False, index=True)  # active | acknowledged | resolved
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    emergency_queue_id = Column(String, nullable=True)
    raw_payload = Column(Text, nullable=True)


class AppointmentWorkflowCase(Base):
    """Autonomous appointment monitoring, follow-up, and late-reschedule workflow state."""
    __tablename__ = "appointment_workflow_cases"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    booking_id = Column(String, nullable=False, unique=True, index=True)
    thread_id = Column(String, nullable=True, index=True)
    sms_account_key = Column(String, nullable=False, default="primary")
    state = Column(String, nullable=False, default="monitoring", index=True)
    monitored_start_time = Column(DateTime, nullable=False)  # naive Australia/Hobart
    followup_count = Column(Integer, nullable=False, default=0)
    last_client_contact_at = Column(DateTime, nullable=True)  # naive UTC
    next_followup_at = Column(DateTime, nullable=True, index=True)  # naive UTC
    eta_time = Column(DateTime, nullable=True)  # naive Australia/Hobart
    eta_communicated_at = Column(DateTime, nullable=True)  # naive UTC
    proposed_start_time = Column(DateTime, nullable=True)  # naive Australia/Hobart
    proposed_end_time = Column(DateTime, nullable=True)  # naive Australia/Hobart
    requires_user_attention = Column(Boolean, nullable=False, default=False, index=True)
    user_alert_acked_at = Column(DateTime, nullable=True)  # naive UTC
    lease_until = Column(DateTime, nullable=True)  # naive UTC
    context_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    closed_at = Column(DateTime, nullable=True)


class AppointmentAssistantMessage(Base):
    """Persistent message log for the Appointment Assistant chat stream."""
    __tablename__ = "appointment_assistant_messages"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    case_id = Column(String, nullable=True, index=True)
    booking_id = Column(String, nullable=True, index=True)
    sender = Column(String, nullable=False)  # assistant | user | admin | system
    text = Column(Text, nullable=False)
    metadata_json = Column(Text, nullable=True)
    requires_alert = Column(Boolean, nullable=False, default=False, index=True)
    alert_acked_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class AppointmentAuditLog(Base):
    """Immutable audit trail for autonomous and manual appointment workflow actions."""
    __tablename__ = "appointment_audit_logs"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    booking_id = Column(String, nullable=False, index=True)
    case_id = Column(String, nullable=True, index=True)
    event_type = Column(String, nullable=False, index=True)
    actor = Column(String, nullable=False, default="system")
    summary = Column(Text, nullable=False)
    details_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class ScheduledAssistantTask(Base):
    """Persistent delayed action scheduled by staff via the Appointment Assistant."""
    __tablename__ = "scheduled_assistant_tasks"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    booking_id = Column(String, nullable=False, index=True)
    action_type = Column(String, nullable=False)  # cancel_booking | send_message | reschedule_booking
    run_at_utc = Column(DateTime, nullable=False, index=True)  # naive UTC
    only_if_not_arrived = Column(Boolean, default=False, nullable=False)
    notify_client = Column(Boolean, default=True, nullable=False)
    new_start_iso = Column(String, nullable=True)  # for reschedule_booking
    note = Column(Text, nullable=True)  # phone-scrubbed reason / message instruction
    requested_by_role = Column(String, default="user", nullable=False)
    status = Column(String, default="pending", nullable=False, index=True)  # pending | executing | executed | skipped | cancelled | failed
    result_summary = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    executed_at = Column(DateTime, nullable=True)


class BulkSmsOptOut(Base):
    """Per-account opt-out list for bulk SMS campaigns (never blocks normal 1:1 threads)."""
    __tablename__ = "bulk_sms_opt_outs"
    __table_args__ = (
        UniqueConstraint("sms_account_key", "customer_phone", name="uq_bulk_sms_opt_outs_account_phone"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    sms_account_key = Column(String, nullable=False, default="primary", index=True)
    customer_phone = Column(String, nullable=False, index=True)
    source = Column(String, nullable=False, default="inbound_stop")
    trigger_text = Column(Text, nullable=True)
    opted_out_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class BulkSmsCampaign(Base):
    """Persistent, rate-limited, window-aware bulk SMS campaign."""
    __tablename__ = "bulk_sms_campaigns"

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    client_request_id = Column(String, nullable=False, unique=True, index=True)
    sms_account_key = Column(String, nullable=False, default="primary", index=True)
    message = Column(Text, nullable=False)
    rendered_message = Column(Text, nullable=False)
    include_opt_out_footer = Column(Boolean, nullable=False, default=True)
    hide_from_thread = Column(Boolean, nullable=False, default=True)
    rate_per_minute = Column(Integer, nullable=False, default=6)
    scheduled_start_at = Column(DateTime, nullable=True)  # naive UTC
    window_start_time = Column(String, nullable=True)  # HH:MM in Australia/Hobart
    window_end_time = Column(String, nullable=True)  # HH:MM in Australia/Hobart
    status = Column(String, nullable=False, default="running", index=True)
    total_recipients = Column(Integer, nullable=False, default=0)
    sent_count = Column(Integer, nullable=False, default=0)
    failed_count = Column(Integer, nullable=False, default=0)
    skipped_count = Column(Integer, nullable=False, default=0)
    last_sent_at = Column(DateTime, nullable=True)  # naive UTC
    next_send_at = Column(DateTime, nullable=True, index=True)  # naive UTC
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    completed_at = Column(DateTime, nullable=True)

    recipients = relationship("BulkSmsRecipient", back_populates="campaign", cascade="all, delete-orphan")


class BulkSmsRecipient(Base):
    """Per-recipient delivery state for a bulk SMS campaign."""
    __tablename__ = "bulk_sms_recipients"
    __table_args__ = (
        UniqueConstraint("campaign_id", "customer_phone", name="uq_bulk_sms_recipients_campaign_phone"),
    )

    id = Column(String, primary_key=True, default=lambda: str(uuid.uuid4()))
    campaign_id = Column(String, ForeignKey("bulk_sms_campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    customer_phone = Column(String, nullable=False, index=True)
    position = Column(Integer, nullable=False, default=0)
    status = Column(String, nullable=False, default="pending", index=True)
    error = Column(Text, nullable=True)
    provider_message_id = Column(String, nullable=True)
    gateway_message_id = Column(String, nullable=True)
    attempt_count = Column(Integer, nullable=False, default=0)
    sent_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    campaign = relationship("BulkSmsCampaign", back_populates="recipients")


class RachelMemory(Base):
    """Per-user long-term memory for Rachel, strictly isolated by normalized username."""
    __tablename__ = "rachel_memories"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String, nullable=False, index=True)
    category = Column(String, nullable=False, default="personal")
    content = Column(Text, nullable=False)
    active = Column(Boolean, nullable=False, default=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class UiAgentDiagnosticSetting(Base):
    """Per-user Diagnostic Mode toggle for Rachel / UI Agent."""
    __tablename__ = "ui_agent_diagnostic_settings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    role = Column(String, nullable=False, index=True)
    username = Column(String, nullable=False, index=True)
    diagnostic_mode = Column(Boolean, nullable=False, default=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class UiAgentToolRun(Base):
    """Audit log of UI-agent / Rachel server-side tool runs and non-benign client runtime errors."""
    __tablename__ = "ui_agent_tool_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    role = Column(String, nullable=False, index=True)
    username = Column(String, nullable=False, index=True)
    session_id = Column(String, nullable=True, index=True)
    tool_name = Column(String, nullable=False, index=True)
    status = Column(String, nullable=False, default="ok")  # ok | error | throttled
    duration_ms = Column(Integer, nullable=False, default=0)
    error_code = Column(String, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class UiAgentClientSnapshot(Base):
    """Latest client UI/voice/WebRTC snapshot per (role, username, session_id)."""
    __tablename__ = "ui_agent_client_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    role = Column(String, nullable=False, index=True)
    username = Column(String, nullable=False, index=True)
    session_id = Column(String, nullable=True, index=True)
    snapshot_json = Column(Text, nullable=False, default="{}")
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False, index=True)


__all__ = [
    "Thread",
    "BlockedContact",
    "Message",
    "InboundWebhookReceipt",
    "Note",
    "ThreadEvent",
    "CalendarEvent",
    "ArrivalSession",
    "ArrivalChatMessage",
    "ArrivalCallSession",
    "UserAppEvent",
    "UserAppDiagnosticEvent",
    "UserNotificationTestRun",
    "PushSubscription",
    "NotificationDelivery",
    "OperationsChatMessage",
    "OperationsAction",
    "OperationsNotification",
    "SupportTicket",
    "ValidationIncident",
    "OperationsMemory",
    "OperationsAgentRun",
    "OperationsAgentEvent",
    "OutboundQueueMessage",
    "DeviceTelemetry",
    "EmergencyEvent",
    "AppointmentWorkflowCase",
    "AppointmentAssistantMessage",
    "AppointmentAuditLog",
    "ScheduledAssistantTask",
    "BulkSmsOptOut",
    "BulkSmsCampaign",
    "BulkSmsRecipient",
    "RachelMemory",
    "UiAgentDiagnosticSetting",
    "UiAgentToolRun",
    "UiAgentClientSnapshot",
]
