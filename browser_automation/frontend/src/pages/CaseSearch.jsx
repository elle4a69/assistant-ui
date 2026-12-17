import { useEffect, useState } from "react";
import axios from "axios";
import { toast } from "sonner";
import { Chrome, Scale } from "lucide-react";
import { LiveRun } from "./automation/LiveRun";
import { ExtensionCard } from "./automation/ExtensionCard";
import { useExtension } from "./automation/useExtension";

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const COUNTS = [20, 50, 100];
const NEEDS = "1.2.0";

export default function CaseSearch() {
  const ext = useExtension();
  const [url, setUrl] = useState("");
  const [limit, setLimit] = useState(20);
  const [runId, setRunId] = useState(null);
  const [runs, setRuns] = useState([]);
  const [busy, setBusy] = useState(false);
  const ready = ext.installed && ext.version >= NEEDS;

  const load = () => axios.get(`${API}/automation-runs`).then((r) => setRuns(r.data.filter((x) => x.kind === "case_search").slice(0, 10)));
  useEffect(() => { load(); }, []);

  const start = async () => {
    setBusy(true);
    try {
      const id = await ext.startRun({ mode: "case-search", start_url: url.trim(), limit, name: `Top ${limit}: ${url.trim()}` });
      setRunId(id);
      toast.success("Case search started in a new Chrome window");
      setTimeout(load, 1500);
    } catch (e) { toast.error(e.message); } finally { setBusy(false); }
  };

  return (
    <div className="space-y-8">
      <div>
        <p className="font-mono text-xs uppercase tracking-[0.25em] text-cyan-400/90">legal research · structured json</p>
        <h1 className="mt-2 flex items-center gap-3 font-display text-4xl font-extrabold tracking-tight text-slate-50"><Scale className="h-8 w-8 text-cyan-400" /> Case Search</h1>
        <p className="mt-2 max-w-2xl text-sm text-slate-400">Paste a search results or case list URL (e.g. AustLII) and choose how many results. Every case is opened in your browser and saved with all titled sections, fields and links into one JSON file.</p>
      </div>
      <div className="grid gap-6 xl:grid-cols-[1fr_280px]">
        <div className="min-w-0 space-y-6">
          <div data-testid="case-form" className="space-y-4 rounded-xl border border-white/[0.07] bg-[#0F172A]/60 p-5">
            <div className="space-y-2">
              <label htmlFor="case-url" className="field-label">Results URL</label>
              <input id="case-url" data-testid="case-url-input" value={url} onChange={(e) => setUrl(e.target.value)} className="field-input"
                placeholder="https://www.austlii.edu.au/cgi-bin/sinosrch.cgi?query=brown&meta=/au&mask_path=au/cases/cth/HCA" />
            </div>
            <div className="flex flex-wrap items-end gap-3">
              <div className="space-y-2">
                <label htmlFor="case-count" className="field-label">Number of results</label>
                <div className="flex items-center gap-2">
                  {COUNTS.map((c) => (
                    <button key={c} data-testid={`case-count-${c}`} onClick={() => setLimit(c)}
                      className={`rounded-md border px-3 py-2 text-sm transition-colors ${limit === c ? "border-cyan-400/60 bg-cyan-400/10 text-cyan-100" : "border-white/10 text-slate-400 hover:text-white"}`}>{c}</button>
                  ))}
                  <input id="case-count" data-testid="case-count-input" type="number" min={1} max={500} value={limit}
                    onChange={(e) => setLimit(Math.max(1, Math.min(500, Number(e.target.value) || 1)))} className="field-input w-24" />
                </div>
              </div>
              <button data-testid="case-run-btn" disabled={!ready || !/^https?:\/\/\S+/.test(url.trim()) || busy} onClick={start}
                title={ready ? "" : `Install or update the Chrome extension (v${NEEDS}+)`}
                className="ml-auto inline-flex items-center gap-2 rounded-md bg-indigo-500 px-5 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-indigo-400 disabled:opacity-40">
                <Chrome className="h-4 w-4" /> Run in my browser
              </button>
            </div>
            {!ready && <p data-testid="case-ext-hint" className="text-xs text-amber-300/90">Needs the Chrome extension v{NEEDS}+ (download it on the right, then reload it in chrome://extensions).</p>}
          </div>
          {runId && <LiveRun runId={runId} onFinish={load} />}
        </div>
        <div className="space-y-6">
          <ExtensionCard version={ext.version} />
          {runs.length > 0 && (
            <div data-testid="case-run-history" className="space-y-1">
              <p className="field-label">Recent case searches</p>
              {runs.map((r) => (
                <button key={r.id} data-testid={`case-history-${r.id}`} onClick={() => setRunId(r.id)}
                  className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs transition-colors ${runId === r.id ? "bg-white/5 text-slate-100" : "text-slate-400 hover:bg-white/[0.03]"}`}>
                  <span className="min-w-0 flex-1 truncate">{r.name}</span>
                  <span className="font-mono text-[10px] text-slate-500">{r.rows} · {r.status.replaceAll("_", " ")}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
