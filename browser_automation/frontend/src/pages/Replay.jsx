import { useEffect, useMemo, useState } from "react";
import axios from "axios";
import { toast } from "sonner";
import { Play, Pause, SkipBack, SkipForward, ChevronLeft, ChevronRight, Trash2, Clapperboard } from "lucide-react";
import { useAgent } from "@/agent";
import { buildSteps, filledValues, describeStep } from "./replaySteps";

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

const SessionList = ({ sessions, active, onPick, onDelete }) => (
  <div data-testid="replay-session-list" className="space-y-2">
    {sessions.length === 0 && <p data-testid="replay-empty" className="text-sm text-slate-500">No agent sessions yet. Chat with the agent first.</p>}
    {sessions.map((s) => (
      <div key={s.session_id} className={`group flex items-start gap-2 rounded-lg border p-3 transition-colors ${active === s.session_id ? "border-cyan-400/50 bg-cyan-400/5" : "border-white/[0.07] hover:border-white/20"}`}>
        <button data-testid={`replay-session-${s.session_id}`} onClick={() => onPick(s.session_id)} className="min-w-0 flex-1 text-left">
          <p className="truncate text-sm text-slate-100">{s.title}</p>
          <p className="mt-1 font-mono text-[10px] text-slate-500">{new Date(s.updated_at).toLocaleString()} · {s.steps} actions</p>
        </button>
        <button aria-label="Delete session" data-testid={`replay-delete-${s.session_id}`} onClick={() => onDelete(s.session_id)} className="text-slate-600 hover:text-rose-400"><Trash2 className="h-4 w-4" /></button>
      </div>
    ))}
  </div>
);

const Controls = ({ i, n, playing, setI, setPlaying }) => (
  <div className="flex items-center gap-2">
    {[[SkipBack, "first", () => setI(0)], [ChevronLeft, "prev", () => setI(Math.max(0, i - 1))]].map(([I, id, fn]) => (
      <button key={id} data-testid={`replay-${id}-btn`} onClick={fn} className="agent-icon-btn border border-white/10"><I className="h-4 w-4" /></button>
    ))}
    <button data-testid="replay-play-btn" onClick={() => setPlaying(!playing)} className="grid h-9 w-9 place-items-center rounded-md bg-indigo-500 text-white hover:bg-indigo-400">
      {playing ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
    </button>
    {[[ChevronRight, "next", () => setI(Math.min(n - 1, i + 1))], [SkipForward, "last", () => setI(n - 1)]].map(([I, id, fn]) => (
      <button key={id} data-testid={`replay-${id}-btn`} onClick={fn} className="agent-icon-btn border border-white/10"><I className="h-4 w-4" /></button>
    ))}
    <span data-testid="replay-step-counter" className="ml-2 font-mono text-xs text-slate-400">step {n ? i + 1 : 0} / {n}</span>
  </div>
);

const StepRow = ({ s, idx, current, onClick }) => (
  <button data-testid={`replay-step-${idx}`} onClick={onClick}
    className={`flex w-full gap-3 rounded-md px-3 py-2 text-left text-sm transition-colors ${current ? "bg-cyan-400/10 text-slate-50" : idx < 0 ? "" : "text-slate-400 hover:bg-white/[0.03]"}`}>
    <span className="w-6 shrink-0 font-mono text-[10px] text-slate-600">{idx + 1}</span>
    <span className={`shrink-0 font-mono text-[10px] uppercase ${s.kind === "user" ? "text-indigo-300" : s.kind === "say" ? "text-amber-300" : s.ok === false ? "text-rose-400" : "text-cyan-300"}`}>{s.kind === "action" ? s.action.type : s.kind}</span>
    <span className="line-clamp-2">{describeStep(s)}</span>
  </button>
);

export default function Replay() {
  const { replay, busy } = useAgent();
  const [sessions, setSessions] = useState([]);
  const [active, setActive] = useState(null);
  const [timeline, setTimeline] = useState([]);
  const [i, setI] = useState(0);
  const [playing, setPlaying] = useState(false);
  const steps = useMemo(() => buildSteps(timeline), [timeline]);
  const values = useMemo(() => filledValues(steps.slice(0, i + 1)), [steps, i]);

  const loadSessions = () => axios.get(`${API}/agent/sessions`).then((r) => setSessions(r.data));
  useEffect(() => { loadSessions(); }, []);
  useEffect(() => {
    if (!playing) return;
    if (i >= steps.length - 1) { setPlaying(false); return; }
    const t = setTimeout(() => setI(i + 1), 1000);
    return () => clearTimeout(t);
  }, [playing, i, steps.length]);

  const pick = async (id) => {
    setActive(id); setI(0); setPlaying(false);
    const { data } = await axios.get(`${API}/agent/sessions/${id}/timeline`);
    setTimeline(data);
  };
  const remove = async (id) => {
    await axios.delete(`${API}/agent/sessions/${id}`);
    toast.success("Session deleted");
    if (active === id) { setActive(null); setTimeline([]); }
    loadSessions();
  };
  const replayOnScreen = () => {
    const picked = steps.slice(0, i + 1).filter((s) => s.kind === "action" && s.ok !== false && s.action.type !== "click" && s.action.type !== "wait");
    const acts = picked.map((s) => s.action);
    if (picked.length && acts[0].type !== "navigate" && picked[0].path) acts.unshift({ type: "navigate", path: picked[0].path });
    replay(acts);
  };
  const cur = steps[i];

  return (
    <div className="space-y-8">
      <div>
        <p className="font-mono text-xs uppercase tracking-[0.25em] text-cyan-400/90">audit · agent sessions</p>
        <h1 className="mt-2 font-display text-4xl font-extrabold tracking-tight text-slate-50">Session Replay</h1>
      </div>
      <div className="grid gap-6 lg:grid-cols-[260px_1fr]">
        <SessionList sessions={sessions} active={active} onPick={pick} onDelete={remove} />
        {!active ? <p className="text-sm text-slate-500">Select a session to replay it step by step.</p> : (
          <div className="space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <Controls i={i} n={steps.length} playing={playing} setI={setI} setPlaying={setPlaying} />
              <button data-testid="replay-on-screen-btn" disabled={busy || !steps.length} onClick={replayOnScreen}
                className="inline-flex items-center gap-2 rounded-md border border-cyan-400/40 px-4 py-2 text-sm text-cyan-200 transition-colors hover:bg-cyan-400/10 disabled:opacity-40">
                <Clapperboard className="h-4 w-4" /> Re-enact up to this step
              </button>
            </div>
            <div className="h-1 overflow-hidden rounded bg-white/5"><div data-testid="replay-progress" className="h-full bg-cyan-400 transition-[width] duration-500" style={{ width: `${steps.length ? ((i + 1) / steps.length) * 100 : 0}%` }} /></div>
            {cur && (
              <div data-testid="replay-current-step" className="rounded-xl border border-cyan-400/20 bg-[#0F172A] p-5">
                <p className="font-mono text-[10px] uppercase tracking-wider text-slate-500">{cur.path || ""} {cur.at ? `· ${new Date(cur.at).toLocaleTimeString()}` : ""}</p>
                <p className="mt-2 text-base text-slate-100">{describeStep(cur)}</p>
                {cur.error && <p className="mt-2 text-sm text-rose-400">{cur.error}</p>}
              </div>
            )}
            <div className="grid gap-5 xl:grid-cols-[1fr_280px]">
              <div data-testid="replay-steps" className="max-h-[420px] space-y-0.5 overflow-y-auto rounded-xl border border-white/[0.07] p-2">
                {steps.map((s, idx) => <StepRow key={idx} s={s} idx={idx} current={idx === i} onClick={() => { setPlaying(false); setI(idx); }} />)}
              </div>
              <div data-testid="replay-filled-values" className="rounded-xl border border-white/[0.07] p-4">
                <p className="field-label mb-3">Filled so far</p>
                {Object.keys(values).length === 0 ? <p className="text-sm text-slate-500">Nothing filled yet.</p> : (
                  <dl className="space-y-2 text-sm">
                    {Object.entries(values).map(([k, v]) => <div key={k}><dt className="text-xs text-slate-500">{k}</dt><dd className="text-slate-100">{v}</dd></div>)}
                  </dl>
                )}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
