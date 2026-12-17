# SMS Triage Dashboard, Calendar Booking Agent & Anonymized Arrival Platform

## 1. Purpose & Scope

Assistant UI is a full-stack SMS operations console, AI booking assistant, self-service customer arrival portal, and install-once Android User hardware bridge for an Australian service business (`Australia/Hobart` timezone). It unifies customer SMS triage, Google Calendar / SQLite appointment scheduling, phone-scrubbed User RBAC, `±30m` arrival check-in, self-service rescheduling and cancellation, two-way SMS arrival chat, and anonymized browser-to-app WebRTC voice calling.

## 2. Architecture & Key Files

- `backend/`: FastAPI (`Python 3.11+`), SQLAlchemy, and SQLite (`WAL`) composition root (`backend/main.py`, `backend/README.md`, `backend/.env.example`):
  - `backend/mobilemessage_service.py` & `backend/routes/sms.py`: Dual-active inbound SMS ingestion (`POST /webhook/inbound` for `android-sms-gateway` + `POST /webhooks/sms` for MobileMessage Australia) feeding the single `"primary"` line, with unified outbound routing (`outboundProvider="android_gateway"` default via `/api/3rdparty/v1/message`).
  - `backend/services/auth_service.py` & `backend/services/user_service.py`: Role-first RBAC middleware (`resolve_request_role` evaluated before public-route and empty-password checks), PBKDF2-HMAC-SHA256 user credentials, `authEpoch` session revocation, `redact_phone_numbers()`, and connection-pool-safe async SSE (`GET /api/user/events`).
  - `backend/services/arrival_service.py`, `backend/routes/arrival.py` & `backend/services/booking_service.py`: `Australia/Hobart` `±30m` arrival windows, deterministic 16–17 character `/a/{code}` short links, `CALENDAR_MUTATION_LOCK` self-service reschedule/cancel with exact mathematical interval subtraction, fail-closed Google Calendar sync, inbound SMS arrival tunneling, and `WEBRTC_SIGNAL_LOCK` voice call signaling.
- `frontend/`: React 18, TypeScript, Vite 5, Tailwind CSS 4, and `@assistant-ui/react`:
  - `frontend/src/App.tsx` & `frontend/src/BookingsView.tsx`: Full Admin console plus zero-403 User 3-tab shell (`Bookings | Availability | Arrivals` + `App Setup` + `Log out`) displaying only phone-scrubbed Client Name, Service, Date/Time, and `$` Price.
  - `frontend/src/ArrivalClientView.tsx`, `frontend/src/ArrivalProviderView.tsx` & `frontend/src/useArrivalVoiceCall.ts`: Customer `/arrival` portal (`sessionStorage` token persistence before `history.replaceState`, top booking summary card, live check-in unlock, inline reschedule/cancel, two-way chat, and `10s` fail-closed WebRTC voice call bar) and Provider `/arrivals` workspace.
  - `frontend/src/SettingsView.tsx`: Admin configuration for prompts, services, availability, Dual-Active SMS Transport (`outboundProvider`, Android SMS Gateway, MobileMessage), and User App / Arrival Window / WebRTC TURN settings.
- `android/`: Thin native Kotlin Android shell (`minSdk 26`, `targetSdk 34`) providing a live server WebView, origin-locked WebRTC audio bridge (`MODE_IN_COMMUNICATION`), `specialUse` SSE ForegroundService, offline SMS trigger receiver, and crash-safe 100%-volume `AlarmEngine`.
- `docs/APPLICATION_MANUAL.md` & `backend/data/assistant_app_knowledge.json`: Complete human-readable Application Manual (User, Admin/Operations, and Client surfaces + Quick Reference defaults) and the structured agent-readable knowledge & walkthrough playbook injected by role into `backend/routes/ui_agent.py`.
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

- **Dual-Active Single-Line SMS & Fail-Closed Outbound Gateway**:
  - Both `POST /webhook/inbound` (`androidGatewayEnabled`, optional `androidGatewayWebhookSecret`) and `POST /webhooks/sms` (`mobilemessageEnabled`) can remain active simultaneously, routing inbound customer messages into the single `"primary"` SMS line with `inbound_webhook_receipts` deduplication.
  - Outbound `mobilemessage_service.send_sms()` routes 100% of dispatches through `outboundProvider` (`"android_gateway"` default, or `"mobilemessage"` when switched in Settings). Unconfigured, disabled, or failed upstream dispatches fail closed (`HTTP 502` on arrival replies and offline call wake-up SMS) without creating phantom sent records.
- **User Role-Based Access Control (`admin` vs `user`)**:
  - `POST /api/settings/user-app` requires a non-empty admin `APP_PASSWORD` (`409 Conflict` otherwise).
  - `require_basic_auth` resolves the session role before public-route checks so `user` sessions receive `403 Forbidden` on all non-allowlisted endpoints (including `POST /api/calendar/bookings`, `/api/threads*`, and `/api/settings/mobilemessage`).
- **Customer `/arrival` Portal (`±30m` Window, Reschedule/Cancel, Chat & WebRTC Calling)**:
  - Opening `/a/{code}` redirects to `/arrival#invite={code}`; `ArrivalClientView.tsx` saves `arrival.inviteToken` in `sessionStorage` strictly before `window.history.replaceState(null, '', '/arrival')` so reloads never lose session state.
  - Displays Service Booked, `Australia/Hobart` Date & Time, and `$` Price at the top of the page even days before check-in opens, auto-unlocks `"I’ve arrived"` when `now >= windowOpensAt`, supports inline **Change Booking Time** (`POST /api/arrival/slots` -> `POST /api/arrival/reschedule`) and **Cancel Booking** (`POST /api/arrival/cancel`), and enables two-way SMS-mirrored chat plus anonymized WebRTC audio calling (`10s` fail-closed ICE watchdog) inside the open window.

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
# 1. Backend route parity, webhook, SMS gateway, RBAC, SSE, arrival & WebRTC suites
python -m pytest backend/test_route_parity.py backend/test_iphone_webhook.py backend/test_mobilemessage_service.py backend/test_admin_auth_shell.py backend/test_arrival_chat.py backend/test_customer_arrival.py backend/test_user_rbac_and_events.py backend/test_user_and_arrival_v2.py -q

# 2. Frontend unit tests & production TypeScript + Vite build
$env:TMP='f:\Projects\assistant-ui\.npm-tmp'
$env:TEMP='f:\Projects\assistant-ui\.npm-tmp'
$env:npm_config_cache='f:\Projects\assistant-ui\.npm-cache'
node --test f:\Projects\assistant-ui\frontend\test\user_arrival_v2.test.mjs
npm --prefix f:\Projects\assistant-ui\frontend run build
```
