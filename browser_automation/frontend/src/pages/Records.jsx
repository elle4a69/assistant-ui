import { useEffect, useState } from "react";
import axios from "axios";
import { toast } from "sonner";
import { Trash2, Eye, X } from "lucide-react";

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

const Detail = ({ c, onClose }) => (
  <div data-testid="record-detail" className="rounded-xl border border-cyan-400/20 bg-[#0F172A] p-6">
    <div className="mb-4 flex items-center justify-between">
      <h3 className="font-display text-lg font-semibold text-slate-50">{c.full_name}</h3>
      <button data-testid="record-detail-close" onClick={onClose} className="text-slate-400 hover:text-white"><X className="h-4 w-4" /></button>
    </div>
    <dl className="grid gap-3 text-sm sm:grid-cols-2">
      {[["Email", c.email], ["Phone", c.phone], ["Company", c.company], ["Industry", c.industry], ["Size", c.company_size], ["Tier", c.tier], ["Modules", c.modules.join(", ")], ["Kickoff", c.kickoff_date], ["Notes", c.notes]].map(([k, v]) => (
        <div key={k}><dt className="field-label">{k}</dt><dd className="mt-1 text-slate-200">{v || "—"}</dd></div>
      ))}
    </dl>
  </div>
);

export default function Records() {
  const [rows, setRows] = useState([]);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(null);
  const load = () => axios.get(`${API}/clients`).then((r) => setRows(r.data));
  useEffect(() => { load(); }, []);

  const remove = async (c) => {
    await axios.delete(`${API}/clients/${c.id}`);
    toast.success(`Deleted ${c.full_name}`);
    if (open?.id === c.id) setOpen(null);
    load();
  };

  const shown = rows.filter((r) => `${r.full_name} ${r.company} ${r.email} ${r.industry}`.toLowerCase().includes(q.toLowerCase()));

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="font-mono text-xs uppercase tracking-[0.25em] text-cyan-400/90">vault · {rows.length} clients</p>
          <h1 className="mt-2 font-display text-4xl font-extrabold tracking-tight text-slate-50">Client Records</h1>
        </div>
        <input data-testid="records-search-input" aria-label="Search clients" placeholder="Search clients…" value={q} onChange={(e) => setQ(e.target.value)} className="field-input w-64" />
      </div>
      {open && <Detail c={open} onClose={() => setOpen(null)} />}
      <div className="overflow-hidden rounded-xl border border-white/[0.07]">
        <table data-testid="records-table" className="w-full text-left text-sm">
          <thead className="bg-white/[0.03] font-mono text-[11px] uppercase tracking-wider text-slate-500">
            <tr><th className="px-4 py-3">Name</th><th className="px-4 py-3">Company</th><th className="px-4 py-3">Industry</th><th className="px-4 py-3">Tier</th><th className="px-4 py-3" /></tr>
          </thead>
          <tbody>
            {shown.length === 0 && <tr><td colSpan={5} data-testid="records-empty" className="px-4 py-10 text-center text-slate-500">No clients yet.</td></tr>}
            {shown.map((c) => (
              <tr key={c.id} data-testid={`record-row-${c.id}`} className="border-t border-white/5 transition-colors hover:bg-white/[0.02]">
                <td className="px-4 py-3"><p className="text-slate-100">{c.full_name}</p><p className="text-xs text-slate-500">{c.email}</p></td>
                <td className="px-4 py-3 text-slate-300">{c.company || "—"}</td>
                <td className="px-4 py-3 text-slate-300">{c.industry || "—"}</td>
                <td className="px-4 py-3"><span className="rounded-full bg-indigo-500/15 px-2.5 py-0.5 text-xs text-indigo-300">{c.tier || "—"}</span></td>
                <td className="px-4 py-3 text-right">
                  <button aria-label={`View ${c.full_name}`} data-testid={`record-view-${c.id}`} onClick={() => setOpen(c)} className="mr-2 text-slate-400 hover:text-cyan-300"><Eye className="h-4 w-4" /></button>
                  <button aria-label={`Delete ${c.full_name}`} data-testid={`record-delete-${c.id}`} onClick={() => remove(c)} className="text-slate-400 hover:text-rose-400"><Trash2 className="h-4 w-4" /></button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
