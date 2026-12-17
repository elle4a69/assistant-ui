import { Play, Pencil, Trash2, Cookie, Chrome } from "lucide-react";

export const AutomationList = ({ items, onRun, onRunExt, onEdit, onDelete, activeId }) => (
  <div data-testid="automation-list" className="space-y-2">
    <p className="field-label">Saved automations</p>
    {items.length === 0 && <p data-testid="automation-list-empty" className="text-sm text-slate-500">None yet. Save one to run it with a single click.</p>}
    {items.map((a) => (
      <div key={a.id} data-testid={`automation-item-${a.id}`}
        className={`rounded-lg border p-3 transition-colors ${activeId === a.id ? "border-cyan-400/50 bg-cyan-400/5" : "border-white/[0.07] hover:border-white/20"}`}>
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium text-slate-100">{a.name}</p>
            <p className="truncate font-mono text-[10px] text-slate-500">{a.start_url}</p>
          </div>
          {a.cookie_count > 0 && <Cookie title={`${a.cookie_count} cookies`} className="h-3.5 w-3.5 shrink-0 text-amber-300" />}
        </div>
        <p className="mt-1 line-clamp-2 text-xs text-slate-400">{a.task}</p>
        <div className="mt-2 flex gap-1">
          <button data-testid={`automation-run-${a.id}`} onClick={() => onRun(a)} className="inline-flex items-center gap-1 rounded bg-indigo-500/90 px-2.5 py-1 text-xs text-white hover:bg-indigo-400">
            <Play className="h-3 w-3" /> Cloud
          </button>
          {onRunExt && (
            <button data-testid={`automation-run-ext-${a.id}`} onClick={() => onRunExt(a)} className="inline-flex items-center gap-1 rounded border border-indigo-400/40 px-2.5 py-1 text-xs text-indigo-200 hover:bg-indigo-500/10">
              <Chrome className="h-3 w-3" /> Browser
            </button>
          )}
          <button aria-label="Edit" data-testid={`automation-edit-${a.id}`} onClick={() => onEdit(a)} className="agent-icon-btn"><Pencil className="h-3.5 w-3.5" /></button>
          <button aria-label="Delete" data-testid={`automation-delete-${a.id}`} onClick={() => onDelete(a)} className="agent-icon-btn hover:text-rose-400"><Trash2 className="h-3.5 w-3.5" /></button>
        </div>
      </div>
    ))}
  </div>
);
