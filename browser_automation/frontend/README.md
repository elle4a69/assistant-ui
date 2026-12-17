# Aether Browser Automation Frontend

## 1. Purpose & Scope
React 19 + CRACO web console for the Aether Browser Automation subsystem inside `browser_automation/`. It provides the operator UI for managing browser automations, extraction/search templates, replay runs, QA Sentinel checks, recorded sessions, IDE/agent documentation, and live two-way agent chat against the FastAPI backend (`http://localhost:8350`).

## 2. Architecture & Key Files
- `src/App.js` / `src/index.js`: Root router and React application mount.
- `src/pages/`: Primary operator views — `Home.jsx`, `Automations.jsx`, `Templates.jsx`, `Records.jsx`, `Replay.jsx`, `QASentinel.jsx`, `CaseSearch.jsx`, `Guide.jsx`, `Onboarding.jsx`, `IdeAgentDocs.jsx`, and shared shell `Layout.jsx`.
- `src/agent/`: Embedded agent UI and runtime helpers — `AgentProvider.jsx`, `AgentSidebar.jsx`, `AgentOrb.jsx`, `ActivityWindow.jsx`, `ChatCard.jsx`, `VoiceProvider.jsx`, `VoiceBar.jsx`, `executor.js`, `scanner.js`, and `stream.js`.
- `craco.config.js` & `plugins/health-check/`: CRACO webpack configuration and dev-server health endpoint plugin.
- `package.json` / `yarn.lock`: Dependency manifest (React 19, CRACO 7.1, Tailwind CSS 3.4, Radix UI, React Router 7, Axios).

## 3. Setup, Configuration & Dependencies
- **Package manager**: Yarn 1.22 (`yarn install` inside `browser_automation/frontend/`).
- **Environment variables** (see `.env.example`; populate locally in `.env`, which is gitignored):
  - `PORT=3350` — Local dev server port (avoids collision with `assistant-ui` ports).
  - `REACT_APP_BACKEND_URL=http://localhost:8350` — Target Aether FastAPI backend base URL.
  - `ENABLE_HEALTH_CHECK` / `DISABLE_EMERGENT_OVERLAY` — Optional dev-server plugin toggles.
- **Start locally**:
  - From `browser_automation/frontend/`: `yarn start` (reads `PORT=3350` from `.env`) and open `http://localhost:3350`.
  - Or launch both backend (`:8350`) and frontend (`:3350`) together via `browser_automation/start_app.bat`.

## 4. Core Workflows & Contracts
- **REST API Integration**: All frontend pages and agent components communicate with the FastAPI backend at `${REACT_APP_BACKEND_URL}/api/*` (default `http://localhost:8350/api/*`), covering automations, templates, records, replay, QA Sentinel, and browser tools.
- **Live Agent Chat & Streaming**: `src/agent/AgentProvider.jsx` and `src/agent/stream.js` synchronize live agent turns and tool execution status with the backend WebSocket/HTTP endpoints.
- **CORS Contract**: Backend `CORS_ORIGINS_LIST` explicitly allows `http://localhost:3350` and `http://127.0.0.1:3350`.

## 5. Data Safety & Isolation
- Secrets and API keys live exclusively on the backend (`browser_automation/backend/.env`); the frontend only receives public runtime configuration via `REACT_APP_*` variables.
- Local `.env` files and `build/` output are excluded from Git via root `.gitignore`, and the entire `browser_automation/` subtree is excluded from `assistant-ui` Fly.io Docker builds via `.dockerignore`.

## 6. Known Issues, Edge Cases & Outstanding Work
- Dependencies (`node_modules/`) are excluded during workspace copy and must be installed locally with `yarn install` before running `yarn start` or `yarn build`.
- External service dependencies used by the backend (MongoDB on `27017`, optional Memory Service on `7777`) must be reachable for full end-to-end persistence in the UI.

## 7. Verification & Testing Commands
- **Install dependencies**: `cd browser_automation/frontend && yarn install`
- **Development server**: `cd browser_automation/frontend && yarn start` (verify `http://localhost:3350` loads with zero console errors against `http://localhost:8350`)
- **Production build**: `cd browser_automation/frontend && yarn build`
- **Unit tests**: `cd browser_automation/frontend && yarn test --watchAll=false`
