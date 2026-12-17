import { useEffect, useState } from "react";
import axios from "axios";
import { toast } from "sonner";
import { AutomationForm } from "./automation/AutomationForm";
import { AutomationList } from "./automation/AutomationList";
import { LiveRun } from "./automation/LiveRun";
import { ExtensionCard } from "./automation/ExtensionCard";
import { useExtension } from "./automation/useExtension";

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const err = (e) => toast.error(e.response?.data?.detail || e.message);

const RunHistory = ({ runs, current, onPick }) => (
  <div data-testid="automation-run-history" className="space-y-1">
    <p className="field-label">Recent runs</p>
    {runs.map((r) => (
      <button key={r.id} data-testid={`automation-history-${r.id}`} onClick={() => onPick(r.id)}
        className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs transition-colors ${current === r.id ? "bg-white/5 text-slate-100" : "text-slate-400 hover:bg-white/[0.03]"}`}>
        <span className="min-w-0 flex-1 truncate">{r.name}</span>
        <span className="font-mono text-[10px] text-slate-500">{r.rows ? `${r.rows} rows · ` : ""}{r.status.replaceAll("_", " ")}</span>
      </button>
    ))}
  </div>
);

export default function Automations() {
  const [items, setItems] = useState([]);
  const [runs, setRuns] = useState([]);
  const [editing, setEditing] = useState(null);
  const [formKey, setFormKey] = useState(0);
  const [runId, setRunId] = useState(null);
  const [busy, setBusy] = useState(false);
  const ext = useExtension();

  const load = () => {
    axios.get(`${API}/automations`).then((r) => setItems(r.data));
    axios.get(`${API}/automation-runs`).then((r) => setRuns(r.data.slice(0, 12)));
  };
  useEffect(load, []);

  const save = async (f) => {
    setBusy(true);
    try {
      if (editing?.id) await axios.put(`${API}/automations/${editing.id}`, f);
      else await axios.post(`${API}/automations`, f);
      toast.success("Automation saved");
      setEditing(null);
      setFormKey((k) => k + 1);
      load();
    } catch (e) { err(e); } finally { setBusy(false); }
  };

  const start = async (req) => {
    setBusy(true);
    try {
      const { data } = await req();
      setRunId(data.run_id);
      setTimeout(load, 1500);
    } catch (e) { err(e); } finally { setBusy(false); }
  };
  const runAdhoc = (f) => start(() => (editing?.id ? axios.put(`${API}/automations/${editing.id}`, f).then(() => axios.post(`${API}/automations/${editing.id}/run`)) : axios.post(`${API}/automation-runs`, f)));
  const runSaved = (a) => start(() => axios.post(`${API}/automations/${a.id}/run`));
  const runInBrowser = async (f) => {
    setBusy(true);
    try {
      const id = await ext.startRun({ task: f.task, start_url: f.start_url, name: f.name || f.start_url, automation_id: f.id || null });
      setRunId(id);
      toast.success("Running in a new Chrome window");
      setTimeout(load, 1500);
    } catch (e) { toast.error(e.message); } finally { setBusy(false); }
  };
  const remove = async (a) => {
    if (!window.confirm(`Delete automation "${a.name}"?`)) return;
    await axios.delete(`${API}/automations/${a.id}`); toast.success("Deleted"); load(); };

  return (
    <div className="space-y-8">
      <div>
        <p className="font-mono text-xs uppercase tracking-[0.25em] text-cyan-400/90">cloud browser · any website</p>
        <h1 className="mt-2 font-display text-4xl font-extrabold tracking-tight text-slate-50">Web Automations</h1>
        <p className="mt-2 max-w-2xl text-sm text-slate-400">Point the agent at any website and describe the job. Watch it browse live, approve anything risky, and download what it collects.</p>
      </div>
      <div className="grid gap-6 xl:grid-cols-[280px_1fr]">
        <div className="space-y-6">
          <AutomationList items={items} onRun={runSaved} onRunExt={ext.installed ? runInBrowser : null} onEdit={(a) => { setEditing(a); setFormKey((k) => k + 1); }} onDelete={remove} activeId={editing?.id} />
          {runs.length > 0 && <RunHistory runs={runs} current={runId} onPick={setRunId} />}
          <ExtensionCard version={ext.version} />
        </div>
        <div className="min-w-0 space-y-6">
          {runId && <LiveRun runId={runId} onFinish={load} />}
          <AutomationForm key={formKey} initial={editing ? { ...editing, cookies: "" } : null} onSave={save} onRun={runAdhoc} onRunExt={ext.installed ? runInBrowser : null} busy={busy} />
          {editing && <button data-testid="automation-cancel-edit" onClick={() => { setEditing(null); setFormKey((k) => k + 1); }} className="text-xs text-slate-500 hover:text-slate-300">Cancel editing</button>}
        </div>
      </div>
    </div>
  );
}
