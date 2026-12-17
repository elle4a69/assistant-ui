import { useState } from "react";
import axios from "axios";
import { toast } from "sonner";
const API = process.env.REACT_APP_BACKEND_URL + "/api";
const EXAMPLE = '[\n  { "type": "click", "selector": "[data-testid=\\"nav-records\\"]" },\n  { "type": "assert_url", "expected": "/records" },\n  { "type": "assert_text", "expected": "Records" }\n]';

export default function QASentinel() {
  const [name, setName] = useState("Navigation smoke test");
  const [url, setUrl] = useState(window.location.origin);
  const [actions, setActions] = useState(EXAMPLE);
  const [run, setRun] = useState(null);
  const [busy, setBusy] = useState(false);
  async function start(e) {
    e.preventDefault();
    let parsed;
    try { parsed = JSON.parse(actions); if (!Array.isArray(parsed)) throw new Error("Actions must be a JSON array"); }
    catch (error) { toast.error("Invalid workflow JSON: " + error.message); return; }
    setBusy(true);
    try {
      const { data } = await axios.post(API + "/qa/runs", { name, start_url: url, actions: parsed });
      setRun(data);
      toast[data.status === "passed" ? "success" : "error"](data.status === "passed" ? "QA workflow passed" : "QA workflow found an issue");
    } catch (error) { toast.error(error.response?.data?.detail || error.message); }
    finally { setBusy(false); }
  }
  return <div className="space-y-8">
    <div><p className="font-mono text-xs uppercase tracking-[0.25em] text-cyan-400/90">workflow runner · browser evidence</p><h1 className="mt-2 font-display text-4xl font-extrabold tracking-tight text-slate-50">QA Sentinel</h1><p className="mt-2 max-w-3xl text-sm text-slate-400">Executes a repeatable UI journey. Each action is checked against browser errors, failed requests, assertions, route changes, and a screenshot.</p></div>
    <form onSubmit={start} className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_360px]">
      <section className="space-y-4 rounded-xl border border-white/10 bg-white/[0.025] p-5">
        <label className="block text-sm text-slate-300">Workflow name<input value={name} onChange={e=>setName(e.target.value)} className="mt-1.5 w-full rounded-md border border-white/10 bg-black/20 px-3 py-2 text-white"/></label>
        <label className="block text-sm text-slate-300">Start URL<input value={url} onChange={e=>setUrl(e.target.value)} className="mt-1.5 w-full rounded-md border border-white/10 bg-black/20 px-3 py-2 text-white"/></label>
        <label className="block text-sm text-slate-300">Actions (JSON)<textarea value={actions} onChange={e=>setActions(e.target.value)} rows={14} spellCheck="false" className="mt-1.5 w-full rounded-md border border-white/10 bg-black/20 px-3 py-2 font-mono text-xs leading-5 text-slate-200"/></label>
        <p className="text-xs leading-5 text-slate-500">Actions: navigate, click, type, press, wait, assert_text, assert_url. Stops on the first failed step, preserving clear causal evidence.</p>
        <button disabled={busy} className="rounded-md bg-cyan-400 px-4 py-2 text-sm font-bold text-slate-950 disabled:opacity-50">{busy ? "Running browser check…" : "Run QA workflow"}</button>
      </section>
      <aside className="rounded-xl border border-white/10 bg-white/[0.025] p-5"><p className="text-sm font-semibold text-slate-100">What this catches</p><ul className="mt-3 space-y-2 text-sm text-slate-400"><li>• Console and page errors</li><li>• Failed requests and HTTP 4xx/5xx</li><li>• Broken expected text or navigation</li><li>• Screenshot after every action</li></ul><p className="mt-5 text-xs leading-5 text-slate-500">Use this for safe validation journeys—not payment, publishing, or deletion flows.</p></aside>
    </form>
    {run && <section className="rounded-xl border border-white/10 bg-white/[0.025] p-5"><div className="flex items-center justify-between"><h2 className="font-semibold text-slate-100">{run.name}: {run.status}</h2><span className={run.status === "passed" ? "text-emerald-400" : "text-rose-400"}>{run.passed} passed · {run.failed} failed</span></div><div className="mt-4 space-y-3">{run.steps.map(step=><div key={step.index} className={"rounded-lg border p-3 "+(step.passed ? "border-emerald-400/20 bg-emerald-400/5" : "border-rose-400/25 bg-rose-400/5")}><p className="text-sm text-slate-100"><span className="font-mono text-xs text-slate-400">{step.action.type}</span> {step.label || "action"}</p>{step.error && <p className="mt-1 text-xs text-rose-200">{step.error}</p>}{step.evidence?.length>0 && <p className="mt-1 text-xs text-amber-200">{step.evidence.length} browser event(s) correlated with this action</p>}{step.screenshot && <a className="mt-2 inline-block text-xs text-cyan-300 hover:text-cyan-100" href={process.env.REACT_APP_BACKEND_URL + step.screenshot} target="_blank" rel="noreferrer">Open screenshot evidence</a>}</div>)}</div></section>}
  </div>;
}