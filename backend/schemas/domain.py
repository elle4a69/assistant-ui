"""Pydantic request and response schemas leaf module.

Contains validation and serialization models for API boundaries.
This module MUST NOT import anything from `backend.main`, `main`, or any route module.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

try:
    from backend.core.config import FIRST_CONTACT_ACCOUNT_KEYS
except ImportError:
    try:
        from core.config import FIRST_CONTACT_ACCOUNT_KEYS
    except ImportError:
        FIRST_CONTACT_ACCOUNT_KEYS = ("primary",)

try:
    from backend.bootcamp import DEFAULT_STYLE_PROFILE
except ImportError:
    try:
        from bootcamp import DEFAULT_STYLE_PROFILE
    except ImportError:
        DEFAULT_STYLE_PROFILE = {
            "verbosity": 2,
            "warmth": 4,
            "directness": 3,
            "humor": 2,
            "emoji_usage": 1,
        }


# --- SMS Webhook & Transport Schemas ---

class WebhookSMSInput(BaseModel):
    from_phone: Optional[str] = Field(default=None, alias="from")
    to: Optional[str] = None
    body: Optional[str] = None
    providerMessageId: Optional[str] = None
    originalMessageId: Optional[str] = None
    webhookType: Optional[str] = None
    receivedAt: Optional[datetime] = None
    isSimulation: bool = False

    @model_validator(mode="before")
    @classmethod
    def normalize_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if "from" not in data and "sender" in data:
                data["from"] = data["sender"]
            if "body" not in data and "message" in data:
                data["body"] = data["message"]
            if "receivedAt" not in data:
                if "received_at" in data:
                    data["receivedAt"] = data["received_at"]
                else:
                    data["receivedAt"] = datetime.utcnow().isoformat() + "Z"
            if "providerMessageId" not in data:
                # Mobile Message's inbound webhook does not document an inbound
                # message_id. original_message_id identifies the earlier outbound
                # SMS and therefore must never be used as the inbound identity.
                data["providerMessageId"] = data.get("message_id")
            if "originalMessageId" not in data:
                data["originalMessageId"] = data.get("original_message_id")
            if "webhookType" not in data:
                data["webhookType"] = data.get("type")
        return data

    class Config:
        populate_by_name = True


class AdminSmsSimulationInput(BaseModel):
    customer_phone: str
    body: str
    sms_account_key: Literal["primary", "secondary"] = "primary"


class RetryFailedOutboundSmsInput(BaseModel):
    """A bounded, explicit incident window for one-shot SMS recovery."""

    incidentStart: datetime
    incidentEnd: datetime
    limit: int = Field(default=25, ge=1, le=100)
    dryRun: bool = True

    @model_validator(mode="after")
    def validate_window(self):
        start = self.incidentStart
        end = self.incidentEnd
        if start.tzinfo is not None:
            start = start.astimezone(timezone.utc).replace(tzinfo=None)
        if end.tzinfo is not None:
            end = end.astimezone(timezone.utc).replace(tzinfo=None)
        if end <= start:
            raise ValueError("incidentEnd must be after incidentStart.")
        if end - start > timedelta(hours=24):
            raise ValueError("Incident window cannot exceed 24 hours.")
        now = datetime.utcnow()
        if start < now - timedelta(days=7) or end > now + timedelta(minutes=5):
            raise ValueError("Incident window must be within the last 7 days.")
        self.incidentStart = start
        self.incidentEnd = end
        return self


class BulkSmsSendInput(BaseModel):
    """A single, owner-confirmed generic SMS delivered to an unlimited list of mobile numbers."""

    recipients: List[str] = Field(min_length=1)
    message: str = Field(min_length=1, max_length=1600)
    smsAccountKey: Literal["primary", "secondary"] = "primary"
    clientRequestId: str = Field(min_length=1, max_length=100)
    ratePerMinute: int = Field(default=6, ge=1, le=30)
    scheduledStartAt: Optional[str] = None
    windowStartTime: Optional[str] = None
    windowEndTime: Optional[str] = None
    includeOptOutFooter: bool = True
    hideFromThread: bool = True

    @model_validator(mode="after")
    def clean_bulk_sms(self):
        self.recipients = [recipient.strip() for recipient in self.recipients if recipient.strip()]
        self.message = self.message.strip()
        self.clientRequestId = self.clientRequestId.strip()
        self.scheduledStartAt = (self.scheduledStartAt or "").strip() or None
        self.windowStartTime = (self.windowStartTime or "").strip() or None
        self.windowEndTime = (self.windowEndTime or "").strip() or None
        if not self.recipients:
            raise ValueError("Add at least one mobile number.")
        if not self.message:
            raise ValueError("Message is required.")
        if not self.clientRequestId:
            raise ValueError("A send request ID is required.")
        return self


class BulkSmsOptOutInput(BaseModel):
    """Manual admin opt-out entry for bulk SMS campaigns."""

    phone: str = Field(min_length=1, max_length=50)
    smsAccountKey: Literal["primary", "secondary"] = "primary"
    reason: Optional[str] = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def clean_opt_out(self):
        self.phone = self.phone.strip()
        self.reason = (self.reason or "").strip() or None
        if not self.phone:
            raise ValueError("Phone number is required.")
        return self


# --- Thread Operational Schemas ---

class TakeoverInput(BaseModel):
    agentId: str


class ReplyInput(BaseModel):
    agentId: str
    text: str = Field(min_length=1, max_length=1600)
    clientRequestId: Optional[str] = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def clean_reply(self):
        self.text = self.text.strip()
        self.clientRequestId = (self.clientRequestId or "").strip() or None
        if not self.text:
            raise ValueError("Reply text is required.")
        return self


class DraftUpdateInput(BaseModel):
    text: str = Field(min_length=1, max_length=1600)

    @model_validator(mode="after")
    def clean_draft(self):
        self.text = self.text.strip()
        if not self.text:
            raise ValueError("Draft text is required.")
        return self


class MessageCorrectionInput(BaseModel):
    """Owner feedback on a particular AI response, kept out of live knowledge."""

    correction: str = Field(min_length=1, max_length=6000)
    suggested_reply: Optional[str] = Field(default=None, max_length=1600)

    @model_validator(mode="after")
    def clean_correction(self):
        self.correction = self.correction.strip()
        self.suggested_reply = (self.suggested_reply or "").strip() or None
        if not self.correction:
            raise ValueError("Tell us what should change.")
        return self


class NoteInput(BaseModel):
    agentId: str
    text: str


class EscalateInput(BaseModel):
    agentId: str
    reason: str


class ResolveInput(BaseModel):
    agentId: str
    resolution: str


class AutoresponderInput(BaseModel):
    enabled: bool


class ThreadPinnedInput(BaseModel):
    pinned: bool


class ThreadBlockedInput(BaseModel):
    blocked: bool


class FirstContactAutoresponderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    cooldownDays: int = Field(default=30, ge=1, le=3650)
    delaySeconds: int = Field(default=0, ge=0, le=3600)
    message: str = Field(default="", max_length=1600)

    @model_validator(mode="after")
    def require_message_when_enabled(self):
        self.message = self.message.strip()
        if self.enabled and not self.message:
            raise ValueError("A reply message is required when the first-contact auto-responder is enabled.")
        return self


class InformationRequestResponseInput(BaseModel):
    agentId: str = Field(default="user", min_length=1, max_length=100)
    information: str = Field(min_length=1, max_length=6000)
    requestEventId: Optional[str] = None

    @model_validator(mode="after")
    def clean_information(self):
        self.agentId = self.agentId.strip() or "user"
        self.information = self.information.strip()
        if not self.information:
            raise ValueError("Information is required.")
        return self


class FirstContactAutoresponderAccountsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    accounts: Dict[str, FirstContactAutoresponderInput]

    @model_validator(mode="after")
    def require_known_accounts(self):
        if not self.accounts:
            raise ValueError("At least one SMS account configuration is required.")
        unknown = set(self.accounts) - set(FIRST_CONTACT_ACCOUNT_KEYS)
        if unknown:
            raise ValueError(f"Unknown SMS account: {sorted(unknown)[0]}")
        return self


# --- Knowledge & Learning Schemas ---

class ManualLearningInput(BaseModel):
    topic: str = Field(min_length=1, max_length=500)
    guidance: str = Field(min_length=1, max_length=6000)
    scope: Literal["shared"] = "shared"

    @model_validator(mode="after")
    def clean_learning(self):
        self.topic = self.topic.strip()
        self.guidance = self.guidance.strip()
        if not self.topic or not self.guidance:
            raise ValueError("Both a topic and guidance are required.")
        return self


class LearnedInformationUpdateInput(BaseModel):
    topic: str = Field(default="", max_length=500)
    text: str = Field(min_length=1, max_length=6000)
    scope: Literal["shared", "internal"]

    @model_validator(mode="after")
    def clean_entry(self):
        self.topic = self.topic.strip()
        self.text = self.text.strip()
        if not self.text:
            raise ValueError("Learning text is required.")
        return self


class LearnedInformationBulkApproveInput(BaseModel):
    entry_ids: List[str] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def clean_entry_ids(self):
        self.entry_ids = list(dict.fromkeys(entry_id.strip() for entry_id in self.entry_ids if entry_id.strip()))
        if not self.entry_ids:
            raise ValueError("Select at least one learned rule.")
        return self


class SmsLearningPreviewInput(BaseModel):
    limit: int = Field(default=50, ge=5, le=100)


class SmsLearningCandidateInput(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    account_key: Literal["primary", "secondary"] = "primary"
    topic: str = Field(min_length=1, max_length=1200)
    applies_when: str = Field(min_length=1, max_length=1200)
    instruction: str = Field(min_length=1, max_length=1200)
    example_reply: str = Field(default="", max_length=1200)

    @model_validator(mode="after")
    def clean_candidate(self):
        for field_name in ("id", "topic", "applies_when", "instruction", "example_reply"):
            setattr(self, field_name, str(getattr(self, field_name)).strip())
        return self


class SmsLearningImportInput(BaseModel):
    candidates: List[SmsLearningCandidateInput] = Field(min_length=1, max_length=100)


# --- Arrival Experience Schemas ---

class ArrivalInviteInput(BaseModel):
    summary: str = Field(min_length=1, max_length=300)
    customerPhone: Optional[str] = Field(default=None, max_length=50)
    smsAccountKey: Optional[Literal["primary", "secondary"]] = "primary"
    threadId: Optional[str] = Field(default=None, max_length=100)
    startTime: datetime
    endTime: datetime


class ArrivalActivateInput(BaseModel):
    inviteToken: str = Field(min_length=6, max_length=200)


class ArrivalTokenInput(BaseModel):
    inviteToken: str = Field(min_length=6, max_length=200)


class ArrivalRescheduleInput(BaseModel):
    inviteToken: str = Field(min_length=6, max_length=200)
    startTime: str = Field(min_length=10, max_length=100)


class ArrivalMessageInput(BaseModel):
    text: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def clean_text(self):
        self.text = self.text.strip()
        if not self.text:
            raise ValueError("Message is required.")
        return self


class ProviderArrivalMessageInput(ArrivalMessageInput):
    quickReplySlot: Optional[int] = Field(default=None, ge=0, le=5)


class WebRtcSignalOfferInput(BaseModel):
    sdp: str = Field(min_length=1, max_length=65536)
    type: Literal["offer"] = "offer"


class WebRtcSignalAnswerInput(BaseModel):
    sdp: str = Field(min_length=1, max_length=65536)
    type: Literal["answer"] = "answer"


class WebRtcIceInput(BaseModel):
    candidate: Optional[Dict[str, Any]] = None
    candidates: Optional[List[Dict[str, Any]]] = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def normalize_candidates(self):
        merged: List[Dict[str, Any]] = []
        if isinstance(self.candidate, dict) and self.candidate:
            merged.append(self.candidate)
        if isinstance(self.candidates, list):
            merged.extend(item for item in self.candidates if isinstance(item, dict) and item)
        if len(merged) > 64:
            raise ValueError("At most 64 ICE candidates may be submitted per batch.")
        if not merged:
            raise ValueError("At least one ICE candidate is required.")
        self.candidates = merged
        return self


# --- Push Subscription Schemas ---

class PushSubscriptionKeysInput(BaseModel):
    p256dh: str = Field(min_length=20, max_length=500)
    auth: str = Field(min_length=8, max_length=200)


class PushSubscriptionInput(BaseModel):
    endpoint: str = Field(min_length=20, max_length=4000)
    expirationTime: Optional[float] = None
    keys: PushSubscriptionKeysInput

    @model_validator(mode="after")
    def require_https_endpoint(self):
        if not self.endpoint.startswith("https://"):
            raise ValueError("Push subscription endpoint must use HTTPS.")
        return self


# --- Authentication Schemas ---

class AdminLoginInput(BaseModel):
    username: str
    password: str
    device: Optional[str] = Field(default=None, max_length=160)
    appVersion: Optional[str] = Field(default=None, max_length=80)
    osVersion: Optional[str] = Field(default=None, max_length=80)
    installId: Optional[str] = Field(default=None, max_length=40)


class LogoutMetadataInput(BaseModel):
    device: Optional[str] = Field(default=None, max_length=160)
    appVersion: Optional[str] = Field(default=None, max_length=80)
    osVersion: Optional[str] = Field(default=None, max_length=80)
    installId: Optional[str] = Field(default=None, max_length=40)


# --- Booking & Calendar Schemas ---

ALLOWED_BOOKING_STATUSES = (
    "scheduled",
    "arrived",
    "not_arrived",
    "completed",
    "no_show",
    "cancelled",
)


class UpdateBookingInput(BaseModel):
    summary: Optional[str] = None
    customerPhone: Optional[str] = None
    startTime: Optional[str] = None
    endTime: Optional[str] = None
    status: Optional[
        Literal["scheduled", "arrived", "not_arrived", "completed", "no_show", "cancelled"]
    ] = None
    notes: Optional[str] = None
    amount: Optional[int] = None


class ManualBookingInput(BaseModel):
    serviceId: str
    addonIds: List[str] = Field(default_factory=list, max_length=100)
    name: str
    phone: str
    startTime: str
    notes: Optional[str] = None
    providerKey: Literal["tori", "anonymous"] = "tori"

    @model_validator(mode="after")
    def normalize_addon_ids(self):
        self.addonIds = list(dict.fromkeys(value.strip() for value in self.addonIds if value.strip()))
        return self


class BookingReminderInput(BaseModel):
    enabled: bool = True
    minutesBefore: int = Field(default=60, ge=5, le=10080)
    template: str = Field(min_length=1, max_length=4000)


class SmsConfirmationInput(BaseModel):
    template: str


# --- Business Variables & Line Profiles ---

class BusinessVariableInput(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=100)
    value: str = Field(default="", max_length=4000)
    description: Optional[str] = None
    required: Optional[bool] = False


class BusinessVariablesInput(BaseModel):
    variables: List[BusinessVariableInput] = Field(max_length=50)


class LineProfileInput(BaseModel):
    displayName: str = Field(default="", max_length=100)
    providerName: str = Field(default="", max_length=100)
    informationUrl: str = Field(default="", max_length=2000)
    autoReplyEnabled: bool = True
    timezone: Optional[str] = Field(default="Australia/Hobart", max_length=100)


class LineProfilesInput(BaseModel):
    primary: LineProfileInput


class LineAutoReplyInput(BaseModel):
    enabled: bool


class SettingsUpdateInput(BaseModel):
    openaiApiKey: Optional[str] = None
    systemPrompt: Optional[str] = None
    userPrompt: Optional[str] = None
    autoReplyGlobalEnabled: Optional[bool] = None
    trainingModeEnabled: Optional[bool] = None
    showMessageAvatars: Optional[bool] = None
    catchUpLookbackDays: Optional[int] = Field(default=None, ge=1, le=30)
    publicWebpageEnabled: Optional[bool] = None


class QuickReplyInput(BaseModel):
    label: str = Field(min_length=1, max_length=8)
    content: str = Field(default="", max_length=4000)


# --- Operations Console & Voice Schemas ---

class OperationsChatInput(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    preApprovedForImplementation: Optional[bool] = None
    turboMode: Optional[bool] = None


class CodingTaskCreateInput(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    instructions: str = Field(min_length=1, max_length=6000)
    acceptanceTest: Optional[str] = Field(default=None, max_length=1000)
    conflictKey: Optional[str] = Field(default=None, max_length=120)
    preApprovedForImplementation: bool = True
    turboMode: bool = False


class CodingTaskDeployInput(BaseModel):
    confirmation: str = Field(min_length=1, max_length=200)


class OperationsWorkerReportInput(BaseModel):
    actionId: str = Field(min_length=1, max_length=100)
    outcome: Literal[
        "claimed",
        "running",
        "test_failed",
        "review_ready",
        "stale",
        "deploying",
        "deployed",
        "failed",
    ]
    branch: Optional[str] = Field(default=None, max_length=200)
    commitSha: Optional[str] = Field(default=None, max_length=64)
    baseSha: Optional[str] = Field(default=None, max_length=64)
    verification: Optional[Dict[str, Any]] = None
    healthUrl: Optional[str] = Field(default=None, max_length=500)
    error: Optional[str] = Field(default=None, max_length=4000)


class OperationsVoiceToolInput(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    arguments: Dict[str, Any] = Field(default_factory=dict)

# Backward-compatible alias
OperationsRealtimeToolInput = OperationsVoiceToolInput


class OperationsRealtimeTurnInput(BaseModel):
    sessionId: str = Field(
        min_length=36,
        max_length=36,
        pattern=r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$",
    )
    userItemId: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$")
    responseId: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:-]+$")
    userTranscript: str = Field(min_length=1, max_length=8000)
    assistantTranscript: str = Field(min_length=1, max_length=8000)


# --- QA Rules, Files & Services Schemas ---

class QARuleItem(BaseModel):
    id: str
    trigger: str
    reply: str


class FileSaveInput(BaseModel):
    content: str


class FileSearchInput(BaseModel):
    query: str


class FilePurgeInput(BaseModel):
    query: Optional[str] = None
    indices: Optional[List[int]] = None


class ServiceItem(BaseModel):
    id: str
    name: str
    description: str
    price: int
    duration: int
    showDuration: Optional[bool] = True
    isActive: Optional[bool] = True
    bufferMinutes: int = Field(default=0, ge=0, le=240)
    addonIds: List[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def normalize_addon_ids(self):
        self.addonIds = list(dict.fromkeys(value.strip() for value in self.addonIds if value.strip()))
        return self


class ServicesListInput(BaseModel):
    services: List[ServiceItem]


class ServiceAddOnItem(BaseModel):
    """A shared optional extra that may be offered with a booked service."""

    id: str
    name: str
    description: str = ""
    price: int = Field(default=0, ge=0)
    duration: int = Field(default=0, ge=0)


class ServiceAddOnsInput(BaseModel):
    addons: List[ServiceAddOnItem]


ServiceAddonItem = ServiceAddOnItem
ServiceAddonsInput = ServiceAddOnsInput


class WorkingHourEntry(BaseModel):
    day: str
    enabled: bool
    open: str
    close: str


class WorkingHoursInput(BaseModel):
    hours: List[WorkingHourEntry]

class AvailabilitySlotDay(BaseModel):
    day: str
    enabled: bool = True
    open: Optional[str] = "09:00"
    close: Optional[str] = "17:00"
    slots: List[str] = Field(default_factory=list)

class AvailabilityConfigInput(BaseModel):
    maxDaysAhead: int = Field(default=14, ge=1, le=365)
    minBookingNoticeMinutes: Optional[int] = Field(default=None, ge=0, le=10080)
    weeklyHours: List[AvailabilitySlotDay]


class MobileMessageConfigInput(BaseModel):
    outboundProvider: Literal["android_gateway", "mobilemessage"] = "android_gateway"
    androidGatewayEnabled: bool = True
    androidGatewayUrl: Optional[str] = ""
    androidGatewayUsername: Optional[str] = ""
    androidGatewayPassword: Optional[str] = ""
    androidGatewaySimNumber: Optional[int] = Field(default=None, ge=1, le=3)
    androidGatewayWebhookSecret: Optional[str] = ""
    clearAndroidGatewayWebhookSecret: bool = False
    mobilemessageEnabled: Optional[bool] = None
    username: Optional[str] = ""
    password: Optional[str] = ""
    sender: Optional[str] = ""
    enabled: bool = False

    @model_validator(mode="before")
    @classmethod
    def coerce_empty_sim_number(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("androidGatewaySimNumber") == "":
            copied = dict(data)
            copied["androidGatewaySimNumber"] = None
            return copied
        return data


class UserAppSettingsInput(BaseModel):
    userEnabled: bool = False
    userUsername: str = Field(default="user", min_length=1, max_length=100)
    userPassword: Optional[str] = Field(default="", max_length=200)

    @model_validator(mode="before")
    @classmethod
    def _coerce_legacy_employee_keys(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        copied = dict(data)
        if "userEnabled" not in copied and "employeeEnabled" in copied:
            copied["userEnabled"] = copied["employeeEnabled"]
        if "userUsername" not in copied and "employeeUsername" in copied:
            copied["userUsername"] = copied["employeeUsername"]
        if "userPassword" not in copied and "employeePassword" in copied:
            copied["userPassword"] = copied["employeePassword"]
        return copied
    arrivalWindowBeforeMinutes: int = Field(default=30, ge=0, le=240)
    arrivalWindowAfterMinutes: int = Field(default=30, ge=0, le=240)
    clientManageCutoffMinutes: int = Field(default=0, ge=0, le=1440)
    arrivalTriggerSmsNumbers: List[str] = Field(default_factory=list, max_length=50)
    arrivalTriggerSmsKeywords: List[str] = Field(default_factory=list, max_length=50)
    newBookingChimeCount: int = Field(default=2, ge=1, le=10)
    notifyOnlyDuringScheduledHours: Optional[bool] = None
    audioNotifyBeforeShiftMinutes: Optional[int] = Field(default=None, ge=0, le=240)
    muteAudioDuringActiveBooking: Optional[bool] = None
    voiceCallEnabled: bool = True
    arrivalChatEnabled: Optional[bool] = None
    allowCallBeforeCheckin: bool = False
    requireCheckinForChatAndCall: Optional[bool] = None
    webrtcStunUrls: List[str] = Field(
        default_factory=lambda: [
            "stun:stun.l.google.com:19302",
            "stun:stun.cloudflare.com:3478",
        ],
        max_length=20,
    )
    webrtcTurnUrls: List[str] = Field(default_factory=list, max_length=20)
    webrtcTurnUsername: Optional[str] = Field(default="", max_length=200)
    webrtcTurnPassword: Optional[str] = Field(default="", max_length=500)
    clearWebrtcTurnPassword: bool = False
    webrtcForceRelay: bool = False
    arrivalAddress: Optional[str] = Field(default=None, max_length=500)
    arrivalParkingInstructions: Optional[str] = Field(default=None, max_length=2000)
    arrivalGoogleMapsUrl: Optional[str] = Field(default=None, max_length=2000)
    arrivalWelcomeMessage: Optional[str] = Field(default=None, max_length=1000)
    voiceTriggerEnabled: Optional[bool] = None
    voiceTriggerPhrase: Optional[str] = None
    voiceTriggerMessage1: Optional[str] = None
    voiceTriggerMessage2: Optional[str] = None
    appointmentWorkflowEnabled: Optional[bool] = None
    userAssistantAiEnabled: Optional[bool] = None
    appointmentGraceMinutes: Optional[int] = Field(default=None, ge=1, le=60)
    appointmentFollowupIntervalMinutes: Optional[int] = Field(default=None, ge=2, le=60)
    appointmentMaxFollowups: Optional[int] = Field(default=None, ge=1, le=5)
    appointmentNoShowThresholdMinutes: Optional[int] = Field(default=None, ge=5, le=120)
    appointmentIgnoreBufferOnLateReschedule: Optional[bool] = None
    appointmentAutoRescheduleEnabled: Optional[bool] = None
    appointmentEscalateOnConflict: Optional[bool] = None

    @field_validator("arrivalGoogleMapsUrl")
    @classmethod
    def validate_arrival_google_maps_url(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            return ""
        parsed = urlparse(trimmed)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("arrivalGoogleMapsUrl must be a valid http:// or https:// URL.")
        return trimmed


class VoiceTriggerSettingsInput(BaseModel):
    voiceTriggerEnabled: bool = False
    voiceTriggerPhrase: str = "emergency"
    voiceTriggerMessage1: str = "Tori, your current location and request for assistance has been sent to Police."
    voiceTriggerMessage2: str = "Monitoring continues. Help is on the way Tori."


ALLOWED_TEST_NOTIFICATION_TRIGGERS = (
    "new_booking",
    "customer_arrival",
    "booking_end_warning",
    "arrival_message",
    "appointment_assistant_alert",
)


class TriggerTestNotificationsInput(BaseModel):
    triggers: List[str] = Field(min_length=1, max_length=10)
    simulateInBooking: bool = False
    bypassQuietRules: bool = False

    @model_validator(mode="after")
    def validate_triggers(self):
        cleaned: List[str] = []
        seen = set()
        for raw in self.triggers:
            item = str(raw or "").strip()
            if item not in ALLOWED_TEST_NOTIFICATION_TRIGGERS:
                raise ValueError(
                    f"Unsupported test notification trigger '{item}'. "
                    f"Allowed values: {', '.join(ALLOWED_TEST_NOTIFICATION_TRIGGERS)}."
                )
            if item not in seen:
                seen.add(item)
                cleaned.append(item)
        if not cleaned:
            raise ValueError("At least one notification trigger must be selected.")
        self.triggers = cleaned
        return self


class TestNotificationAckInput(BaseModel):
    ackMode: Optional[Literal["popup_only", "popup_and_audio", "accepted", "declined"]] = None


class UserAppDiagnosticReportInput(BaseModel):
    eventType: Literal[
        "android_crash",
        "android_exit_reason",
        "android_task_removed",
        "webview_error",
        "webview_unhandled_rejection",
        "login",
        "logout",
        "offline",
    ]
    severity: Literal["info", "warning", "error"] = "error"
    reason: Optional[str] = Field(default=None, max_length=240)
    detail: Optional[str] = Field(default=None, max_length=8000)
    device: Optional[str] = Field(default=None, max_length=160)
    appVersion: Optional[str] = Field(default=None, max_length=80)
    osVersion: Optional[str] = Field(default=None, max_length=80)
    occurredAt: Optional[str] = Field(default=None, max_length=100)


class LocantoMessagePayload(BaseModel):
    event: str
    sender: str
    adTitle: Optional[str] = "Locanto Ad"
    messageSnippet: str
    timestamp: str


# --- Bootcamp Simulator Schemas ---

class BootcampRunInput(BaseModel):
    personaIds: List[str]
    maxTurns: int = 5
    styleProfile: Dict[str, int] = Field(default_factory=lambda: dict(DEFAULT_STYLE_PROFILE))


class BootcampControlInput(BaseModel):
    operation: str


class BootcampProfileInput(BaseModel):
    styleProfile: Dict[str, int]

# Backward-compatible alias
BootcampProfileApplyInput = BootcampProfileInput


class AiPhotoUpdateInput(BaseModel):
    label: Optional[str] = None
    okToShare: Optional[bool] = None


class BootcampInformationRequestInput(BaseModel):
    information: str = Field(min_length=1, max_length=6000)

    @model_validator(mode="after")
    def clean_information(self):
        self.information = self.information.strip()
        if not self.information:
            raise ValueError("Information is required.")
        return self


class AppointmentAssistantMessageInput(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    bookingId: Optional[str] = None

    @model_validator(mode="after")
    def clean_message(self):
        self.message = self.message.strip()
        if not self.message:
            raise ValueError("Message is required.")
        return self


class AppointmentCaseActionInput(BaseModel):
    action: str = Field(min_length=1, max_length=64)
    proposedStartTime: Optional[str] = None
    note: Optional[str] = Field(default=None, max_length=1000)


class DailyAgentNoteInput(BaseModel):
    """Temporary day-specific owner note injected into SMS and BootCamp prompts."""

    note: str = ""
    expiresPreset: Optional[str] = None


class LandingContentInput(BaseModel):
    """Editable plain-text copy fields for the public landing page."""

    model_config = ConfigDict(extra="forbid")

    heroEyebrow: str = Field(min_length=1, max_length=120)
    heroTitle: str = Field(min_length=1, max_length=120)
    heroTagline: str = Field(min_length=1, max_length=300)
    aboutHeading: str = Field(min_length=1, max_length=120)
    aboutParagraph1: str = Field(min_length=1, max_length=2500)
    aboutParagraph2: str = Field(min_length=1, max_length=2500)
    galleryHeading: str = Field(min_length=1, max_length=120)
    galleryNote: str = Field(min_length=1, max_length=120)
    bookingEyebrow: str = Field(min_length=1, max_length=120)
    bookingHeading: str = Field(min_length=1, max_length=120)
    bookingIntro: str = Field(min_length=1, max_length=2500)
    footerText: str = Field(min_length=1, max_length=120)

    @field_validator("*", mode="before")
    @classmethod
    def normalize_landing_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.replace("\r\n", "\n").replace("\r", "\n").strip()
        return value


class AppointmentAlertAckInput(BaseModel):
    alertId: Optional[str] = None
    caseId: Optional[str] = None
    ackAll: bool = False


class AppointmentInformationRequestRespondInput(BaseModel):
    answer: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def clean_answer(self):
        self.answer = self.answer.strip()
        if not self.answer:
            raise ValueError("Answer is required.")
        return self


__all__ = [
    "WebhookSMSInput",
    "AdminSmsSimulationInput",
    "RetryFailedOutboundSmsInput",
    "TakeoverInput",
    "ReplyInput",
    "DraftUpdateInput",
    "MessageCorrectionInput",
    "NoteInput",
    "EscalateInput",
    "ResolveInput",
    "AutoresponderInput",
    "ThreadPinnedInput",
    "ThreadBlockedInput",
    "FirstContactAutoresponderInput",
    "InformationRequestResponseInput",
    "FirstContactAutoresponderAccountsInput",
    "ManualLearningInput",
    "LearnedInformationUpdateInput",
    "LearnedInformationBulkApproveInput",
    "SmsLearningPreviewInput",
    "SmsLearningCandidateInput",
    "SmsLearningImportInput",
    "BulkSmsSendInput",
    "BulkSmsOptOutInput",
    "ArrivalInviteInput",
    "ArrivalActivateInput",
    "ArrivalTokenInput",
    "ArrivalRescheduleInput",
    "ArrivalMessageInput",
    "ProviderArrivalMessageInput",
    "WebRtcSignalOfferInput",
    "WebRtcSignalAnswerInput",
    "WebRtcIceInput",
    "UserAppSettingsInput",
    "VoiceTriggerSettingsInput",
    "ALLOWED_TEST_NOTIFICATION_TRIGGERS",
    "TriggerTestNotificationsInput",
    "TestNotificationAckInput",
    "UserAppDiagnosticReportInput",
    "PushSubscriptionKeysInput",
    "PushSubscriptionInput",
    "AdminLoginInput",
    "LogoutMetadataInput",
    "UpdateBookingInput",
    "ManualBookingInput",
    "BookingReminderInput",
    "SmsConfirmationInput",
    "BusinessVariableInput",
    "BusinessVariablesInput",
    "LineProfileInput",
    "LineProfilesInput",
    "LineAutoReplyInput",
    "SettingsUpdateInput",
    "QuickReplyInput",
    "OperationsChatInput",
    "CodingTaskCreateInput",
    "CodingTaskDeployInput",
    "OperationsWorkerReportInput",
    "OperationsVoiceToolInput",
    "OperationsRealtimeToolInput",
    "OperationsRealtimeTurnInput",
    "QARuleItem",
    "FileSaveInput",
    "FileSearchInput",
    "FilePurgeInput",
    "ServiceItem",
    "ServicesListInput",
    "ServiceAddOnItem",
    "ServiceAddOnsInput",
    "ServiceAddonItem",
    "ServiceAddonsInput",
    "WorkingHourEntry",
    "WorkingHoursInput",
    "AvailabilitySlotDay",
    "AvailabilityConfigInput",
    "MobileMessageConfigInput",
    "LocantoMessagePayload",
    "BootcampRunInput",
    "BootcampControlInput",
    "BootcampProfileInput",
    "BootcampProfileApplyInput",
    "BootcampInformationRequestInput",
    "AiPhotoUpdateInput",
    "AppointmentAssistantMessageInput",
    "AppointmentCaseActionInput",
    "AppointmentAlertAckInput",
    "AppointmentInformationRequestRespondInput",
    "DailyAgentNoteInput",
    "LandingContentInput",
]
