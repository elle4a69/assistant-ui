import { Trash2 } from "lucide-react";

const cell = "px-2 py-1.5 align-top";
const input = "w-full rounded border border-white/10 bg-black/30 px-2 py-1 text-xs text-slate-100 outline-none focus:border-indigo-400/60";

export const FieldTable = ({ fields, onChange }) => {
  const set = (i, patch) => onChange(fields.map((f, j) => (j === i ? { ...f, ...patch } : f)));
  return (
    <div data-testid="template-fields" className="max-h-[480px] overflow-auto rounded-xl border border-white/[0.07]">
      <table className="w-full text-left text-xs">
        <thead className="sticky top-0 z-10 bg-[#0F172A] font-mono text-[10px] uppercase text-slate-500">
          <tr><th className={cell}>Use</th><th className={cell}>Label</th><th className={cell}>Key</th><th className={cell}>Type</th><th className={cell}>Options / rules</th><th className={cell}>Default value</th><th className={cell} /></tr>
        </thead>
        <tbody>
          {fields.map((f, i) => (
            <tr key={`${f.selector}-${i}`} data-testid={`template-field-${i}`} className={`border-t border-white/5 ${f.include === false ? "opacity-40" : ""}`}>
              <td className={cell}><input type="checkbox" data-testid={`template-field-include-${i}`} checked={f.include !== false} onChange={(e) => set(i, { include: e.target.checked })} /></td>
              <td className={cell}>
                <input aria-label="Label" data-testid={`template-field-label-${i}`} value={f.label || ""} onChange={(e) => set(i, { label: e.target.value })} className={input} />
                <p className="mt-1 truncate font-mono text-[10px] text-slate-600" title={f.selector}>{f.section ? `${f.section} · ` : ""}{f.selector}</p>
              </td>
              <td className={cell}><input aria-label="Key" data-testid={`template-field-key-${i}`} value={f.key || ""} onChange={(e) => set(i, { key: e.target.value })} className={`${input} font-mono`} /></td>
              <td className={cell}><span className="rounded bg-indigo-500/15 px-1.5 py-0.5 font-mono text-[10px] text-indigo-200">{f.type}</span>{f.required && <span className="ml-1 text-pink-400">*</span>}</td>
              <td className={`${cell} max-w-[220px] text-slate-400`}>
                {f.options?.length ? <span title={f.options.map((o) => o.label).join(", ")}>{f.options.length} options: {f.options.slice(0, 3).map((o) => o.label).join(", ")}{f.options.length > 3 ? "…" : ""}</span> : null}
                {["pattern", "min", "max", "maxlength"].filter((k) => f[k]).map((k) => <span key={k} className="mr-1 font-mono text-[10px]">{k}={f[k]}</span>)}
                {f.note && <p className="text-[10px] text-amber-300/80">{f.note}</p>}
              </td>
              <td className={cell}><input aria-label="Default value" data-testid={`template-field-default-${i}`} value={typeof f.default === "string" ? f.default : JSON.stringify(f.default ?? "")} onChange={(e) => set(i, { default: e.target.value })} className={input} /></td>
              <td className={cell}><button aria-label="Remove field" data-testid={`template-field-remove-${i}`} onClick={() => onChange(fields.filter((_, j) => j !== i))} className="text-slate-500 hover:text-rose-400"><Trash2 className="h-3.5 w-3.5" /></button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};
