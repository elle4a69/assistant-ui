"""Neutral leaf models package.

Re-exports all domain SQLAlchemy ORM models.
"""

from __future__ import annotations

try:
    from backend.models.domain import (
        ArrivalCallSession,
        ArrivalChatMessage,
        ArrivalSession,
        EmployeeAppEvent,
        BlockedContact,
        CalendarEvent,
        InboundWebhookReceipt,
        Message,
        Note,
        NotificationDelivery,
        OperationsAction,
        OperationsAgentEvent,
        OutboundQueueMessage,
        OperationsAgentRun,
        OperationsChatMessage,
        OperationsMemory,
        SupportTicket,
        PushSubscription,
        Thread,
        ThreadEvent,
        DeviceTelemetry,
        EmergencyEvent,
    )
except ImportError:
    from models.domain import (
        ArrivalCallSession,
        ArrivalChatMessage,
        ArrivalSession,
        EmployeeAppEvent,
        BlockedContact,
        CalendarEvent,
        InboundWebhookReceipt,
        Message,
        Note,
        NotificationDelivery,
        OperationsAction,
        OperationsAgentEvent,
        OutboundQueueMessage,
        OperationsAgentRun,
        OperationsChatMessage,
        OperationsMemory,
        SupportTicket,
        PushSubscription,
        Thread,
        ThreadEvent,
        DeviceTelemetry,
        EmergencyEvent,
    )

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
    "EmployeeAppEvent",
    "DeviceTelemetry",
    "EmergencyEvent",
    "PushSubscription",
    "NotificationDelivery",
    "OperationsChatMessage",
    "OperationsAction",
    "OperationsMemory",
    "SupportTicket",
    "OperationsAgentRun",
    "OperationsAgentEvent",
    "OutboundQueueMessage",
]
