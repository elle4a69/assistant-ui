import { Chrome, Download } from "lucide-react";

const BASE = process.env.REACT_APP_BACKEND_URL;
const STEPS = [
  "Download and unzip the extension",
  "Open chrome://extensions and switch on Developer mode",
  "Click “Load unpacked” and choose the aether-pilot folder",
  "Pin Aether Pilot, open any website, click the icon and describe the task",
];

export const ExtensionCard = ({ version }) => (
  <div data-testid="extension-card" className="space-y-3 rounded-xl border border-indigo-400/25 bg-indigo-500/[0.06] p-4">
    <div className="flex items-center gap-2">
      <Chrome className="h-4 w-4 text-indigo-300" />
      <p className="text-sm font-semibold text-slate-100">Chrome extension</p>
      <span data-testid="extension-status" className={`ml-auto font-mono text-[10px] uppercase ${version ? "text-emerald-300" : "text-slate-500"}`}>
        {version ? `connected v${version}` : "not detected"}
      </span>
    </div>
    {version && version < "1.3.0" && <p className="text-xs text-amber-300">Update needed: download again and reload it in chrome://extensions.</p>}
    <p className="text-xs leading-relaxed text-slate-400">Runs the same agent in your own browser, on your own internet and logins. Use it for sites that block cloud browsers (like AustLII).</p>
    <ol className="list-decimal space-y-1 pl-4 text-xs text-slate-400">
      {STEPS.map((s) => <li key={s}>{s}</li>)}
    </ol>
    <a data-testid="extension-download-btn" href={`${BASE}/api/extension/download?api=${encodeURIComponent(BASE)}`}
      className="inline-flex items-center gap-2 rounded-md bg-indigo-500 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-indigo-400">
      <Download className="h-3.5 w-3.5" /> Download extension
    </a>
  </div>
);
