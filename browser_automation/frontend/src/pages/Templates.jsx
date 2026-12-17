import { useEffect, useState } from "react";
import axios from "axios";
import { toast } from "sonner";
import { ScanSearch, Save, Download, Trash2, Loader2, Cloud, Chrome } from "lucide-react";
import { FieldTable } from "./templates/FieldTable";

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const EMPTY = { name: "", url: "", via: "cloud", fields: [], buttons: [], forms: [], notes: "" };
const err = (e) => toast.error(e.response?.data?.detail || e.message);

export default function Templates() {
  const [list, setList] = useState([]);
  const [t, setT] = useState(EMPTY);
  const [busy, setBusy] = useState(false);
  const [counts, setCounts] = useState(null);
  const load = () => axios.get(`${API}/templates`).then((r) => setList(r.data));
  useEffect(() => { load(); }, []);

  const discover = async () => {
    setBusy(true);
    try {
      const { data } = await axios.post(`${API}/templates/discover`, { url: t.url, via: t.via });
      setT({ ...t, url: data.url || t.url, name: t.name || data.title || "", fields: data.fields, buttons: data.buttons, forms: data.forms });
      setCounts(data.counts);
      toast.success(`Found ${data.counts.fields} fields in ${data.counts.forms} form(s)`);
    } catch (e) { err(e); } finally { setBusy(false); }
  };
  const save = async () => {
    try {
      const body = { ...t, fields: t.fields, name: t.name || t.url };
      const { data } = t.id ? await axios.put(`${API}/templates/${t.id}`, body) : await axios.post(`${API}/templates`, body);
      setT(data);
      toast.success("Template saved");
      load();
    } catch (e) { err(e); }
  };
  const remove = async (x) => {
    if (!window.confirm(`Delete template "${x.name}"?`)) return;
    await axios.delete(`${API}/templates/${x.id}`);
    if (t.id === x.id) setT(EMPTY);
    load();
  };
  const exportJson = () => {
    const blob = new Blob([JSON.stringify({ ...t, fields: t.fields.filter((f) => f.include !== false) }, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${(t.name || "template").replace(/[^\w-]+/g, "_")}.json`;
    a.click();
  };

  return (
    <div className="space-y-8">
      <div>
        <p className="font-mono text-xs uppercase tracking-[0.25em] text-cyan-400/90">website templates · field discovery</p>
        <h1 className="mt-2 font-display text-4xl font-extrabold tracking-tight text-slate-50">Templates</h1>
        <p className="mt-2 max-w-2xl text-sm text-slate-400">Step 1: enter a page URL and press <b>Discover fields</b>. The page is scanned deeply (all forms, hidden sections, shadow DOM and same-origin frames) and every field is listed with its label, type, options, rules and selector. Step 2: rename, untick or set default values. Step 3: save it as a reusable template or export it as JSON.</p>
      </div>
      <div className="grid gap-6 xl:grid-cols-[260px_1fr]">
        <div data-testid="template-list" className="space-y-2">
          <div className="flex items-center justify-between"><p className="field-label">Saved templates</p>
            <button data-testid="template-new-btn" onClick={() => { setT(EMPTY); setCounts(null); }} className="text-xs text-cyan-300 hover:text-cyan-200">+ New</button></div>
          {list.length === 0 && <p className="text-sm text-slate-500">None yet.</p>}
          {list.map((x) => (
            <div key={x.id} className={`flex items-start gap-2 rounded-lg border p-3 ${t.id === x.id ? "border-cyan-400/50 bg-cyan-400/5" : "border-white/[0.07] hover:border-white/20"}`}>
              <button data-testid={`template-item-${x.id}`} onClick={() => { setT(x); setCounts(null); }} className="min-w-0 flex-1 text-left">
                <p className="truncate text-sm text-slate-100">{x.name}</p>
                <p className="truncate font-mono text-[10px] text-slate-500">{x.fields.length} fields · {x.url}</p>
              </button>
              <button aria-label="Delete template" data-testid={`template-delete-${x.id}`} onClick={() => remove(x)} className="text-slate-600 hover:text-rose-400"><Trash2 className="h-4 w-4" /></button>
            </div>
          ))}
        </div>
        <div className="min-w-0 space-y-5">
          <div className="space-y-4 rounded-xl border border-white/[0.07] bg-[#0F172A]/60 p-5">
            <div className="grid gap-4 sm:grid-cols-[1fr_220px]">
              <div className="space-y-2"><label htmlFor="tpl-url" className="field-label">Page URL</label>
                <input id="tpl-url" data-testid="template-url-input" value={t.url} onChange={(e) => setT({ ...t, url: e.target.value })} placeholder="https://example.com/signup" className="field-input" /></div>
              <div className="space-y-2"><label htmlFor="tpl-name" className="field-label">Template name</label>
                <input id="tpl-name" data-testid="template-name-input" value={t.name} onChange={(e) => setT({ ...t, name: e.target.value })} placeholder="e.g. Signup form" className="field-input" /></div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="field-label mr-1">Scan with</span>
              {[["cloud", "Cloud browser", Cloud], ["extension", "My browser", Chrome]].map(([id, label, I]) => (
                <button key={id} data-testid={`template-via-${id}`} onClick={() => setT({ ...t, via: id })}
                  className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs ${t.via === id ? "border-cyan-400/60 bg-cyan-400/10 text-cyan-100" : "border-white/10 text-slate-400"}`}><I className="h-3.5 w-3.5" />{label}</button>
              ))}
              <button data-testid="template-discover-btn" disabled={!t.url.trim() || busy} onClick={discover}
                className="ml-auto inline-flex items-center gap-2 rounded-md bg-indigo-500 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-400 disabled:opacity-40">
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <ScanSearch className="h-4 w-4" />} Discover fields
              </button>
            </div>
            {t.via === "extension" && <p className="text-xs text-slate-500">"My browser" opens the page in your Chrome (extension v1.4.0+ with "Allow outside agents" on). Use it for sites that need your login or block cloud browsers.</p>}
          </div>
          {counts && <p data-testid="template-counts" className="font-mono text-xs text-slate-400">{counts.fields} fields · {counts.required} required · {counts.forms} forms · {counts.buttons} buttons · {counts.hidden_inputs} hidden inputs skipped</p>}
          {t.fields.length > 0 && (
            <>
              <FieldTable fields={t.fields} onChange={(fields) => setT({ ...t, fields })} />
              {t.buttons?.length > 0 && <p className="text-xs text-slate-500">Buttons: {t.buttons.map((b) => b.label).join(" · ")}</p>}
              <div className="flex justify-end gap-3">
                <button data-testid="template-export-btn" onClick={exportJson} className="inline-flex items-center gap-2 rounded-md border border-white/10 px-4 py-2 text-sm text-slate-200 hover:border-white/25"><Download className="h-4 w-4" /> Export JSON</button>
                <button data-testid="template-save-btn" onClick={save} className="inline-flex items-center gap-2 rounded-md bg-cyan-500 px-4 py-2 text-sm font-semibold text-[#04111a] hover:bg-cyan-400"><Save className="h-4 w-4" /> {t.id ? "Save changes" : "Save template"}</button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
