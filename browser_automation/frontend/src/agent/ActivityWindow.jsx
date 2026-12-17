import { useEffect, useRef } from "react";
import { X } from "lucide-react";
import { useAgent } from "./AgentProvider";
import { useFloating } from "./useFloating";

export const ActivityWindow = ({ onClose }) => {
  const { logs } = useAgent();
  const { box, onDragStart } = useFloating("agent_activity_box", () => {
    const w = Math.min(360, window.innerWidth - 16);
    return window.innerWidth < 640 ? { x: 8, y: 72, w, h: 180 } : { x: 24, y: window.innerHeight - 260, w, h: 220 };
  });
  const ref = useRef(null);
  useEffect(() => { ref.current?.scrollTo(0, ref.current.scrollHeight); }, [logs]);
  return (
    <div data-agent-ignore data-testid="agent-activity-window" className="agent-float" style={{ left: box.x, top: box.y, width: box.w, height: box.h }}>
      <div onPointerDown={onDragStart} className="flex cursor-move items-center justify-between border-b border-white/5 px-3 py-2">
        <span className="font-mono text-[10px] uppercase tracking-widest text-slate-400">Activity</span>
        <button data-testid="agent-activity-close" onPointerDown={(e) => e.stopPropagation()} onClick={onClose} className="agent-icon-btn"><X className="h-3.5 w-3.5" /></button>
      </div>
      <div ref={ref} data-testid="agent-action-log" className="flex-1 overflow-y-auto px-3 py-2 font-mono text-[11px]">
        {logs.length === 0 && <p className="text-slate-600">No actions yet.</p>}
        {logs.map((l, i) => (
          <p key={i} className={l.ok ? "text-cyan-300/80" : "text-rose-400"}><span className="text-slate-600">[{l.t}s]</span> {l.text}</p>
        ))}
      </div>
    </div>
  );
};
