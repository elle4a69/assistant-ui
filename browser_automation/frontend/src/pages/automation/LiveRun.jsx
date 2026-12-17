import { useEffect, useRef, useState } from "react";
import axios from "axios";
import { Square, ShieldAlert, Check, X, Download, Globe, Loader2 } from "lucide-react";

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const DONE = ["done", "stopped", "error", "blocked"];
const STATUS_CLS = { done: "text-emerald-300", error: "text-rose-400", stopped: "text-slate-400", blocked: "text-rose-400", awaiting_confirmation: "text-amber-300" };

const useRun = (runId, onFinish) => {
  const [run, setRun] = useState(null);
  const [frame, setFrame] = useState(null);
  useEffect(() => {
    if (!runId) return undefined;
    let alive = true;
    let last = null;
    setRun(null);
    setFrame(null);
    const tick = async () => {
      try {
        const { data } = await axios.get(`${API}/automation-runs/${runId}`);
        if (!alive) return;
        setRun(data);
        const img = new Image();
        img.onload = () => alive && setFrame(img.src);
        img.src = `${API}/automation-runs/${runId}/frame?t=${Date.now()}`;
        if (data.status !== last) { last = data.status; onFinish?.(); }
        if (!DONE.includes(data.status)) setTimeout(tick, 700);
      } catch (e) { if (alive) setTimeout(tick, 1500); }
    };
    tick();
    return () => { alive = false; };
  }, [runId]); // eslint-disable-line react-hooks/exhaustive-deps
  return { run, frame };
};

const Confirm = ({ runId, pending }) => (
  <div data-testid="automation-confirm" className="flex flex-wrap items-center gap-3 rounded-lg border border-amber-400/40 bg-amber-400/10 p-3">
    <ShieldAlert className="h-5 w-5 text-amber-300" />
    <div className="min-w-0 flex-1 text-sm">
      <p className="text-amber-100">Approve: <b>{pending.action.type}</b> “{pending.label || pending.action.ref}”?</p>
      <p className="text-xs text-amber-200/70">{pending.reason}</p>
    </div>
    <button data-testid="automation-approve-btn" onClick={() => axios.post(`${API}/automation-runs/${runId}/confirm`, { approve: true })} className="inline-flex items-center gap-1 rounded bg-emerald-500 px-3 py-1.5 text-xs font-semibold text-white"><Check className="h-3 w-3" />Approve</button>
    <button data-testid="automation-deny-btn" onClick={() => axios.post(`${API}/automation-runs/${runId}/confirm`, { approve: false })} className="inline-flex items-center gap-1 rounded bg-white/10 px-3 py-1.5 text-xs text-white"><X className="h-3 w-3" />Deny</button>
  </div>
);

const DataTable = ({ runId, name, ds }) => (
  <div data-testid={`automation-dataset-${name}`} className="rounded-xl border border-white/[0.07]">
    <div className="flex items-center justify-between border-b border-white/5 px-4 py-2">
      <p className="text-sm text-slate-200">{name} <span className="font-mono text-xs text-slate-500">· {ds.rows.length} rows</span></p>
      <a data-testid={`automation-csv-${name}`} href={`${API}/automation-runs/${runId}/csv?name=${encodeURIComponent(name)}`} className="inline-flex items-center gap-1 text-xs text-cyan-300 hover:text-cyan-200"><Download className="h-3.5 w-3.5" />CSV</a>
    </div>
    <div className="max-h-72 overflow-auto">
      <table className="w-full text-left text-xs">
        <thead className="sticky top-0 bg-[#0F172A] font-mono uppercase text-slate-500"><tr>{ds.columns.map((c) => <th key={c} className="px-3 py-2">{c}</th>)}</tr></thead>
        <tbody>{ds.rows.map((r, i) => <tr key={i} className="border-t border-white/5">{ds.columns.map((c) => <td key={c} className="max-w-[260px] truncate px-3 py-1.5 text-slate-300">{r[c]}</td>)}</tr>)}</tbody>
      </table>
    </div>
  </div>
);

const Feed = ({ run }) => {
  const ref = useRef(null);
  useEffect(() => { ref.current?.scrollTo(0, ref.current.scrollHeight); }, [run.logs.length, run.messages.length]);
  const items = [...run.messages.map((m) => ({ ...m, kind: "say" })), ...run.logs.map((l) => ({ ...l, kind: "log" }))].sort((a, b) => a.t.localeCompare(b.t));
  return (
    <div ref={ref} data-testid="automation-feed" className="h-64 space-y-1.5 overflow-y-auto rounded-xl border border-white/[0.07] bg-black/30 p-3 text-xs">
      {items.map((it, i) => it.kind === "say"
        ? <p key={i} className="rounded bg-white/[0.04] px-2 py-1.5 text-slate-200">{it.text}</p>
        : <p key={i} className={`font-mono ${it.ok ? "text-cyan-300/80" : "text-rose-400"}`}>› {it.text}</p>)}
    </div>
  );
};

export const LiveRun = ({ runId, onFinish }) => {
  const { run, frame } = useRun(runId, onFinish);
  if (!run) return <div className="grid h-80 place-items-center text-slate-500"><Loader2 className="h-6 w-6 animate-spin" /></div>;
  const active = !DONE.includes(run.status);
  const hideFrame = run.source === "extension" && !frame;
  return (
    <div data-testid="automation-live" className="space-y-4">
      <div className="overflow-hidden rounded-xl border border-white/[0.07] bg-black">
        <div className="flex items-center gap-2 border-b border-white/5 bg-[#0F172A] px-3 py-2">
          <Globe className="h-3.5 w-3.5 shrink-0 text-slate-500" />
          <p data-testid="automation-live-url" className="min-w-0 flex-1 truncate font-mono text-[11px] text-slate-400">{run.url || run.start_url}</p>
          <span data-testid="automation-status" className={`font-mono text-[10px] uppercase tracking-wider ${STATUS_CLS[run.status] || "text-cyan-300"}`}>
            {active && <span className="mr-1 inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-current align-middle" />}{run.status.replaceAll("_", " ")}{run.kind === "case_search" ? "" : ` · step ${run.step}`}
          </span>
          {active && <button data-testid="automation-stop-btn" onClick={() => axios.post(`${API}/automation-runs/${runId}/stop`)} className="inline-flex items-center gap-1 rounded bg-rose-500/80 px-2 py-1 text-[11px] text-white hover:bg-rose-500"><Square className="h-3 w-3" />Stop</button>}
        </div>
        {frame
          ? <img data-testid="automation-live-frame" src={frame} alt="Live view of the cloud browser" className="aspect-[16/10] w-full object-contain" />
          : hideFrame
            ? <p className="px-3 py-2 text-xs text-slate-500">{active ? "Running in your Chrome window…" : "Ran in your own Chrome browser (extension)"}</p>
            : <div className="grid aspect-[16/10] place-items-center text-sm text-slate-600">{active ? "Starting browser…" : "No preview available"}</div>}
      </div>
      {run.pending && <Confirm runId={runId} pending={run.pending} />}
      {run.kind === "case_search" && (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-cyan-400/25 bg-cyan-400/[0.05] p-3">
          <p data-testid="case-progress" className="flex-1 text-sm text-slate-200">
            {(run.data.cases?.rows.length || 0)} of {run.limit} cases collected
          </p>
          <a data-testid="case-json-download" href={`${API}/case-runs/${runId}/json`}
            className="inline-flex items-center gap-2 rounded-md bg-cyan-500 px-4 py-2 text-sm font-semibold text-[#04111a] transition-colors hover:bg-cyan-400">
            <Download className="h-4 w-4" /> Download JSON
          </a>
        </div>
      )}
      <Feed run={run} />
      {Object.entries(run.data).map(([name, ds]) => <DataTable key={name} runId={runId} name={name} ds={ds} />)}
    </div>
  );
};
