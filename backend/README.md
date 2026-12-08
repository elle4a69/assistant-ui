# Assistant UI Backend Service (`backend/`)

## 1. Purpose & Scope

The `backend/` package implements the FastAPI composition root, SQLite persistence layer, dual-active inbound SMS ingestion, unified `android-sms-gateway` outbound SMS transport, role-first Admin and Employee RBAC, anonymized customer `/arrival` self-service booking management, two-way SMS arrival tunneling, anonymized WebRTC voice call signaling, and pool-safe Server-Sent Events (`SSE`) for the thin Android Employee hardware shell.

## 2. Architecture & Key Files

- `backend/main.py`: FastAPI application composition root, lifespan background workers, `Cache-Control: no-store` response middleware, and role-first `require_basic_auth` RBAC enforcement (`resolve_request_role` evaluated before public-route and empty-password checks).
- `backend/mobilemessage_service.py`: Unified single-line (`"primary"`) SMS/MMS gateway adapter supporting dual-active inbound (`androidGatewayEnabled` + `mobilemessageEnabled`) and `outboundProvider` defaulting to `"android_gateway"` (`/api/3rdparty/v1/message` with `<=36`-char UUIDv5 message IDs, optional SIM slot `1..3`, automatic outbound MMS image resizing/compression to `<= 280 KB` via `_prepare_mms_attachments()`, HTTP `200`/`201`/`202` state verification, and phone-scrubbed fail-closed `delivery_error()`).
- `backend/core/`: Leaf infrastructure modules (`config.py`, `constants.py`, `database.py`, `clients.py`, `state.py`, `utils.py`) providing `CALENDAR_MUTATION_LOCK`, `WEBRTC_SIGNAL_LOCK`, `EMPLOYEE_EVENT_WAKEUP`, and additive SQLite schema upgrades (`ensure_additive_schema`, `init_db`).
- `backend/models/domain.py`: SQLAlchemy ORM models including `Thread`, `Message`, `CalendarEvent`, `ArrivalSession` (`link_nonce`, `client_last_seen_at`), `ArrivalChatMessage`, `ArrivalCallSession`, `EmployeeAppEvent`, `OperationsAction`, and `OperationsNotification` (`operations_notifications` table).
- `backend/schemas/domain.py`: Pydantic v2 boundary validation models (`MobileMessageConfigInput`, `EmployeeAppSettingsInput`, `ArrivalTokenInput`, `ArrivalRescheduleInput`, `WebRtcSignalOfferInput`, `WebRtcSignalAnswerInput`, `WebRtcIceInput`).
- `backend/services/employee_service.py`: PBKDF2-HMAC-SHA256 password hashing, `redact_phone_numbers`, `employee_app_config.json` persistence, `compute_frontend_build_id`, `publish_employee_event`, and connection-pool-safe async SSE streaming (`15s` `: keepalive\n\n` heartbeats and 7-day retention).
- `backend/services/auth_service.py`: Separate HMAC signing keys for `admin` (`admin:{APP_PASSWORD}`) and `employee` (`employee:{APP_PASSWORD}:{password_hash}` with `authEpoch` revocation) and default-deny `is_employee_allowed_request`.
- `backend/services/media_asset_service.py`: Neutral image-sniffing (`JPEG`, `PNG`, `WebP` up to `5 MB`), Pillow-based outbound MMS image optimization (`optimize_mms_image_attachment()`, `MMS_MAX_TOTAL_IMAGE_BYTES = 280 KB`), atomic file/JSON write helpers, and `parking_image` persistence (`DATA_DIR/static/parking_image.{ext}` + `DATA_DIR/parking_image.json`).
- `backend/services/arrival_service.py` & `backend/routes/arrival.py`: `Australia/Hobart` timezone-safe arrival windows, deterministic 16-17 character base-62 short links, exact mathematical interval subtraction for self-service rescheduling, fail-closed Google Calendar sync, inbound SMS arrival tunneling, and WebRTC signaling.
- `backend/routes/employee.py`, `backend/routes/settings.py`, `backend/routes/booking.py`, `backend/routes/sms.py`, `backend/routes/misc.py`: Domain `APIRouter` modules mounted in `backend/main.py` (`employee_router` mounted above `misc_router`) and tracked in `docs/refactor/route_baseline.json`.

## 3. Setup, Configuration & Dependencies

- **Runtime**: Python `3.11+` with FastAPI, SQLAlchemy, Pydantic v2, `requests`, `pillow`, and `zoneinfo` (`Australia/Hobart` business timezone).
- **Environment Variables** (documented in `backend/.env.example`):
  - `PORT` (default `8025`), `APP_USERNAME` (default `admin`), `APP_PASSWORD` (required before `employeeEnabled` can be turned on), `PUBLIC_APP_URL` (default `http://localhost:5190` in local dev).
  - `ANDROID_SMS_GATEWAY_URL`, `ANDROID_SMS_GATEWAY_USER`, `ANDROID_SMS_GATEWAY_PASSWORD`, `ANDROID_SMS_GATEWAY_SIM_NUMBER`, `ANDROID_SMS_GATEWAY_WEBHOOK_SECRET` (primary `android-sms-gateway` settings, with read-only seed fallback from `ANDROID_GATEWAY_WAKEUP_*`).
  - `ANDROID_GATEWAY_TOKEN` (optional Bearer authorization token for relay doorbell wake-up and heartbeat pings to `sms-gateway-hub`).
  - `MOBILEMESSAGE_USERNAME`, `MOBILEMESSAGE_PASSWORD`, `MOBILEMESSAGE_SENDER` (optional MobileMessage Australia credentials).
  - `WEBRTC_TURN_URLS` (or `WEBRTC_TURN_URL`), `WEBRTC_TURN_USERNAME`, `WEBRTC_TURN_PASSWORD`, `WEBRTC_FORCE_RELAY` (optional TURN relay configuration for carrier CGNAT traversal).
  - `OPENAI_API_KEY`, `CALENDAR_ID`, `GOOGLE_SERVICE_ACCOUNT_JSON`.
- **Persisted Configuration Files & Static Artifacts** (`DATA_DIR` on `/data/data` Fly volume or local `backend/data/`): `mobilemessage.json`, `employee_app_config.json`, `arrival_link_secret.key`, `working_hours.json`, `availability_config.json`, `booking_reminders_sent.json`, `provider_avatar.json` + `static/provider_avatar.{jpg,png,webp}`, `parking_image.json` + `static/parking_image.{jpg,png,webp}`, and optional `static/assistant-ui-employee.apk` served by `GET /employee.apk` and `GET /static/employee.apk`.

## 4. Core Workflows & Contracts

- **Role-First Authentication & Employee RBAC**:
  - `GET /api/auth/status` and `POST /api/auth/login` return `{"authenticated": bool, "role": "admin" | "employee" | None}`.
  - `POST /api/settings/employee-app` rejects `employeeEnabled=True` with `409 Conflict` when `APP_PASSWORD` is unset.
  - Authenticated `employee` sessions receive `403 Forbidden` on all non-allowlisted endpoints, including public mutation routes such as `POST /api/calendar/bookings`.
- **Dual-Active Inbound SMS -> Unified `android-sms-gateway` Outbound**:
  - Inbound SMS messages from both `POST /webhook/inbound` (`androidGatewayEnabled`, optional `androidGatewayWebhookSecret`, `phoneNumber`/`sender` normalization, `messageId` deduplication) and `POST /webhooks/sms` (`mobilemessageEnabled`) route into the single `"primary"` line and enforce three inbound safety guards (returning HTTP `200 {"status": "ignored", "reason": ...}` to prevent gateway retry storms): (1) AU mobile prefix validation (`is_allowed_au_mobile_sender`: digits-only `614`/`04` after stripping formatting and one optional `+`, reason `invalid_sender_prefix`), (2) self-sender blocking when `sender == recipient` or `sender` matches a configured own business line (`mobilemessage.json` `sender`, `ANDROID_GATEWAY_WAKEUP_PHONE`, `MOBILEMESSAGE_SENDER`, reason `self_sender`), and (3) a 5-minute (`300s`) outbound-echo guard against recent `system`/`agent` thread messages (reason `outbound_echo`).
  - All outbound calls to `mobilemessage_service.send_sms()` and `send_mms()` route through `outboundProvider` (`"android_gateway"` by default) and fail closed (`status="error"`, HTTP `502` on interactive replies and wake-up links) whenever delivery is unconfigured, disabled, or rejected. Outbound `send_mms()` automatically resizes/compresses image attachments via `optimize_mms_image_attachment()` to fit within `MMS_MAX_TOTAL_IMAGE_BYTES` (`280 KB` total, budgeted per attachment) without mutating caller inputs, failing closed on invalid base64 or undecodable images.
  - `POST /api/threads/{thread_id}/reply-mms` (admin-only, multipart `file` + optional `text`, `agentId`, `clientRequestId`) validates image size (`<= 5 MB`, `413`), magic bytes (`JPEG`/`PNG`/`WebP`, `415`), and caption length (`<= 1600`, `422`) before acquiring `OUTBOUND_SMS_SEND_LOCK`, deduplicates solely on `clientRequestId` (`manual-reply:{clientRequestId}`), dispatches via `mobilemessage_service.send_mms()`, fails closed (`502`) before writing any snapshot or DB row, and persists an immutable snapshot under `DATA_DIR/static/thread_mms/{message_id}.{ext}` with `messages.image_url = "/api/settings/thread-mms/{message_id}"`; admin-only `GET/HEAD /api/settings/thread-mms/{message_id}` serves snapshots with `Cache-Control: no-store`.
- **Customer `/arrival` Window, Reschedule/Cancel & Two-Way Tunnel**:
  - `POST /api/arrival/status` returns `200 OK` with `windowState: "too_early" | "open" | "expired" | "closed"`, `canCheckIn`, `canModifyBooking`, `canMessage`, `canVoiceCall`, `parkingImageUrl` (`""` when unset or `/api/public/parking-image?v={updatedAt}`), and sanitized booking details.
  - Admin-only `GET/POST/DELETE /api/settings/parking-image` manages the arrival parking photo (`5 MB` max, `413`/`415` validation), while public `GET/HEAD /api/public/parking-image` serves the image with `Cache-Control: no-store` (`404` when absent).
  - `POST /api/arrival/slots`, `POST /api/arrival/reschedule`, and `POST /api/arrival/cancel` serialize mutations via `CALENDAR_MUTATION_LOCK`, perform exact mathematical interval subtraction of `[old_start, old_end]` when no other non-cancelled SQLite booking overlaps, fail closed (`502`) on Google Calendar errors, clear `_cache`, and remove stale reminder markers from `booking_reminders_sent.json`.
  - `POST /api/arrival/admin/sessions/{session_id}/messages` accepts `ProviderArrivalMessageInput` (`text` + optional `quickReplySlot` in `0..5`), sending outbound SMS (or MMS with the slot's image when present) before committing `ArrivalChatMessage` (`image_url` column) and writing an immutable snapshot under `DATA_DIR/static/arrival_chat/{message_id}.{ext}` so failed dispatches never create phantom sent messages or orphan snapshots. When `quickReplySlot == 3` (`"I'm ready"`) and `_resolve_booking_show_duration(booking)` is `True`, it arms `booking_end_alarm_at` for `max(1, duration_mins - 5)` minutes if not already armed or acknowledged.
  - `POST /api/arrival/admin/sessions/{session_id}/ack-end-warning` (admin/employee) acknowledges and silences the 5-minute `booking_end_warning` alarm (`booking_end_alarm_acked_at`, clears `booking_end_alarm_at` / `booking_end_alarm_active`, emits `alert_silenced` for `booking_end:{session_id}`, and returns the updated `_arrival_payload`).
  - `PUT /api/arrival/admin/quick-replies` persists customizable arrival-chat quick-reply chips, `POST`/`DELETE /api/arrival/admin/quick-replies/{slot}/image` (employee-safe) manages per-slot quick-reply images (`5 MB` max, `413`/`415` validation, emits `config_updated` SSE), and public `GET/HEAD /api/public/arrival-quick-reply-image/{slot}` and `GET/HEAD /api/public/arrival-chat-image/{message_id}` serve images with `Cache-Control: no-store` (`404` when absent).
  - `GET /api/employee/voice-trigger-settings` and `PUT /api/employee/voice-trigger-settings` (employee & admin, `401` for public; `VoiceTriggerSettingsInput`) and `POST /api/settings/employee-app` (`EmployeeAppSettingsInput` optional `voiceTrigger*` fields) validate and atomically persist `voiceTriggerEnabled`, `voiceTriggerPhrase` (`3..100` chars when enabled), `voiceTriggerMessage1`, and `voiceTriggerMessage2` (`1..300` chars) to `employee_app_config.json`, incrementing `configVersion` and emitting `config_updated` SSE (`400` on validation errors).
  - `POST /api/settings/learnings/{entry_id}/archive` marks a learned rule archived (`status="archived"`, `review_status="approved"`, `retrieval_enabled=False`) so operators can retain historical rules without prompt injection.
- **Employee SSE & WebRTC Voice Call Signaling**:
  - `GET /api/employee/events` streams declarative alert envelopes (`new_booking`, `customer_arrival`, `arrival_message`, `booking_end_warning`, `incoming_call`, `call_updated`, `call_ended`, `alert_silenced`, `config_updated`) without `Depends(get_db)`, opening short-lived `with db_session():` blocks inside `asyncio.to_thread(...)`.
  - `/api/arrival/{client|admin/sessions}/{session_id}/call*` coordinates SDP offers/answers and batched ICE candidates (`<=64`) under `WEBRTC_SIGNAL_LOCK` with `409` glare protection, composite `(call_id, session_id)` verification, `45s` ring expiry, and fail-closed wake-up SMS when calling an offline customer.
- **Onboard Coding Agent Lifecycle, Concurrency, Watchdog & Notifications**:
  - `GET /api/settings/coding-tasks`, `POST /api/settings/coding-tasks` (accepting optional `turboMode`), `POST /api/settings/coding-tasks/{task_id}/propose-release`, `POST /api/settings/coding-tasks/{task_id}/deploy`, and `POST /api/settings/coding-tasks/{task_id}/requeue` expose the canonical coding-task lifecycle (`queued`, `claimed`, `running`, `test_failed`, `review_ready`, `stale`, `deployment_awaiting_approval`, `deploying`, `deployed`, `failed`), per-`conflict_key` parallelism up to `OPS_AGENT_MAX_CONCURRENT_TASKS` (default `3`, clamped `1..10`), and single-deployment locking.
  - `start_coding_task_watchdog_worker()` (started in `lifespan`, polling every `25s` via `run_coding_task_watchdog_tick()`) and `_operations_handle_worker_report()` invoke `_operations_auto_advance_task()` (guarded by `_operations_watchdog_state_lock` and `watchdog_notified_states` dedupe) to automatically prepare release proposals on `review_ready` (or auto-propose and auto-deploy when `turboMode=True` and `OPS_AGENT_ALLOW_DEPLOY=true`, retrying cleanly on `deployment_busy`), and post assistant summaries to `OperationsChatMessage` on `review_ready`, `test_failed`, `stale`, `deployed`, and `failed`.
  - `POST /api/internal/operations/worker-claim` and `POST /api/internal/operations/worker-report` authenticate GitHub Actions workers via OIDC Bearer tokens (`operations_github_oidc_verifier`) and emit durable `OperationsNotification` rows served by `GET /api/settings/operations-notifications`, `POST /api/settings/operations-notifications/{notification_id}/read`, and `POST /api/settings/operations-notifications/read-all`.

## 5. Data Safety & Isolation

- **Zero Customer Phone Exposure to Employees or Public Links**:
  - `redact_phone_numbers()` scrubs Australian (`04xx`, `02/03/07/08`, `+61`, `614`) and international phone patterns (`[redacted-phone]`) across `delivery_error()`, employee-facing `502` error details, booking `summary`/`clientName`/`serviceName`, arrival chat messages, and `EmployeeAppEvent.payload_json`.
  - `customerPhone`, `notes`, `threadId`, and `smsAccountKey` are stripped from all `employee` responses and all public `/api/arrival/*` payloads.
- **Secret Protection**: `GET /api/settings/mobilemessage` and `GET /api/settings/employee-app` never return plaintext passwords, PBKDF2 hashes, TURN credentials, or webhook secrets.
- **Additive Non-Destructive Persistence**: SQLite migrations in `ensure_additive_schema()` and `init_db()` strictly add columns/tables (`link_nonce`, `client_last_seen_at`, `arrival_chat_messages.image_url`, `messages.delivery_status`, `messages.gateway_message_id`, `messages.image_url`, `calendar_events.show_duration`, `arrival_sessions.booking_end_alarm_*`, `employee_app_events`, `arrival_call_sessions`) without dropping or rewriting existing data.

## 6. Known Issues, Edge Cases & Outstanding Work

- **Direct Peer-to-Peer WebRTC IP Visibility**: When `webrtcForceRelay` is `false` and no TURN server is configured, standard WebRTC ICE negotiation exchanges peer IP candidates directly between endpoints; operators requiring strict network IP masking should configure `webrtcTurnUrls` (`turn:`/`turns:` on `:3478` and `:443`) and enable `webrtcForceRelay`.
- **Google Calendar Merged Free/Busy Blocks**: Google Calendar `freebusy` queries merge back-to-back appointments into anonymous intervals; `subtract_busy_interval()` safely carves out `[old_start, old_end]` only after verifying in SQLite that zero other non-cancelled bookings overlap that interval.
- **Legacy Pre-Nonce Arrival Links**: Pre-migration `arrival_sessions` rows lacking `link_nonce` preserve their original `invite_token_hash` inside `client_token_hash` whenever `ensure_arrival_invite_token()` mints a deterministic short code for a wake-up SMS, keeping both links valid.
- **Production Employee APK Volume Upload**: Because `.apk` binaries and `android/` are excluded from Git and Docker builds, `GET /employee.apk` and `GET /static/employee.apk` return `404` on Fly.io until `assistant-ui-employee.apk` is uploaded to `/data/data/static/assistant-ui-employee.apk` on the `assistant-ui-hub` persistent volume.

## 7. Verification & Testing Commands

Run the backend automated verification suites from the repository root (`f:\Projects\assistant-ui`):

```powershell
# Route baseline parity check (validates 100% sync with docs/refactor/route_baseline.json)
python -m pytest backend/test_route_parity.py -q

# Targeted Employee RBAC, SSE, Unified SMS Gateway, Arrival Window & WebRTC suites
python -m pytest backend/test_voice_trigger_settings.py backend/test_employee_rbac_and_events.py backend/test_employee_and_arrival_v2.py backend/test_mobilemessage_service.py backend/test_pending_gateway_sms.py backend/test_thread_mms_reply.py backend/test_arrival_chat.py backend/test_customer_arrival.py backend/test_iphone_webhook.py -q

# Full backend pytest suite
python -m pytest backend/ -q
```
