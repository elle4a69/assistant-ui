# PRD — AI Agent UI-Control Plugin

## Problem
Reusable plugin letting an AI agent fully control a React + FastAPI app's UI (navigate, fill forms, click, read), visibly, after chatting with the user (e.g. client onboarding).

## User choices
Reusable plugin + minimal sample app; chat sidebar; ghost cursor + highlight + live typing; fully autonomous; OpenAI-compatible BYOK later, Emergent key (gpt-5.4) now.

## Architecture
- Frontend plugin `/app/frontend/src/agent/`: scanner.js (DOM snapshot → refs from data-testid / data-agent-ref), executor.js (navigate/click/type/select/check/scroll/wait with React-safe value setting), AgentProvider (agent loop, max 12 steps, stop, speed), GhostCursor, AgentSidebar. Elements with `data-agent-ignore` excluded.
- Backend `/api/agent/chat`: stores history in Mongo `agent_messages`, LLM returns JSON {say, actions, continue}. Uses LLM_BASE_URL/LLM_API_KEY/LLM_MODEL (OpenAI-compatible) if set, else EMERGENT_LLM_KEY.
- Sample app: Home, /onboarding (all field types), /records (search, view, delete) with `/api/clients` CRUD.

## Implemented (2026-06)
- All of the above; tested 100% backend/frontend (iteration_1).

- Iteration 2: Custom dropdowns (Radix/shadcn Select via realClick + option pick w/ Enter fallback) and date pickers (`pick_date` action: opens popover, navigates months, picks day; trigger tagged `data-agent-kind="datepicker"`). Session Replay page `/sessions` (list, step player, autoplay, "Filled so far", re-enact on screen skipping clicks, delete); backend `/api/agent/sessions`, `/timeline`, `/final`. Reset now starts a new session, keeping history. Tested (iteration_2).

- Iteration 3: Live Replies via SSE `/api/agent/chat/stream` (incremental "say" extraction). Hands-free Voice Chat: choose GPT-Live 1 (WebRTC, client delegation, `/api/voice/openai/session`) or Grok Voice (WebSocket, `operate_app` tool, `/api/voice/xai/token`); voice layer talks, UI agent acts. Keys: OPENAI_API_KEY set, XAI_API_KEY pending. Tested (iteration_3; real speech not testable headless).

- Iteration 4: Responsive plugin — mobile (<768px) shows only floating mic + gear (settings sheet); desktop panel resizable by dragging left edge (persisted, reset), gear flips panel to settings back-face (voice model, wake word, speed, width, new session). Wake word via browser SpeechRecognition (default "Hey Aether", fuzzy match) auto-starts voice with greeting. XAI_API_KEY configured; Grok token + session.update + tool call verified. Tested (iteration_4).

- Iteration 5: Auto Sleep (Never/30s/1m/2m/5m; countdown in last 10s; returns to wake-word listening) and Voice Picker (GPT-Live: marin, cedar, quartz, ripple, vesper, willow, stone, gleam, meridian, bossa, tempo, beacon, delta, cinder; Grok: eve, ara, rex, sal, leo; per-provider memory; backend validates GPT-Live voice). Tested (iteration_5).

## Backlog
- P1: LLM request timeout; prune old agent sessions
- P1: Streaming "say" text; voice input
- P2: Support custom (non-native) dropdowns like Radix Select; multi-tab sessions
