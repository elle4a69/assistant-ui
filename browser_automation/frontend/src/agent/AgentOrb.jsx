import { useEffect, useRef } from "react";
import { Mic, Loader2, Ear, AudioLines, Bot, MicOff } from "lucide-react";
import { useAgent } from "./AgentProvider";
import { useVoice } from "./VoiceProvider";
import { useFloating } from "./useFloating";

export const orbState = (v, busy, status) => {
  if (v.error && !v.active) return { key: "error", label: v.error, ring: "#FB7185" };
  if (v.state === "connecting") return { key: "connecting", label: "Connecting…", ring: "#A5B4FC" };
  if (v.state === "speaking") return { key: "speaking", label: "Speaking", ring: "#EC4899" };
  if (busy) return { key: "working", label: `Working · ${status.toLowerCase()}`, ring: "#F59E0B" };
  if (v.active) return { key: "listening", label: v.idleLeft !== null && v.idleLeft <= 10 ? `Listening · sleeps in ${Math.max(v.idleLeft, 0)}s` : "Listening", ring: "#06B6D4" };
  if (!v.available[v.provider]) return { key: "offline", label: "Voice not connected", ring: "#475569" };
  if (v.wakeListening) return { key: "armed", label: `Say “${v.wakePhrase}”`, ring: "#0E7490" };
  return { key: "idle", label: "Click to talk · double-click to chat", ring: "#6366F1" };
};

const ICON = { connecting: Loader2, speaking: AudioLines, listening: Mic, working: Bot, armed: Ear, offline: MicOff, error: MicOff, idle: Mic };

export const AgentOrb = ({ onDouble, small }) => {
  const v = useVoice();
  const { busy, status } = useAgent();
  const corner = () => ({ x: window.innerWidth - (small ? 60 : 84), y: window.innerHeight - (small ? 60 : 84) });
  const { box, setBox, onDragStart } = useFloating("agent_orb_pos", corner);
  const first = useRef(true);
  useEffect(() => { if (first.current) { first.current = false; return; } setBox(corner()); }, [small]); // eslint-disable-line react-hooks/exhaustive-deps
  const clickTimer = useRef(null);
  const st = orbState(v, busy, status);
  const Icon = ICON[st.key];
  const live = ["listening", "speaking", "working", "connecting"].includes(st.key);

  const onPointerDown = async (e) => {
    const dragged = await onDragStart(e);
    if (dragged) return;
    if (clickTimer.current) { clearTimeout(clickTimer.current); clickTimer.current = null; onDouble(); return; }
    clickTimer.current = setTimeout(() => { clickTimer.current = null; if (v.available[v.provider]) v.toggle(); else onDouble(); }, 260);
  };

  return (
    <div data-agent-ignore className="agent-orb-wrap" style={{ left: box.x, top: box.y }}>
      <span data-testid="agent-orb-label" className="agent-orb-label">{st.label}</span>
      <button data-testid="agent-orb" data-state={st.key} aria-label={st.label} onPointerDown={onPointerDown}
        className={`agent-orb ${small ? "agent-orb-sm" : ""} ${live ? "agent-orb-live" : ""}`} style={{ "--ring": st.ring }}>
        <Icon className={`${small ? "h-[18px] w-[18px]" : "h-6 w-6"} ${st.key === "connecting" ? "animate-spin" : ""}`} />
        {v.wakeListening && !v.active && <span className="agent-orb-dot" />}
      </button>
    </div>
  );
};
