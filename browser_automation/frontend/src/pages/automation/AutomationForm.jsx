import { useState } from "react";
import { Play, Save, Cookie, ChevronDown, Chrome } from "lucide-react";

const EXAMPLES = [
  { name: "Book prices", start_url: "https://books.toscrape.com", task: "Extract the title and price of every book on the first 2 pages." },
  { name: "Quotes collector", start_url: "https://quotes.toscrape.com", task: "Extract each quote, its author and tags from the first page." },
];

export const AutomationForm = ({ initial, onSave, onRun, onRunExt, busy }) => {
  const [f, setF] = useState(initial || { name: "", start_url: "", task: "", cookies: "" });
  const [showCookies, setShowCookies] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const valid = f.start_url.trim() && f.task.trim();

  return (
    <div data-testid="automation-form" className="space-y-4 rounded-xl border border-white/[0.07] bg-[#0F172A]/60 p-5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="field-label mr-1">Try</span>
        {EXAMPLES.map((ex, i) => (
          <button key={ex.name} data-testid={`automation-example-${i}`} onClick={() => setF({ ...f, ...ex })} className="rounded-full border border-white/10 px-3 py-1 text-xs text-slate-300 transition-colors hover:border-cyan-400/50 hover:text-white">{ex.name}</button>
        ))}
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-2">
          <label htmlFor="auto-name" className="field-label">Name</label>
          <input id="auto-name" data-testid="automation-name-input" value={f.name} onChange={set("name")} placeholder="e.g. Daily price check" className="field-input" />
        </div>
        <div className="space-y-2">
          <label htmlFor="auto-url" className="field-label">Start website</label>
          <input id="auto-url" data-testid="automation-url-input" value={f.start_url} onChange={set("start_url")} placeholder="https://example.com" className="field-input" />
        </div>
      </div>
      <div className="space-y-2">
        <label htmlFor="auto-task" className="field-label">What should the agent do?</label>
        <textarea id="auto-task" data-testid="automation-task-input" rows={3} value={f.task} onChange={set("task")} className="field-input resize-none"
          placeholder="e.g. Search for 'wireless headphones', then extract name, price and rating of the first 20 results" />
      </div>
      <button data-testid="automation-cookies-toggle" onClick={() => setShowCookies(!showCookies)} className="flex items-center gap-2 text-xs text-slate-400 hover:text-slate-200">
        <Cookie className="h-3.5 w-3.5 text-amber-300" /> Log in with cookies (optional){initial?.cookie_count ? ` · ${initial.cookie_count} saved` : ""}
        <ChevronDown className={`h-3 w-3 transition-transform ${showCookies ? "rotate-180" : ""}`} />
      </button>
      {showCookies && (
        <div className="space-y-2">
          <textarea data-testid="automation-cookies-input" rows={3} value={f.cookies || ""} onChange={set("cookies")} className="field-input resize-none font-mono text-xs"
            placeholder='Paste a JSON export from a cookie extension (e.g. Cookie-Editor → Export → JSON), or "name=value; name2=value2"' />
          <p className="text-xs text-slate-500">Cookies let the cloud browser act as you on that site. They are stored on the server and never shown again{initial?.id ? "; leave empty to keep the saved ones" : ""}.</p>
        </div>
      )}
      <div className="flex flex-wrap justify-end gap-3">
        <button data-testid="automation-save-btn" disabled={!valid || busy} onClick={() => onSave(f)}
          className="inline-flex items-center gap-2 rounded-md border border-white/10 px-4 py-2 text-sm text-slate-200 transition-colors hover:border-white/25 disabled:opacity-40">
          <Save className="h-4 w-4" /> {initial?.id ? "Save changes" : "Save automation"}
        </button>
        <button data-testid="automation-run-ext-btn" disabled={!valid || busy || !onRunExt} onClick={() => onRunExt(f)}
          title={onRunExt ? "Runs in a new window of your own Chrome" : "Install or update the Chrome extension to run in your browser"}
          className="inline-flex items-center gap-2 rounded-md border border-indigo-400/40 px-4 py-2 text-sm text-indigo-200 transition-colors hover:bg-indigo-500/10 disabled:opacity-40">
          <Chrome className="h-4 w-4" /> Run in my browser
        </button>
        <button data-testid="automation-run-btn" disabled={!valid || busy} onClick={() => onRun(f)}
          className="inline-flex items-center gap-2 rounded-md bg-indigo-500 px-5 py-2 text-sm font-semibold text-white transition-colors hover:bg-indigo-400 disabled:opacity-40">
          <Play className="h-4 w-4" /> Run in cloud
        </button>
      </div>
    </div>
  );
};
