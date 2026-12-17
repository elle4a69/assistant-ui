import { createContext, useCallback, useContext, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import axios from "axios";
import { scanPage } from "./scanner";
import { createExecutor } from "./executor";
import { GhostCursor } from "./GhostCursor";
import { streamChat } from "./stream";
import { VoiceProvider } from "./VoiceProvider";

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const AgentCtx = createContext(null);
export const useAgent = () => useContext(AgentCtx);
export const SPEEDS = { slow: 1.8, realistic: 1, fast: 0.4 };
const MAX_STEPS = 12;

const newSession = () => {
  const id = `s-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
  localStorage.setItem("agent_session", id);
  return id;
};

export const AgentProvider = ({ children, routes = [], contentSelector = "main" }) => {
  const navigate = useNavigate();
  const [cursor, setCursor] = useState({ x: window.innerWidth / 2, y: 120, visible: false, pulse: false });
  const [highlight, setHighlight] = useState(null);
  const [status, setStatus] = useState("IDLE");
  const [messages, setMessages] = useState([]);
  const [logs, setLogs] = useState([]);
  const [busy, setBusy] = useState(false);
  const [speed, setSpeed] = useState("realistic");
  const sessionRef = useRef(localStorage.getItem("agent_session") || newSession());
  const abortRef = useRef(false);
  const busyRef = useRef(false);
  const speedRef = useRef(1);
  speedRef.current = SPEEDS[speed];
  const t0 = useRef(Date.now());

  const log = (text, ok = true) =>
    setLogs((l) => [...l.slice(-80), { t: ((Date.now() - t0.current) / 1000).toFixed(1), text, ok }]);

  const ui = useMemo(() => ({
    point: (el, label) => {
      const r = el.getBoundingClientRect();
      setCursor((c) => ({ ...c, visible: true, x: r.left + Math.min(r.width / 2, 60), y: r.top + r.height / 2 }));
      setHighlight({ x: r.left, y: r.top, w: r.width, h: r.height, label });
    },
    clickPulse: () => {
      setCursor((c) => ({ ...c, pulse: true }));
      setTimeout(() => setCursor((c) => ({ ...c, pulse: false })), 450);
    },
    hide: () => setHighlight(null),
    status: setStatus,
    speed: () => speedRef.current,
    aborted: () => abortRef.current,
  }), []);

  const execute = useMemo(() => createExecutor({ ui, navigate }), [ui, navigate]);
  const snapshot = useCallback(() => scanPage({ routes, contentSelector }), [routes, contentSelector]);

  const send = useCallback(async (text, { source = "text" } = {}) => {
    if (busyRef.current || !text.trim()) return null;
    busyRef.current = true;
    abortRef.current = false;
    t0.current = Date.now();
    setBusy(true);
    setMessages((m) => [...m, { role: "user", text, source }]);
    let body = { session_id: sessionRef.current, message: text, page_state: snapshot() };
    const said = [];
    try {
      for (let step = 0; step < MAX_STEPS && !abortRef.current; step++) {
        setStatus("THINKING");
        const id = `${Date.now()}-${step}`;
        const upsert = (fn) => setMessages((m) =>
          m.some((x) => x.id === id) ? m.map((x) => (x.id === id ? { ...x, text: fn(x.text) } : x)) : [...m, { id, role: "agent", text: fn("") }]);
        const data = await streamChat(`${API}/agent/chat/stream`, body, (t) => upsert((cur) => cur + t));
        if (data.say) { upsert(() => data.say); said.push(data.say); }
        const results = [];
        for (const a of data.actions) {
          if (abortRef.current) break;
          const r = await execute(a);
          log(r.ok ? r.result : `${a.type} failed: ${r.error}`, r.ok);
          results.push(r);
        }
        if (!data.continue && results.every((r) => r.ok)) {
          if (results.length) axios.post(`${API}/agent/sessions/${sessionRef.current}/final`, { results, path: window.location.pathname });
          break;
        }
        await new Promise((r) => setTimeout(r, 300));
        body = { session_id: sessionRef.current, observation: results, page_state: snapshot() };
      }
    } catch (e) {
      const msg = e.response?.data?.detail || e.message;
      setMessages((m) => [...m, { role: "error", text: msg }]);
      said.push(`Sorry, something went wrong: ${msg}`);
    } finally {
      busyRef.current = false;
      setBusy(false);
      setStatus(abortRef.current ? "STOPPED" : "IDLE");
      setHighlight(null);
      setCursor((c) => ({ ...c, visible: false }));
    }
    return said.slice(-2).join(" ");
  }, [execute, snapshot]);

  const stop = () => { abortRef.current = true; log("Execution stopped by user", false); };

  const replay = useCallback(async (actions) => {
    if (busy) return;
    abortRef.current = false;
    t0.current = Date.now();
    setBusy(true);
    log(`Replaying ${actions.length} actions`);
    try {
      for (const a of actions) {
        if (abortRef.current) break;
        const r = await execute(a);
        log(r.ok ? `[replay] ${r.result}` : `[replay] ${a.type} failed: ${r.error}`, r.ok);
      }
    } finally {
      setBusy(false);
      setStatus(abortRef.current ? "STOPPED" : "IDLE");
      setHighlight(null);
      setCursor((c) => ({ ...c, visible: false }));
    }
  }, [busy, execute]);

  const reset = () => {
    sessionRef.current = newSession();
    setMessages([]);
    setLogs([]);
  };

  const value = { send, replay, stop, reset, busy, status, messages, logs, speed, setSpeed };
  return (
    <AgentCtx.Provider value={value}>
      <VoiceProvider>{children}</VoiceProvider>
      <GhostCursor cursor={cursor} highlight={highlight} />
    </AgentCtx.Provider>
  );
};
