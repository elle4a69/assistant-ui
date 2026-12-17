# Assistant UI — Complete Application Manual

> **Timezone**: All schedules, booking windows, quiet hours, and Daily Tally calculations operate in **`Australia/Hobart`**.  
> **Machine-Readable Companion**: The live AI voice & walkthrough assistant reads its authoritative page index, operational rules, and step-by-step walkthrough scripts directly from [`backend/data/assistant_app_knowledge.json`](../backend/data/assistant_app_knowledge.json).

---

## Part 1: User-Facing Guide (Tori)

### 1.1 Navigation & Permanent Login
- **Desktop Menu Tabs**: `Bookings` (`/bookings`) · `Daily Tally` (`/tally`) · `Arrivals` (`/arrivals`) · `Assistant` (`/assistant`) · `Guide` (App Guide modal) · `Device Alerts` (Android native readiness screen).
- **Mobile Bottom Bar**: `Bookings` · `Tally` · `Arrivals` · `Assistant` · `Guide` · `Device Alerts` (on Android).
- **Permanent Session Reliability**:
  - Tori stays signed in via a **365-day rolling session cookie**.
  - The `Log out` button is hidden for Tori's permanent User session and `/api/auth/logout` returns `403 Forbidden` to prevent accidental sign-out.
  - **Isolated Test User Account (`frank` / `frank`, configurable via `TEST_USER_USERNAME` / `TEST_USER_PASSWORD`)**: Signs in with `role="user"` and `canLogout=true` using a separate HMAC-signed session cookie (`test_user:*`), showing the `Log out` button on desktop and mobile so operators can test the User App cleanly without polluting Tori's online count, login history, diagnostics, or live Assistant chat thread.
  - On the Android app, tapping Sign Out backgrounds the app (`moveTaskToBack(true)`) instead of clearing Tori's session.
- **Strict Privacy (Zero Phone Numbers)**: Client phone numbers are automatically redacted (`[redacted-phone]`) across every User App screen, chat message, alert, and voice response.

### 1.2 Bookings & Availability (`/bookings` & `/bookings?tab=availability`)
- **Bookings Tab**: View today's and upcoming appointments (Client Name, Service, Date/Time, Price, and live Status).
- **Availability Sub-Tab (`/bookings?tab=availability`)**: Toggle enabled working days and adjust shift open/close hours. Audio alerts automatically align to these working hours.

### 1.3 Daily Tally (`/tally`)
- Use the top `Australia/Hobart` date picker (`Previous Day` / `Today` / `Next Day`) to review completed/arrived bookings.
- **Table Columns**: `Client / Service` | `Arrived` | `Net` | `Extras` | `Gross` | `40% Net`.
- **Calculation Rules**:
  - Only bookings marked **Arrived** (requiring at least 1 client check-in message/activation; the legacy `done` status is removed) qualify for Daily Tally totals.
  - Natural service add-ons are deducted from `Gross` as `Extras` to compute `Net`, and `40% Net` is calculated from `Net`.
  - A **fixed bottom totals footer** displays arrived count, Net, Extras, Gross, and 40% Net for the selected day.

### 1.4 Arrivals (`/arrivals`)
- Displays live client check-in cards with arrival timestamps and two-way SMS-mirrored **Arrival Chat** (including customizable quick replies).
- **Overlapping Arrivals**: If a second client checks in while Tori is still in an active booking, their card shows **`Waiting (In Room Deferred)`** and the system automatically sends a polite wait SMS.
- **Anonymized Voice Calling**: Provider-initiated WebRTC calling lets Tori speak with a checked-in client directly through the browser/app without revealing phone numbers.

### 1.5 Rachel — Unified Voice & Appointment Assistant (`/assistant`)
The Assistant page is home to **Rachel** — Tori's warm, down-to-earth voice assistant and app guide — combining live voice, interactive walkthroughs, operational commands, and client Q&A in one unified workspace:
- **Docked Rachel Voice & Walkthrough Bar**:
  - **Talk to Rachel / Stop Rachel (`gpt-live-1`)**: Hands-free conversational voice with live status badge (`Listening` / `Thinking` / `Speaking`), live caption strip, and `Stop Walkthrough` button during live DOM tours.
  - **Start Full Guided Voice Tour with Rachel**: Launches Rachel's 5-stop live spoken walkthrough (`/bookings` -> `/bookings?tab=availability` -> `/tally` -> `/arrivals` -> `/assistant`) covering Bookings, Quiet Hours, Daily Tally & Arrival Validation, Notifications & Overlapping Arrivals, and Bird-in-the-Hand / Smart Ripple.
  - **Rachel Settings Popover**: Choose GPT-Live voice (`marin`, `cedar`, `quartz`, `ripple`, `vesper`, `willow`, `stone`, `gleam`, `meridian`, `bossa`, `tempo`, `beacon`, `delta`, `cinder`), toggle Wake Word & phrase (defaults to **`"Rachel"`** / **`"Hey Rachel"`** and **ON by default**, with passive auto-start safety and automatic disable where browser speech recognition is unavailable), set Auto-Sleep timeout (`Never`, `30s`, `60s`, `2m`, `5m`), and select Walkthrough Speed (`slow`, `realistic`, `fast`).
  - **Quick Action & Walkthrough Chips**: `"What's my next booking?"`, `"Today's tally"`, `"Tour my app"`, and `"Show me how to check arrivals"`.
- **3 Ways to Start Rachel's Full Guided Voice Tour**:
  1. Say **`"Hey Rachel, give me a guided tour"`** (or click **`Start Full Guided Voice Tour with Rachel`** in the docked bar on `/assistant`).
  2. Open the **`Guide`** modal from the top/bottom bar and tap **`Start Full Guided Voice Tour with Rachel`**.
  3. Admin can remotely send an invite to Tori's phone via **`Settings -> Send Rachel's Guided Voice Tour to Tori's Phone`** (`POST /api/admin/user-guided-tour/trigger`), which opens a friendly accept/decline popup on Tori's screen.
- **Per-User Long-Term Memory**: Rachel maintains private, per-user long-term memory (`rachel_memories`, strictly isolated by normalized username, phone-scrubbed for `user` accounts, and case-insensitively deduplicated). Whenever the user shares preferences, routines, or asks Rachel to remember or forget something in voice or chat, Rachel saves or forgets it server-side (`save_memory` / `forget_memory`) and injects active memories + the last 10 scoped Assistant messages into future voice and UI sessions. Tori and Admin share the live Assistant chat thread, while the isolated test user (`frank`) has both a private Assistant thread (`threadScope: "test_user:frank"`) and private Rachel memory.
- **Explicit-Service Voice Sanitizer**: In live voice mode (`source="voice"`), the server automatically scrubs configured service/add-on names and explicit adult service terms/acronyms from page state and spoken replies (preserving client first name, time, duration such as `"1-hour appointment"`, and `$price`) while leaving the persisted text chat record untouched.
- **Chat Tab**:
  - Ask Rachel live operational questions (next booking, late clients, ETAs, Today's Tally, Working Hours, Pending Questions) or issue actions (message a client, reschedule, cancel, or schedule/cancel a delayed task such as *"Cancel Davo in 25 minutes if he hasn't arrived"*).
  - Type walkthrough prompts (e.g., *"Show me..."*, *"Tour my app"*, *"Take me to..."*) to launch a live `GhostCursor` walkthrough right from the chat composer.
  - Every voice exchange and walkthrough turn from **any** page is persisted chronologically here with subtle **`Voice`** and **`Walkthrough`** badges.
- **Questions Tab**:
  - Lists pending forwarded client questions (Information Requests).
  - Type an answer and click **Save & Reply**: the system saves the answer to `learned_information.jsonl` automatically (even if the SMS conversation already moved on, recorded as `saved_only`) and replies to the client when still relevant.

### 1.6 Cross-Page Floating Rachel Voice & Walkthrough Orb
- Visible on `/bookings`, `/tally`, and `/arrivals`, and automatically hidden on `/assistant` (where Rachel's controls are docked in the top bar).
- Operates Rachel (`gpt-live-1` voice assistant, default wake word `"Rachel"` / `"Hey Rachel"`, operational tools, and `GhostCursor` walkthroughs) from any screen, logging every exchange back to `/assistant`.

### 1.7 Notifications & Quiet Hours
- **Alert Types**: New Booking chime, Client Arrival siren, 5-minute End of Booking warning, Client Messages, Assistant Alerts, and Manual Admin Siren.
- **Quiet Hours Window**: Audio alerts are active from **30 minutes prior to shift start until shift end**.
- **Active Booking Muting (`muteAudioDuringActiveBooking`)**: Mutes audio alerts while Tori is with an active client **except** the 5-minute End of Booking warning and the Manual Admin Siren.

---

## Part 2: Admin & Operations Guide

### 2.1 Admin Navigation & Header Controls
- **Desktop Menu Tabs**: `Agent Console` (`/`) · `Coding Agent` (`/agent-console`) · `Messages` (`/chat`) · `SMS Sim` (`/sim`) · `Boot Camp` (`/bootcamp`) · `Arrivals` (`/arrivals`) · `Assistant` (`/assistant`) · `Bookings` (`/bookings`) · `Daily Tally` (`/tally`) · `Booking Form` (`/booking`) · `Settings` (`/settings`).
- **Mobile Bottom Bar**: `Console` · `Agent` · `Messages` · `SMS Sim` · `Camp` · `Bookings` · `Tally` · `Arrivals` · `Assistant` · `Form` · `Settings` · `Log out`.
- **Header Controls**:
  - **User Online/Offline Status Light (Green/Red)**: Click to open the **250-entry Diagnostics Log** showing User logins, logouts, online/offline transitions, Android crashes, exit reasons, and WebView JS errors.
  - **Manual Admin Siren (`User Alarm On`)**: Enter a custom message (up to **240 characters**) to trigger an immediate air-raid/squeal siren on Tori's device, bypassing active-booking muting.
  - **Log out**: Ends the Admin session immediately.

### 2.2 Operational Consoles
- **Agent Console (`/`)**: Real-time AI triage status, pending human-review items, and takeover controls.
- **Messages Inbox (`/chat`)**: Full SMS conversation history with client phone numbers, manual reply composer (automatically triggers the **30-minute Admin manual takeover pause** so automated workflows do not talk over Admin), and Bulk SMS campaign/DNC management.
- **SMS Sim (`/sim`)**: Interactive synthetic SMS testing without sending real texts.
- **Boot Camp (`/bootcamp`)**: Prompt tuning, training workflows, and `learned_information.jsonl` management.
- **Coding Agent (`/agent-console`)**: Operations coding task queue, review proposals, and deployment status.
- **Bookings (`/bookings`)**: Includes full phone visibility, manual booking creation, and **Admin manual booking status override**.
- **Assistant (`/assistant`)**: Includes all User Assistant capabilities plus:
  - **`Run Simulation`** quick chip.
  - **`Delete`** button on pending Questions in the Questions tab.
  - **Admin-only Bulk SMS DNC action (`add_to_bulk_sms_dnc`)**: Say or type *"Add [client/number] to bulk SMS DNC"* — adds the contact to `BulkSmsOptOut` and skips pending campaign recipients while never persisting raw phone numbers into Assistant chat history.

### 2.3 Portal Settings (`/settings`)
- **User App & Assistant Controls**:
  - `userEnabled` (enable/disable Tori's login) and credential management.
  - **`userAssistantAiEnabled` Kill Switch**: Turning this off immediately blocks Tori's Assistant chat, `/api/ui-agent/voice/providers` (`{"openai": false}`), `/api/ui-agent/voice/openai/session` (`403`), and `/api/ui-agent/chat/stream` (`403`) while Admin retains full access.
  - `muteAudioDuringActiveBooking`, Quiet Hours, and Arrival Window configuration.
- **1-Click Guided Phone Notification Test & Remote Rachel Guided Voice Tour**: Send a live test alert to Tori's Android device in either **`Pop-up Only`** or **`Pop-up & Audio Alarm`** mode, or click **`Send Rachel's Guided Voice Tour to Tori's Phone`** (`POST /api/admin/user-guided-tour/trigger`, failing closed with `409` if `userAssistantAiEnabled` is off) to pop up a friendly voice-tour invite on Tori's phone with live delivery/accepted/declined status tracking.
- **Full 6-Scenario Assistant Simulation**: Runs all 6 autonomous appointment workflow scenarios against an isolated in-memory SQLite database with zero real SMS dispatches, zero Google Calendar mutations, and zero phone alerts.
- **SMS Transport & WebRTC**: Dual-active inbound webhooks (`android-sms-gateway` + `MobileMessage`), outbound provider switch, service/add-on catalogue, and WebRTC TURN / `webrtcForceRelay` privacy settings.

---

## Part 3: Client-Facing Experience & Automation Rules

### 3.1 Online Booking (`/booking`)
- Clients select services/add-ons and available time slots filtered by working hours, existing bookings, and minimum advance notice (**default: `30 min`**).

### 3.2 Self-Service Arrival Portal (`/a/{code}` -> `/arrival#invite={code}`)
- **Top Booking Summary Card**: Displays Service Booked, `Australia/Hobart` Date & Time, and Price even days before the appointment.
- **Check-In Window**: Opens **30 minutes prior** to start and closes **30 minutes after** start (configurable in Settings). Outside the window, clients see a clear **`Too Early`** or **`Window Closed`** modal.
- **Self-Service Reschedule & Cancel**: Located directly under Check-In with confirmation modals; client-initiated reschedules and cancellations send **immediate SMS confirmations** (for client-initiated changes only).
- **Arrival Chat & Voice Call (`/call#invite={token}`)**: Two-way SMS-mirrored chat and anonymized WebRTC voice calling inside the active check-in window.

### 3.3 Autonomous SMS & Appointment Workflow Rules
- **Natural First-Person Tori Voice**: All client-facing SMS messages are written naturally in Tori's first-person voice (never robotic templates or third-person receptionist phrasing).
- **Bird-in-the-Hand Autonomous Rescheduling**: When a late client provides an ETA, the assistant reschedules cleanly while ignoring buffer-only touches.
- **Smart Ripple Protocol**: If moving a late client creates **`>= 15 minutes`** of physical overlap with the next booking, the assistant asks the next client *"What's your ETA?"* first before proposing a minimal pushback.
- **1-Hour Reminder ETA Awareness & Cooldown**: Tracks 1-hour booking reminders and workflow follow-ups with a strict **`30-minute` ETA follow-up cooldown**.
- **Silent No-Show Auto-Cancel**: Automatically cancels an unarrived, silent booking after **`25 minutes`** (default no-show threshold).
- **Admin Takeover Pause**: Any manual Admin reply on a thread pauses automated workflow SMS on that thread for **`30 minutes`**.
- **Scheduled Delayed Tasks**: Supports deferred `cancel_booking`, `send_message`, and `reschedule_booking` tasks (with optional `onlyIfNotArrived` and `notifyClient`), processed every 15 seconds.
- **SMS AI 5-Turn Anti-Banter Guardrail**: Conversational SMS AI winds up non-booking banter after 5 turns to keep messaging focused.
- **Bulk SMS Opt-Out & DNC Detection**: Inbound `STOP` replies and AI-detected opt-out requests automatically record `BulkSmsOptOut` entries and skip pending Bulk SMS campaign recipients.

---

## Quick Reference Table: Pages, Routes, & Defaults

| Surface | Page / Feature | Route | Role Access | Key Default / Rule |
|---|---|---|---|---|
| User & Admin | Bookings & Availability | `/bookings` (`?tab=availability`) | User, Admin | Phone-scrubbed for User; Admin has status override |
| User & Admin | Daily Tally | `/tally` | User, Admin | Arrived bookings only; `Net`, `Extras`, `Gross`, `40% Net` |
| User & Admin | Arrivals | `/arrivals` | User, Admin | `Arrived` requires `>= 1` client msg; overlap -> `Waiting (In Room Deferred)` |
| User & Admin | Appointment Assistant | `/assistant` | User, Admin | Docked `gpt-live-1` Voice + Walkthrough Bar, Chat & Questions tabs |
| Admin | Agent Console | `/` | Admin | Live AI triage & human review queue |
| Admin | Coding Agent | `/agent-console` | Admin | Operations coding tasks & deployments |
| Admin | Messages Inbox | `/chat` | Admin | Manual reply triggers `30 min` takeover pause; Bulk SMS & DNC |
| Admin | SMS Simulator | `/sim` | Admin | Synthetic SMS testing (no live SMS) |
| Admin | AI Boot Camp | `/bootcamp` | Admin | Prompt & `learned_information.jsonl` curation |
| Admin | Portal Settings | `/settings` | Admin | `userAssistantAiEnabled`, Guided Notification Test, 6-Scenario Simulation |
| Client | Online Booking Form | `/booking` | Public / Admin | Minimum booking advance notice default: `30 min` |
| Client | Arrival Check-In Portal | `/a/{code}` -> `/arrival` | Invite Token | Check-in window default: `30 min` prior to `30 min` after start |
| Client | Anonymized Voice Call | `/call#invite={token}` | Invite Token | One-way provider-initiated WebRTC audio |
| Workflow | Quiet Hours | — | System | Audio ON `30 min` prior to shift start until shift end |
| Workflow | Smart Ripple Overlap | — | System | Triggered at `>= 15 min` physical overlap (asks next client ETA first) |
| Workflow | ETA Cooldown / No-Show | — | System | `30 min` ETA cooldown; `25 min` silent no-show auto-cancel |
| Workflow | User Session Cookie | — | User | `365-day` rolling cookie; `/api/auth/logout` returns `403` for User |
| Workflow | Diagnostics Log | Admin Header | Admin | `250` entries (login, logout, online/offline, crashes, exits, JS errors) |
