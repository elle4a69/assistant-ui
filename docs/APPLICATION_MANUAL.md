# Assistant UI — Complete Application Manual

> **Timezone**: All schedules, booking windows, quiet hours, and Daily Tally calculations operate in **`Australia/Hobart`**.  
> **Machine-Readable Companion**: Rachel (`gpt-6-luna`) reads her authoritative page index, exact operational rules, and freeform demo guidance directly from [`backend/data/assistant_app_knowledge.json`](../backend/data/assistant_app_knowledge.json).

---

## Part 1: User-Facing Guide (Tori)

### 1.1 Navigation & Permanent Login
- **Desktop Menu Tabs**: `Bookings` (`/bookings`) · `Availability` (`/availability`) · `Daily Tally` (`/tally`) · `Arrivals` (`/arrivals`) · `Assistant` (`/assistant`) · `Guide` (App Guide modal) · `Device Alerts` (Android native readiness screen).
- **Mobile Bottom Bar**: `Bookings` · `Availability` · `Tally` · `Arrivals` · `Assistant` · `Guide` · `Device Alerts` (on Android).
- **Permanent Session Reliability**:
  - Tori stays signed in via a **365-day rolling session cookie**.
  - The `Log out` button is hidden for Tori's permanent User session and `/api/auth/logout` returns `403 Forbidden` to prevent accidental sign-out.
  - **Isolated Test User Account (`frank` / `frank`, configurable via `TEST_USER_USERNAME` / `TEST_USER_PASSWORD`)**: Signs in with `role="user"` and `canLogout=true` using a separate HMAC-signed session cookie (`test_user:*`), showing the `Log out` button on desktop and mobile so operators can test the User App cleanly without polluting Tori's online count, login history, diagnostics, or live Assistant chat thread.
  - On the Android app, tapping Sign Out backgrounds the app (`moveTaskToBack(true)`) instead of clearing Tori's session.
- **Strict Privacy (Zero Phone Numbers)**: Client phone numbers are automatically redacted (`[redacted-phone]`) across every User App screen, chat message, alert, and voice response.

### 1.2 Bookings Hub & Availability (`/bookings` & `/availability`)
- **Bookings Hub (`/bookings`)**: Top hub tabs (`Bookings | Arrivals | Tally`) plus the `Australia/Hobart` date picker (`Previous Day` / `Today` / `Next Day`) showing today's and upcoming appointments (Client Name, Service, Date/Time, `$` Price, and live Status).
- **Availability (`/availability`)**: Dedicated top-level tab to toggle enabled working days, shift open/close hours, breaks, and days off. Audio alerts automatically align to these working hours when Quiet Hours (`notifyOnlyDuringScheduledHours`) is enabled.

### 1.3 Daily Tally (`/tally`)
- Use the top `Australia/Hobart` date picker (`Previous Day` / `Today` / `Next Day`) to review arrived bookings.
- **Table Columns**: `Client / Service` | `Arrived` | `Net` | `Extras` | `Gross` | `40% Net`.
- **Exact Calculation Rules**:
  - Only bookings with `confirmedArrived` (requiring both check-in activation and at least 1 client message; the legacy `done` status is removed) qualify for Daily Tally totals.
  - Configured `natural` add-ons are automatically deducted from `Gross` into `Extras`.
  - `Net = max(0, Gross - Extras)` and `40% Net = round(Net * 0.4, 2)`.
  - A **fixed bottom totals footer** displays arrived count, Net, Extras, Gross, and 40% Net for the selected day.

### 1.4 Arrivals, Overlaps, Deferred Waiting & Follow-Up Alarms (`/arrivals`)
- Displays live client check-in cards with arrival timestamps, two-way SMS-mirrored **Arrival Chat** (including customizable quick replies), and provider-initiated anonymized WebRTC **Voice Calling**.
- **Arrival Validation & Mandatory Follow-Up Alarms**:
  - `confirmedArrived` requires check-in activation + at least 1 client message.
  - Acknowledging an arrival alert without messaging the client arms a mandatory **2-minute** `"You must message the client"` follow-up alarm.
  - Sending Quick Reply Slot 0 (`"5min"`) arms a mandatory **6-minute** follow-up alarm; sending any other reply clears pending follow-up alarms.
- **In-Room Overlap & Deferred Waiting (`Waiting — In Room Deferred`)**:
  - While Tori is in the room with an active client, the active finish time is `room_end = room_details_sent_at + booking_duration`.
  - If the next client checks in early while Tori is still in the room, their card is marked **`Waiting — In Room Deferred`**, sets `deferred_loud_alert_at = room_end`, and plays a gentle 1-burst `"Next Client Arrived (Waiting)"` notification instead of a full loud alarm.
  - **Automatic Wait SMS (60–90s later)**: Dispatches automatically with a natural **5-minute rounded wait estimate** (`<= 5m` -> `"a few minutes"`, `6..7m` -> `"about 5 minutes"`, `8..12m` -> `"about 10 minutes"`, `13..17m` -> `"about 15 minutes"`, `18..22m` -> `"about 20 minutes"`, etc. — never odd exact numbers like `11` or `14`), a casual excuse (**never** mentioning another client), and asking them to hang tight **in their car** (in the car park or out on the street — never "outside the door"):
    - Short wait (`<= 12m`): *"Thanks for letting me know you're here! I'm just hopping out of the shower and will be ready in {wait_phrase}. Hang tight in your car and I'll message you as soon as I'm ready for you."*
    - Longer wait (`> 12m`): *"Thanks for letting me know you're here! I'm running a little behind — just ducked out to grab a bottle of wine and will be back in {wait_phrase}. Hang tight in your car and I'll message you as soon as I'm ready for you."*
  - **Follow-Up Contextual AI Replies (30–45s debounce)**: If the waiting client sends another message later (e.g., 10 minutes later while Tori is still in the room), the system sends a debounced 30–45 second contextual AI reply in Tori's first-person voice using the **updated 5-minute rounded wait estimate** (`<= 220` chars), **sticking to the exact casual excuse already used in the chat** so Tori can see and reinforce it when they walk in, referring to them as waiting **in their car** (never "outside the door"), and never revealing room details or mentioning another client. Any manual reply from Tori immediately cancels automatic wait/AI replies.
  - **Automatic Promotion**: As soon as `now >= room_end`, the waiting arrival promotes automatically to the full loud `customer_arrival` alarm.
- **5-Minute End of Booking Warning**:
  - Sending Quick Reply Slot 3 (`"I'm ready"` / room details) arms the 5-minute warning at `room_details_sent_at + booking_duration - 5 min`.
  - Rings for up to **30 seconds** per burst and re-fires every **90 seconds** (max **10 times** / **15 minutes** past end) until acknowledged.

### 1.5 Rachel — Unified Voice, Demo Sandbox & Appointment Assistant (`/assistant`)
The Assistant page is home to **Rachel** — Tori's warm, down-to-earth voice assistant and app guide — combining live voice (`gpt-live-1.1` relay -> `gpt-6-luna` reasoning brain), freeform live UI demonstrations, operational commands, and client Q&A in one unified workspace:
- **Role Split**: The Tori SMS agents text clients directly and take bookings, while Rachel sits in the middle overseeing everything from any screen (checking schedule, moving bookings, answering questions, sending messages, or demonstrating how any feature works).
- **Docked Rachel Voice & Demo Bar**:
  - **Talk to Rachel / Stop Rachel (`gpt-live-1.1`)**: Hands-free conversational voice at a calm, relaxed, unhurried pace with live status badge (`Listening` / `Thinking` / `Speaking`) and live caption strip.
  - **Demo Controls (Programmable Demo Sandbox)**: Lets Tori or Rachel trigger 6 deterministic, 100% local zero-SMS simulations (`simulate_booking`, `simulate_arrival`, `simulate_overlap_arrival`, `simulate_question`, `simulate_end_of_booking`, `reset_demo`) with a `1.8s` demo siren cap. Stopping voice automatically runs `reset_demo` if any demo items were spawned.
  - **Rachel Settings Popover**: Choose GPT-Live voice (`marin`, `cedar`, `quartz`, `ripple`, `vesper`, `willow`, `stone`, `gleam`, `meridian`, `bossa`, `tempo`, `beacon`, `delta`, `cinder`), toggle Wake Word & phrase (defaults to **`"Rachel"`** / **`"Hey Rachel"`** and **ON by default**), set Auto-Sleep timeout (`Never`, `30s`, `60s`, `2m`, `5m`), and select Walkthrough Speed (`slow`, `realistic`, `fast`).
- **Freeform Explanations & Live Demos**: Ask Rachel in plain English to explain any feature or walk through the app — she navigates freely (including directly to `/assistant?tab=questions`) and triggers local sandbox demos whenever seeing it live helps, always cleaning up with `reset_demo` when done.
- **Per-User Long-Term Memory & 8-Step Diagnostics**: Rachel maintains private, per-user long-term memory (`rachel_memories`, strictly isolated by normalized username, phone-scrubbed for `user` accounts, and case-insensitively deduplicated) and supports an 8-step live Diagnostics runbook (`POST /api/ui-agent/diagnostics/run`). Tori and Admin share the live Assistant chat thread, while the isolated test user (`frank`) has both a private Assistant thread (`threadScope: "test_user:frank"`) and private Rachel memory.
- **Explicit-Service Voice Sanitizer**: In live voice mode (`source="voice"`), the server automatically scrubs configured service/add-on names and explicit adult service terms/acronyms from page state and spoken replies (preserving client first name, time, duration such as `"1-hour appointment"`, and `$price`) while leaving the persisted text chat record untouched.
- **Chat Tab (`/assistant`)**:
  - Ask Rachel live operational questions (next booking, late clients, ETAs, Today's Tally, Working Hours, Pending Questions) or issue actions (message a client, reschedule, cancel, or schedule/cancel a delayed task such as *"Cancel Davo in 25 minutes if he hasn't arrived"*).
  - Every voice exchange and demo turn from **any** page is persisted chronologically here with subtle **`Voice`** and **`Walkthrough`** badges.
- **Reporting Bugs & Glitches**: Tell Rachel when something looks broken or you want a feature. She files a support ticket for you with phone numbers scrubbed out, and it goes to Admin for approval. Nothing is ever deployed automatically. Rachel reads back the real result (ticket reference or why it was rejected).
- **Admin: Business Assistant through Rachel**: Admin can ask Rachel to inspect system status and failures, review conversations, search messages, manage business rules and curator questions, and file tickets. Sending an SMS, confirming a rule, or resolving a curator question only happens after you explicitly confirm. Rachel never reads raw phone numbers aloud.
- **Navigate, Check, Then Explain**: When Rachel opens a new screen or runs a demo action she first waits for the screen to load, then describes only what is actually visible.
- **Questions Tab (`/assistant?tab=questions`)**:
  - Escalated unknown client questions fire a gentle 2-beep normal-volume alert.
  - Type an answer and click **Save & Reply**: the system saves durable knowledge to `learned_information.jsonl` first (even if the SMS conversation already moved on, recorded as `saved_only`) and replies to the client in Tori's voice when still relevant.
  - `demo:*` questions resolve 100% locally with zero SMS and zero writes to `learned_information.jsonl`.

### 1.6 Cross-Page Floating Rachel Voice Orb
- Visible on `/bookings`, `/availability`, `/tally`, and `/arrivals`, and automatically hidden on `/assistant` (where Rachel's controls are docked in the top bar).
- Operates Rachel (`gpt-live-1.1` voice assistant, default wake word `"Rachel"` / `"Hey Rachel"`, operational tools, and live DOM demos) from any screen, logging every exchange back to `/assistant`.

### 1.7 Notifications, Quiet Hours & Exempt Alerts
- **Alert Types**: New Booking chime, Client Arrival siren, 2-minute / 6-minute follow-up alarms, 5-minute End of Booking warning, Client Messages, gentle 2-beep Pending Question / Assistant alerts, and Manual Admin Siren.
- **Quiet Hours (`notifyOnlyDuringScheduledHours`)**: Audio alerts are active strictly from **`shift_start - 30 min` until `shift_end`** in `Australia/Hobart`.
- **Active Booking Muting (`muteAudioDuringActiveBooking`)**: Mutes normal audio alerts while Tori is in an active booking **except** `booking_end_warning` (5-minute End of Booking warning) and `admin_manual_alarm` (Manual Admin Siren), which are always exempt.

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
- **Messages Inbox (`/chat`)**: Full SMS conversation history with client phone numbers, manual reply composer (automatically triggers the **30-minute Admin manual takeover pause** so background automated workflows do not talk over Admin), and Bulk SMS campaign/DNC management.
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
  - `muteAudioDuringActiveBooking`, Quiet Hours (`notifyOnlyDuringScheduledHours`), and Arrival Window configuration.
- **1-Click Guided Phone Notification Test**: Send a live test alert to Tori's Android device in either **`Pop-up Only`** or **`Pop-up & Audio Alarm`** mode.
- **Full 6-Scenario Assistant Simulation**: Runs all 6 autonomous appointment workflow scenarios against an isolated in-memory SQLite database with zero real SMS dispatches, zero Google Calendar mutations, and zero phone alerts.
- **SMS Transport & WebRTC**: Dual-active inbound webhooks (`android-sms-gateway` + `MobileMessage`), outbound provider switch, service/add-on catalogue, and WebRTC TURN / `webrtcForceRelay` privacy settings.

---

## Part 3: Client-Facing Experience & Automation Rules

### 3.1 Online Booking (`/booking`)
- Clients select services/add-ons and available time slots filtered by working hours, existing bookings, and minimum advance notice (**default: `30 min`**).

### 3.2 Self-Service Arrival Portal (`/a/{code}` -> `/arrival#invite={code}`)
- **Top Booking Summary Card**: Displays Service Booked, `Australia/Hobart` Date & Time, and Price even days before the appointment.
- **Check-In Window**: Opens **30 minutes prior** to start and closes **30 minutes after** start (configurable in Settings). Before the window opens, clients see a **`Check-In Not Open Yet`** modal and `"I’ve arrived"` auto-unlocks on the second `now >= windowOpensAt`; after the window closes, clients see **`Window Closed`**.
- **Self-Service Reschedule & Cancel**: Located directly under Check-In with confirmation modals; client-initiated reschedules and cancellations send **immediate SMS confirmations** (for client-initiated changes only).
- **Arrival Chat & Voice Call (`/call#invite={token}`)**: Two-way SMS-mirrored chat and anonymized WebRTC voice calling inside the active check-in window.

### 3.3 Autonomous SMS & Appointment Workflow Rules
- **Natural First-Person Tori Voice**: All client-facing SMS messages are written naturally in Tori's first-person voice (never robotic templates or third-person receptionist phrasing).
- **Bird-in-the-Hand Autonomous Rescheduling**: When a late Client A provides an ETA, the assistant locks in the client on the way (`allow_overlap=True`). Overlaps `< 15 min` are absorbed by buffers.
- **Smart Ripple Protocol (`>= 15 min` Overlap)**: If moving Client A creates a single **`>= 15 minutes`** physical overlap with Client B, the assistant sends a casual first-person ETA check to Client B without mentioning Client A. If Client B is already late enough, Client B is moved automatically; otherwise it requests **`max(10, overlap - 15)` minutes** of pushback and escalates if Client B declines or if `> 1` booking / ripple depth `>= 1` would be affected.
- **1-Hour Booking Reminder & 30-Minute ETA Cooldown**: 1-hour reminders enforce `MIN_BOOKING_REMINDER_LEAD_TIME = 2h`. A strict **`30-minute` ETA cooldown** suppresses duplicate automated overdue check-ins after a 1-hour reminder or workflow follow-up.
- **25-Minute Silent No-Show Auto-Cancel**: At **25 minutes overdue** with zero client reply, the system silently auto-cancels the calendar event, booking, and arrival session. If the client has replied, it flags **`Cancel Booking` / `Dismiss`** action buttons instead.
- **30-Minute Admin Takeover Pause**: Any manual Admin reply on a thread suspends background automated workflow SMS on that thread for **`30 minutes`** (explicit staff/Tori assistant commands are never blocked).
- **Delayed / Scheduled Assistant Tasks**: Supports deferred `cancel_booking`, `send_message`, and `reschedule_booking` tasks scheduled **30 seconds to 7 days** ahead (with optional `only_if_not_arrived` and `notifyClient` guards), processed every 15 seconds even when autonomous workflow is disabled.
- **Bulk SMS Opt-Out & DNC Detection**: Inbound `STOP` replies and AI-detected opt-out requests automatically record `BulkSmsOptOut` entries and skip pending Bulk SMS campaign recipients.

---

## Quick Reference Table: Pages, Routes, & Defaults

| Surface | Page / Feature | Route | Role Access | Key Default / Rule |
|---|---|---|---|---|
| User & Admin | Bookings Hub | `/bookings` | User, Admin | `Bookings \| Arrivals \| Tally` + Hobart date picker; phone-scrubbed for User |
| User & Admin | Availability | `/availability` | User, Admin | Working days/hours; drives Quiet Hours `[shift_start - 30m, shift_end]` |
| User & Admin | Daily Tally | `/tally` | User, Admin | `confirmedArrived` only; `Net = max(0, Gross - Extras)`, `40% Net = round(Net * 0.4, 2)` |
| User & Admin | Arrivals | `/arrivals` | User, Admin | `Waiting — In Room Deferred` (`room_end = room_details_sent_at + duration`), 2m/6m/5m-end alarms |
| User & Admin | Appointment Assistant | `/assistant` (`?tab=questions`) | User, Admin | Docked Rachel `gpt-live-1.1` Voice Bar, 6-action Demo Sandbox, Chat & Questions tabs |
| Admin | Agent Console | `/` | Admin | Live AI triage & human review queue |
| Admin | Coding Agent | `/agent-console` | Admin | Operations coding tasks & deployments |
| Admin | Messages Inbox | `/chat` | Admin | Manual reply triggers `30 min` background pause; Bulk SMS & DNC |
| Admin | SMS Simulator | `/sim` | Admin | Synthetic SMS testing (no live SMS) |
| Admin | AI Boot Camp | `/bootcamp` | Admin | Prompt & `learned_information.jsonl` curation |
| Admin | Portal Settings | `/settings` | Admin | `userAssistantAiEnabled`, Guided Notification Test, 6-Scenario Simulation |
| Client | Online Booking Form | `/booking` | Public / Admin | Minimum booking advance notice default: `30 min` |
| Client | Arrival Check-In Portal | `/a/{code}` -> `/arrival` | Invite Token | Default `30 min` prior to `30 min` after start; `"Check-In Not Open Yet"` auto-unlocks on the second |
| Client | Anonymized Voice Call | `/call#invite={token}` | Invite Token | One-way provider-initiated WebRTC audio |
| Workflow | Quiet Hours & Mute | — | System | `[shift_start - 30m, shift_end]`; `booking_end_warning` & `admin_manual_alarm` exempt from mute |
| Workflow | Smart Ripple Overlap | — | System | `>= 15 min` single overlap asks Client B ETA first; `max(10, overlap - 15)` min pushback |
| Workflow | Reminders / Cooldown / No-Show | — | System | 1-hr reminder (`2h` lead guard); `30m` ETA cooldown; `25m` silent no-show auto-cancel |
| Workflow | Delayed Tasks | — | System | `30s` to `7d` ahead (`only_if_not_arrived` guard); runs even if autonomous workflow is off |
| Workflow | User Session Cookie | — | User | `365-day` rolling cookie; `/api/auth/logout` returns `403` for User |
| Workflow | Diagnostics Log | Admin Header | Admin | `250` entries (login, logout, online/offline, crashes, exits, JS errors) |
