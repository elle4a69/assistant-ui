import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import { Send, Square, Settings, X, RotateCcw, Activity, Mic, MicOff } from "lucide-react";
import { useAgent } from "./AgentProvider";
import { useVoice } from "./VoiceProvider";
import { useFloating } from "./useFloating";
import { SettingsPanel } from "./SettingsPanel";
import { orbState } from "./AgentOrb";

const Message = ({ m, i }) => (
  <div data-testid={`agent-message-${i}`} className={`agent-msg agent-msg-${m.role}`}>
    {m.source === "voice" && <Mic className="mr-1.5 inline h-3 w-3 opacity-70" />}
    {m.text}
  </div>
);

const Header = ({ st, onDrag, onClose, onSettings, activityOpen, onActivity }) => {
  const { reset } = useAgent();
  const stop = (e) => e.stopPropagation();
  return (
    <header onPointerDown={onDrag} className="flex cursor-move items-center gap-2 border-b border-white/5 px-3 py-2.5">
      <span data-testid="agent-connection-dot" data-state={st.key} className="h-2 w-2 shrink-0 rounded-full" style={{ background: st.ring, boxShadow: `0 0 8px ${st.ring}` }} />
      <div className="min-w-0 flex-1">
        <p className="font-display text-sm font-bold leading-tight text-slate-100">Pilot</p>
        <p data-testid="agent-status" className="truncate font-mono text-[10px] text-slate-400">{st.label}</p>
      </div>
      <div className="flex items-center" onPointerDown={stop}>
        <button data-testid="agent-activity-toggle" title="Activity window" onClick={onActivity} className={`agent-icon-btn ${activityOpen ? "text-cyan-300" : ""}`}><Activity className="h-4 w-4" /></button>
        <button data-testid="agent-reset-btn" title="New session" onClick={reset} className="agent-icon-btn"><RotateCcw className="h-4 w-4" /></button>
        <button data-testid="agent-settings-btn" title="Settings" onClick={onSettings} className="agent-icon-btn"><Settings className="h-4 w-4" /></button>
        <button data-testid="agent-card-close" title="Close" onClick={onClose} className="agent-icon-btn"><X className="h-4 w-4" /></button>
      </div>
    </header>
  );
};

const Composer = () => {
  const { send, stop, busy } = useAgent();
  const v = useVoice();
  const [text, setText] = useState("");
  const submit = (e) => { e.preventDefault(); send(text); setText(""); };
  return (
    <form onSubmit={submit} className="flex items-center gap-1.5 border-t border-white/5 p-2.5">
      <button type="button" data-testid={v.active ? "voice-stop-btn" : "voice-start-btn"} onClick={v.toggle} disabled={!v.available[v.provider] || v.state === "connecting"}
        title={v.available[v.provider] ? "Voice" : "Voice not connected"} className={`agent-send ${v.active ? "bg-pink-500 hover:bg-pink-400" : "bg-white/10 hover:bg-white/20"} disabled:opacity-30`}>
        {v.active ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
      </button>
      <input data-testid="agent-chat-input" value={text} onChange={(e) => setText(e.target.value)} placeholder={busy ? "Working…" : "Ask Pilot to do something…"}
        className="min-w-0 flex-1 rounded-md border border-white/10 bg-black/30 px-3 py-2 text-sm text-slate-100 outline-none placeholder:text-slate-600 focus:border-indigo-400/60" />
      {busy
        ? <button type="button" data-testid="agent-stop-btn" onClick={stop} className="agent-send bg-rose-500/80 hover:bg-rose-500"><Square className="h-4 w-4" /></button>
        : <button type="submit" data-testid="agent-send-btn" className="agent-send bg-indigo-500 hover:bg-indigo-400"><Send className="h-4 w-4" /></button>}
    </form>
  );
};

export const ChatCard = ({ onClose, activityOpen, onActivity, inlineLog }) => {
  const { messages, busy, status, logs } = useAgent();
  const v = useVoice();
  const [settings, setSettings] = useState(false);
  const { box, setBox, onDragStart, onResizeStart } = useFloating("agent_card_box", () => {
    const w = Math.min(380, window.innerWidth - 16);
    const h = Math.min(520, window.innerHeight - 120);
    return { w, h, x: window.innerWidth - w - 24, y: window.innerHeight - h - 100 };
  });
  const listRef = useRef(null);
  useEffect(() => { listRef.current?.scrollTo(0, listRef.current.scrollHeight); }, [messages]);
  const st = orbState(v, busy, status);

  return (
    <motion.div data-agent-ignore data-testid="agent-chat-card" initial={{ opacity: 0, scale: 0.96, y: 12 }} animate={{ opacity: 1, scale: 1, y: 0 }}
      className="agent-float" style={{ left: box.x, top: box.y, width: box.w, height: box.h }}>
      <div data-testid="agent-card-resize" onPointerDown={onResizeStart} onDoubleClick={() => setBox((b) => ({ ...b, w: 380, h: 520 }))} className="agent-corner" title="Drag to resize" />
      {settings ? (
        <SettingsPanel onClose={() => setSettings(false)} />
      ) : (
        <>
          <Header st={st} onDrag={onDragStart} onClose={onClose} onSettings={() => setSettings(true)} activityOpen={activityOpen} onActivity={onActivity} />
          <div ref={listRef} data-testid="agent-chat-messages" className="flex-1 space-y-2.5 overflow-y-auto px-3 py-3">
            {messages.length === 0 && <p className="pt-6 text-center text-xs text-slate-500">Tell Pilot what to do on this app. It navigates, fills forms and reads data while you watch.</p>}
            {messages.map((m, i) => <Message key={i} m={m} i={i} />)}
            {busy && status === "THINKING" && <div data-testid="agent-thinking" className="agent-dots"><span /><span /><span /></div>}
            {v.active && v.caption && <p data-testid="voice-caption" className="text-xs italic text-slate-500">“{v.caption}”</p>}
          </div>
          {inlineLog && (
            <div data-testid="agent-action-log" className="h-24 shrink-0 overflow-y-auto border-t border-white/5 bg-black/30 px-3 py-1.5 font-mono text-[10px]">
              {logs.length === 0 ? <p className="text-slate-600">No actions yet.</p> : logs.slice(-30).map((l, i) => <p key={i} className={l.ok ? "text-cyan-300/80" : "text-rose-400"}>{l.text}</p>)}
            </div>
          )}
          <Composer />
        </>
      )}
    </motion.div>
  );
};
