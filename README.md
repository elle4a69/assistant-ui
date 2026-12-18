# SMS Triage Dashboard, Calendar Booking Agent & Anonymized Arrival Platform

## 1. Purpose & Scope

Assistant UI is a full-stack SMS operations console, unified two-sided AI booking and appointment assistant, self-service customer arrival portal, and install-once Android User hardware bridge for an Australian service business (`Australia/Hobart` timezone). It unifies customer SMS triage, Google Calendar / SQLite appointment scheduling, phone-scrubbed User RBAC, `±30m` arrival check-in, in-room overlap deferral with automated wait & contextual follow-up replies, self-service rescheduling and cancellation, 5-minute end-of-booking warnings, Bird-in-the-Hand & Smart Ripple late-client management, Daily Tally accounting, Rachel (`gpt-live-1.1` voice relay -> `gpt-6-luna` reasoning brain) with a 6-action Programmable Demo Sandbox, and anonymized browser-to-app WebRTC voice calling.

For the complete human-readable operator and user handbook, see [docs/APPLICATION_MANUAL.md](file:///f:/Projects/assistant-ui/docs/APPLICATION_MANUAL.md). For backend service contracts, database models, and endpoint reference, see [backend/README.md](file:///f:/Projects/assistant-ui/backend/README.md).

## 2. Architecture & Key Files

- `backend/`: FastAPI (`Python 3.11+`), SQLAlchemy, and SQLite (`WAL`) composition root (`backend/main.py`, [backend/README.md](file:///f:/Projects/assistant-ui/backend/README.md), `backend/.env.example`):
  - `backend/mobilemessage_service.py` & `backend/routes/sms.py`: Dual-active inbound SMS ingestion (`POST /webhook/inbound` for `android-sms-gateway` + `POST /webhooks/sms` for MobileMessage Australia) feeding the single `"primary"` line, with unified outbound routing (`outboundProvider="android_gateway"` default via `/api/3rdparty/v1/message`).
  - `backend/services/auth_service.py` & `backend/services/user_service.py`: Role-first RBAC middleware (`resolve_request_role` evaluated before public-route and empty-password checks), PBKDF2-HMAC-SHA256 user credentials, `authEpoch` session revocation, `redact_phone_numbers()`, and connection-pool-safe async SSE (`GET /api/user/events`).
  - `backend/services/arrival_service.py`, `backend/routes/arrival.py` & `backend/services/booking_service.py`: `Australia/Hobart` `±30m` arrival windows, deterministic 16–17 character `/a/{code}` short links, `CALENDAR_MUTATION_LOCK` self-service reschedule/cancel with exact mathematical interval subtraction, fail-closed Google Calendar sync, inbound SMS arrival tunneling, in-room overlap deferral & AI follow-ups, 2-min/6-min/5-min-end alarms, and `WEBRTC_SIGNAL_LOCK` voice call signaling.
  - `backend/services/appointment_workflow_service.py`, `backend/routes/ui_agent.py`, `backend/services/demo_sandbox_service.py` & `backend/services/diagnostic_service.py`: Autonomous late-client Bird-in-the-Hand / Smart Ripple workflow, delayed scheduled tasks, pending information requests, Rachel (`gpt-live-1.1` -> `gpt-6-luna`), 6-action local Programmable Demo Sandbox, per-user `RachelMemory`, and 8-step Diagnostics.
- `frontend/`: React 18, TypeScript, Vite 5, Tailwind CSS 4, and `@assistant-ui/react`:
  - `frontend/src/App.tsx` & `frontend/src/BookingsView.tsx`: Full Admin console plus zero-403 User shell (`Bookings | Availability | Daily Tally | Arrivals | Assistant` + `Guide` + Android `Device Alerts`) displaying only phone-scrubbed Client Name, Service, Date/Time, and `$` Price.
  - `frontend/src/ArrivalClientView.tsx`, `frontend/src/ArrivalProviderView.tsx` & `frontend/src/useArrivalVoiceCall.ts`: Customer `/arrival` portal (`sessionStorage` token persistence before `history.replaceState`, top booking summary card, live check-in unlock, inline reschedule/cancel, two-way chat, and `10s` fail-closed WebRTC voice call bar) and Provider `/arrivals` workspace.
  - `frontend/src/AppointmentAssistantView.tsx` & `frontend/src/ui-agent/`: Unified Rachel voice & chat workspace (`/assistant` and `/assistant?tab=questions`), Demo Sandbox modal, floating cross-page Voice Orb, and Diagnostics drawer.
  - `frontend/src/SettingsView.tsx`: Admin configuration for prompts, services, availability, Dual-Active SMS Transport (`outboundProvider`, Android SMS Gateway, MobileMessage), and User App / Arrival Window / WebRTC TURN settings.
- `android/`: Thin native Kotlin Android shell (`minSdk 26`, `targetSdk 34`) providing a live server WebView, origin-locked WebRTC audio bridge (`MODE_IN_COMMUNICATION`), `specialUse` SSE ForegroundService, offline SMS trigger receiver, and crash-safe 100%-volume `AlarmEngine`.
- [docs/APPLICATION_MANUAL.md](file:///f:/Projects/assistant-ui/docs/APPLICATION_MANUAL.md) & `backend/data/assistant_app_knowledge.json`: Complete human-readable Application Manual (User, Admin/Operations, and Client surfaces + Quick Reference defaults) and the structured agent-readable knowledge injected by role into `backend/routes/ui_agent.py`.
- `docs/INTEGRATION_SPECIFICATION.md` & `docs/refactor/route_baseline.json`: System integration specification and automated FastAPI route parity baseline.

## 3. Setup, Configuration & Dependencies

### Prerequisites
- **Python**: `3.11+`
- **Node.js**: `20+` (`npm 10+`)
- **Google Cloud Service Account** (Optional): Save as `backend/service_account.json` or configure `GOOGLE_SERVICE_ACCOUNT_JSON` for live Google Calendar sync; when absent, the backend uses its SQLite `calendar_events` store.

### Backend Setup (`Port 8025`)
1. Copy [backend/.env.example](file:///f:/Projects/assistant-ui/backend/.env.example) to `backend/.env` and configure `APP_USERNAME`, `APP_PASSWORD`, `ANDROID_SMS_GATEWAY_*`, optional `MOBILEMESSAGE_*`, and optional `WEBRTC_TURN_*`.
2. Install dependencies and start FastAPI on port `8025`:
   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\activate
   pip install -r requirements.txt
   uvicorn main:app --reload --port 8025
   ```

### Frontend Setup (`Port 5190`)
1. Copy [frontend/.env.example](file:///f:/Projects/assistant-ui/frontend/.env.example) to `frontend/.env`:
   ```env
   VITE_API_BASE=http://localhost:8025
   ```
2. Install dependencies and launch Vite on port `5190` (redirecting `TMP`/`TEMP` and npm cache to `F:\` when `C:\` space is constrained):
   ```powershell
   New-Item -ItemType Directory -Force -Path f:\Projects\assistant-ui\.npm-tmp
   $env:TMP='f:\Projects\assistant-ui\.npm-tmp'
   $env:TEMP='f:\Projects\assistant-ui\.npm-tmp'
   $env:npm_config_cache='f:\Projects\assistant-ui\.npm-cache'
   cd frontend
   npm install
   npm run dev
   ```
3. Open `http://localhost:5190` in your browser.

### Optional FastAPI Bookings Discovery Adapter
The conversational assistant supports an optional external discovery adapter (`BOOKING_BACKEND=legacy` by default):
```env
BOOKING_BACKEND=fastapi
FASTAPI_BOOKINGS_URL=https://bookings.example.com
FASTAPI_BOOKINGS_TENANT=tenant-slug
FASTAPI_BOOKINGS_TOKEN=<runtime-secret>
BOOKING_TIMEZONE=Australia/Hobart
```

## 4. Core Workflows & Contracts

### Function-by-Function Overview

- **Bookings Hub (`Bookings | Arrivals | Tally`) & Hobart Date Picker (`/bookings`)**:
  - Top-level hub tabs switch between `Bookings`, `Arrivals`, and `Tally`, paired with an `Australia/Hobart` date picker (`Previous Day` / `Today` / `Next Day`).
  - Displays phone-scrubbed appointments (Client Name, Service, Date/Time, `$` Price, and live Status) for Tori, while Admin retains full phone visibility, manual booking creation, and manual status overrides.
- **Availability, Working Hours & Quiet Hours (`/availability`)**:
  - Manages enabled working days, shift open/close hours, breaks, and days off in `Australia/Hobart`.
  - When `notifyOnlyDuringScheduledHours` is enabled, audio alerts are active strictly inside `[shift_start - 30 min, shift_end]` in `Australia/Hobart` and muted outside that window.
- **Early Client Arrival & Check-In Window (`/a/{code}` -> `/arrival#invite={code}`)**:
  - Opening `/a/{code}` redirects to `/arrival#invite={code}`; `ArrivalClientView.tsx` saves `arrival.inviteToken` in `sessionStorage` strictly before `window.history.replaceState(null, '', '/arrival')` so reloads never lose session state.
  - Displays Service Booked, `Australia/Hobart` Date & Time, and `$` Price at the top of the page even days before check-in opens.
  - Default check-in window runs from **30 minutes before** to **30 minutes after** booking start. Before the window opens, clients see a `"Check-In Not Open Yet"` modal and `"I’ve arrived"` unlocks automatically on the second `now >= windowOpensAt`. Inside the window, clients can also use inline **Change Booking Time** (`POST /api/arrival/slots` -> `POST /api/arrival/reschedule`), **Cancel Booking** (`POST /api/arrival/cancel`), two-way SMS-mirrored chat, and anonymized WebRTC audio calling (`10s` fail-closed ICE watchdog).
- **In-Room Overlap & Deferred Waiting (`Waiting — In Room Deferred`)**:
  - When Tori is already in a room with an active client, the active finish time is computed as `room_end = room_details_sent_at + booking_duration`.
  - If the next client checks in before `room_end`, their card enters `Waiting — In Room Deferred`, sets `deferred_loud_alert_at = room_end`, and plays a gentle 1-burst `"Next Client Arrived (Waiting)"` notification instead of a full loud siren.
  - An automatic wait SMS is dispatched **60–90 seconds** later using a natural **5-minute rounded wait estimate** (`<= 5m` -> `"a few minutes"`, `6..7m` -> `"about 5 minutes"`, `8..12m` -> `"about 10 minutes"`, `13..17m` -> `"about 15 minutes"`, `18..22m` -> `"about 20 minutes"`, etc. — never odd exact numbers like `11` or `14`), a casual excuse (**never** mentioning another client), and asking the client to hang tight **in their car** (in the car park or out on the street — never "outside the door"):
    - Short wait (`<= 12m`): *"Thanks for letting me know you're here! I'm just hopping out of the shower and will be ready in {wait_phrase}. Hang tight in your car and I'll message you as soon as I'm ready for you."*
    - Longer wait (`> 12m`): *"Thanks for letting me know you're here! I'm running a little behind — just ducked out to grab a bottle of wine and will be back in {wait_phrase}. Hang tight in your car and I'll message you as soon as I'm ready for you."*
  - If the waiting client sends a follow-up message later (e.g., 10 minutes later while Tori is still in the room), the system sends a debounced **30–45 second** contextual AI reply in Tori's first-person voice using the **updated 5-minute rounded wait estimate** (`<= 220` chars), **sticking to the exact casual excuse already used in the chat** so Tori can reinforce it when they walk in, referring to them as waiting **in their car** (never "outside the door"), and never revealing room details or hinting at another client. Any manual reply by Tori immediately cancels pending automatic wait/AI replies.
  - As soon as `now >= room_end`, the waiting arrival promotes automatically to the full loud `customer_arrival` alarm.
- **Arrival Validation, 2-Minute & 6-Minute Follow-Up Alarms (`/arrivals`)**:
  - `confirmedArrived` requires both check-in activation and at least one client message (`Arrived` status only; legacy `done` status removed).
  - Acknowledging an arrival alert without sending a message to the client arms a mandatory **2-minute** `"You must message the client"` follow-up alarm.
  - Sending Quick Reply Slot 0 (`"5min"`) arms a mandatory **6-minute** follow-up alarm; sending any other reply clears pending follow-up alarms.
- **5-Minute End of Booking Warning & In-Booking Mute (`muteAudioDuringActiveBooking`)**:
  - Sending Quick Reply Slot 3 (`"I'm ready"` / room details) arms the 5-minute warning at `room_details_sent_at + booking_duration - 5 min`.
  - The warning rings for up to **30 seconds** per burst and re-fires every **90 seconds** (max **10 times** / **15 minutes** past booking end) until acknowledged via `ack-end-warning`.
  - `muteAudioDuringActiveBooking` silences normal audio alerts while Tori is with an active client, **except** `booking_end_warning` and `admin_manual_alarm`, which are always exempt.
- **Bird in the Hand & Smart Ripple (`>= 15m` Overlap)**:
  - When a late Client A gives an ETA, the assistant locks in the client on the way (`allow_overlap=True`). Overlaps `< 15 min` are absorbed by buffers.
  - If moving Client A creates a single **`>= 15 min`** physical overlap with Client B, the Smart Ripple protocol sends a casual first-person ETA check to Client B without mentioning Client A. If Client B is already late enough, Client B is moved automatically; otherwise the assistant requests `max(10, overlap - 15)` minutes of pushback and escalates if Client B declines or if `> 1` booking / ripple depth `>= 1` would be affected.
- **1-Hour Booking Reminder, 30-Minute ETA Cooldown, 25-Minute Silent No-Show Auto-Cancel & 30-Minute Admin Takeover Pause**:
  - 1-hour reminders enforce `MIN_BOOKING_REMINDER_LEAD_TIME = 2h` so recently booked appointments are not spammed.
  - A **30-minute ETA cooldown** suppresses duplicate automated overdue check-ins after a 1-hour reminder or workflow follow-up.
  - At **25 minutes overdue** with zero client reply, the system silently auto-cancels the Google Calendar event, SQLite booking, and arrival session; if the client replied, it flags `Cancel Booking` / `Dismiss` action buttons instead.
  - Any manual Admin reply triggers a **30-minute Admin takeover pause** that suspends background automation only (explicit staff/Tori assistant commands are never blocked).
- **Delayed / Scheduled Assistant Tasks**:
  - Supports `cancel_booking`, `send_message`, and `reschedule_booking` scheduled **30 seconds to 7 days** ahead (with optional `only_if_not_arrived` and `notifyClient` guards), processed every 15 seconds even if autonomous workflow is turned off.
- **Pending Questions & Auto-Learning (`/assistant?tab=questions`)**:
  - Escalated unknown client questions fire a gentle 2-beep normal-volume alert.
  - Clicking **Save & Reply** persists durable knowledge to `learned_information.jsonl` first (even if the SMS thread already moved on -> `saved_only`) and replies to the client in Tori's voice when still relevant.
  - `demo:*` questions stay 100% local with zero SMS dispatches and zero writes to `learned_information.jsonl`.
- **Daily Tally (`/tally`)**:
  - 6 columns (`Client / Service | Arrived | Net | Extras | Gross | 40% Net`) with a fixed bottom totals footer for the selected `Australia/Hobart` date (counting `confirmedArrived` bookings only).
  - Automatic `natural` add-on deduction into `Extras`, `Net = max(0, Gross - Extras)`, and `40% Net = round(Net * 0.4, 2)`.
- **Rachel (`gpt-live-1.1` Voice Relay -> `gpt-6-luna` Reasoning Brain) & Programmable Demo Sandbox (`/assistant`)**:
  - **Role split**: Tori SMS agents text clients directly and take bookings, while Rachel sits in the middle overseeing every screen, checking live schedules/tallies, moving bookings, answering questions, and running live demos.
  - `gpt-live-1.1` is a lean voice relay (`< 2,000` chars) speaking at a calm, relaxed, unhurried pace and delegating every request to `gpt-6-luna` (`POST /api/ui-agent/chat/stream`), which freely navigates (including `/assistant?tab=questions`) and triggers 6 local zero-SMS `demo_sandbox_action` tools (`simulate_booking`, `simulate_arrival`, `simulate_overlap_arrival`, `simulate_question`, `simulate_end_of_booking`, `reset_demo`) with a `1.8s` demo siren cap, per-user long-term memory (`rachel_memories`), and an 8-step Diagnostics runbook.
  - **Business Assistant via Rachel**: Tori can report a bug or glitch to Rachel (`submit_support_ticket`); the ticket is phone-scrubbed, tagged `user_assistant`, and waits for Admin approval (never auto-deploys). Admin can also run the 19 Business Assistant tools through Rachel (`business_tool`, admin-only, max 3 server hops per request). Rachel navigates first, verifies the new screen, then narrates. See `backend/README.md` for the contracts.
- **Dual-Active Single-Line SMS & Role-First User RBAC**:
  - Both `POST /webhook/inbound` (`androidGatewayEnabled`, optional `androidGatewayWebhookSecret`) and `POST /webhooks/sms` (`mobilemessageEnabled`) feed the single `"primary"` line with `inbound_webhook_receipts` deduplication; outbound `mobilemessage_service.send_sms()` routes through `outboundProvider` (`"android_gateway"` default) and fails closed (`HTTP 502`) on delivery errors.
  - `POST /api/settings/user-app` requires a non-empty admin `APP_PASSWORD` (`409 Conflict` otherwise), and `require_basic_auth` resolves session roles before public-route checks so `user` sessions receive `403 Forbidden` on non-allowlisted endpoints.

## 5. Data Safety & Isolation

- **Strict Phone-Number Scrubbing**: `redact_phone_numbers()` strips Australian and international phone numbers (`[redacted-phone]`) from user booking summaries, arrival chats, `502` gateway error messages, and `user_app_events` SSE payloads. Public `/api/arrival/*` and user API payloads omit `customerPhone`, `notes`, and `threadId`.
- **WebRTC Peer IP Privacy (`webrtcForceRelay`)**: Standard peer-to-peer WebRTC ICE negotiation exchanges endpoint IP candidates directly unless relayed. Operators requiring strict peer IP masking and carrier 4G/5G CGNAT traversal should configure `webrtcTurnUrls` (`turn:` on `:3478` and `turns:` on `:443?transport=tcp`) and enable **`webrtcForceRelay`** (`iceTransportPolicy: 'relay'`) in **Settings -> User App, Arrival Window & Voice Calling**.
- **Additive SQLite Schema & Rollback Procedure**:
  - Startup migrations (`ensure_additive_schema` and `init_db`) are strictly additive: columns `link_nonce` and `client_last_seen_at` on `arrival_sessions`, plus new tables `user_app_events` and `arrival_call_sessions`.
  - **Rollback**: Because zero existing columns or tables are altered destructively, rolling back application code leaves existing `threads`, `messages`, `calendar_events`, and `arrival_sessions` intact. If full schema cleanup is ever desired after a code rollback (with the service stopped and after backing up `assistant.db`), run `DROP TABLE IF EXISTS arrival_call_sessions; DROP TABLE IF EXISTS user_app_events;` (`link_nonce` and `client_last_seen_at` are nullable and ignored by older builds).

## 6. Known Issues, Edge Cases & Outstanding Work

- **FastAPI Bookings Write Cutover**: When `BOOKING_BACKEND=fastapi` is enabled, external discovery uses FastAPI Bookings while final conversational booking creation remains on the Google Calendar / SQLite adapter until upstream client/provider staging is wired.
- **Google Calendar Merged Free/Busy Intervals**: Google Calendar `freebusy` merges back-to-back bookings into single anonymous busy blocks; self-service rescheduling safely carves out `[old_start, old_end]` via `subtract_busy_interval()` only after verifying in SQLite that zero other non-cancelled bookings overlap that interval.
- **Legacy Pre-Phase-1 Multi-Line Tests**: A subset of older historical test files in `backend/` and `frontend/test/` still reference the retired `"secondary"` SMS line or assume an empty local `backend/.env` `APP_PASSWORD`; all active single-line, arrival, webhook, RBAC, SSE, and route-parity suites pass cleanly.

## 7. Verification & Testing Commands

Run automated backend and frontend verification from `f:\Projects\assistant-ui`:

```powershell
# 1. Backend route parity, webhook, SMS gateway, RBAC, SSE, arrival, UI agent & demo sandbox suites
python -m pytest backend/test_route_parity.py backend/test_demo_sandbox.py backend/test_ui_agent.py backend/test_iphone_webhook.py backend/test_mobilemessage_service.py backend/test_admin_auth_shell.py backend/test_arrival_chat.py backend/test_customer_arrival.py backend/test_user_rbac_and_events.py backend/test_user_and_arrival_v2.py -q

# 2. Frontend unit tests & production TypeScript + Vite build
$env:TMP='f:\Projects\assistant-ui\.npm-tmp'
$env:TEMP='f:\Projects\assistant-ui\.npm-tmp'
$env:npm_config_cache='f:\Projects\assistant-ui\.npm-cache'
node --test f:\Projects\assistant-ui\frontend\test\user_arrival_v2.test.mjs
npm --prefix f:\Projects\assistant-ui\frontend run build
```
