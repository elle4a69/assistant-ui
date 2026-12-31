import { useEffect, useState } from 'react';
import { RefreshCw, Rocket, TicketCheck, X } from 'lucide-react';
import {
  approveSupportTicketDeployment,
  getSupportTicket,
  getSupportTickets,
  type SupportTicket,
  type SupportTicketDetail,
} from './api';

function displayValue(value: string | null | undefined, fallback = 'Not recorded'): string {
  return value?.trim() || fallback;
}

function displayDate(value: string | null | undefined): string {
  if (!value) return 'Not recorded';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? 'Not recorded' : date.toLocaleString();
}

export default function SupportTicketsPanel() {
  const [tickets, setTickets] = useState<SupportTicket[]>([]);
  const [selected, setSelected] = useState<SupportTicketDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadTickets = async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await getSupportTickets();
      setTickets(result.tickets);
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not load support tickets.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { void loadTickets(); }, []);

  const openTicket = async (ticket: SupportTicket) => {
    setDetailLoading(true);
    setError(null);
    try {
      const result = await getSupportTicket(ticket.id);
      setSelected(result.ticket);
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not load the ticket details.');
    } finally {
      setDetailLoading(false);
    }
  };

  const approveDeployment = async () => {
    if (!selected?.deploymentActionId) return;
    if (!window.confirm(`Deploy the verified change for “${selected.title}” to production?`)) return;
    setError(null);
    try {
      await approveSupportTicketDeployment(selected.id);
      const result = await getSupportTicket(selected.id);
      setSelected(result.ticket);
      await loadTickets();
    } catch (requestError) {
      setError(requestError instanceof Error ? requestError.message : 'Could not approve the deployment.');
    }
  };

  return (
    <section className="overflow-hidden rounded-2xl border border-slate-800 bg-slate-900" aria-labelledby="support-tickets-title" data-testid="support-tickets-panel">
      <div className="flex items-center justify-between gap-3 border-b border-slate-800 px-4 py-3">
        <div>
          <h2 id="support-tickets-title" className="flex items-center gap-2 text-xs font-black">
            <TicketCheck className="h-4 w-4 text-indigo-300" /> Tickets
          </h2>
          <p className="mt-1 text-[10px] text-slate-500">Recorded assistant handoffs and their current status.</p>
        </div>
        <button type="button" onClick={() => void loadTickets()} disabled={loading} aria-label="Refresh tickets" className="rounded-lg p-2 text-slate-400 hover:bg-slate-800 hover:text-white disabled:opacity-50">
          <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
        </button>
      </div>

      {error && <div className="border-b border-rose-500/30 bg-rose-500/10 px-4 py-2 text-[11px] text-rose-200" role="alert">{error}</div>}
      <div className="max-h-72 overflow-y-auto p-3">
        {!loading && tickets.length === 0 && <p className="p-4 text-center text-xs text-slate-500">No support tickets recorded.</p>}
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {tickets.map((ticket) => (
            <button
              key={ticket.id}
              type="button"
              onClick={() => void openTicket(ticket)}
              disabled={detailLoading}
              data-testid={`support-ticket-${ticket.id}`}
              className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 text-left transition hover:border-indigo-500/60 disabled:opacity-60"
            >
              <span className="text-[9px] font-black uppercase tracking-wide text-indigo-300">{displayValue(ticket.status).replace(/_/g, ' ')}</span>
              <p className="mt-1 truncate text-xs font-bold text-slate-200">{displayValue(ticket.title)}</p>
              <p className="mt-1 truncate text-[10px] text-slate-500">{displayValue(ticket.affectedArea)}</p>
              <p className="mt-2 text-[9px] text-slate-600">Updated {displayDate(ticket.updatedAt)}</p>
            </button>
          ))}
        </div>
      </div>

      {selected && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 p-3" role="dialog" aria-modal="true" aria-labelledby="ticket-detail-title" data-testid="support-ticket-detail">
          <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl">
            <div className="sticky top-0 flex items-start justify-between gap-3 border-b border-slate-800 bg-slate-900 px-4 py-3">
              <div>
                <p className="text-[9px] font-black uppercase tracking-wider text-indigo-300">{displayValue(selected.category).replace(/_/g, ' ')} · {displayValue(selected.status).replace(/_/g, ' ')}</p>
                <h3 id="ticket-detail-title" className="mt-1 text-base font-black text-white">{displayValue(selected.title)}</h3>
              </div>
              <button type="button" onClick={() => setSelected(null)} aria-label="Close ticket details" className="rounded-lg p-2 text-slate-400 hover:bg-slate-800 hover:text-white"><X className="h-4 w-4" /></button>
            </div>
            <dl className="grid gap-4 p-4 text-xs sm:grid-cols-2">
              {[
                ['Observed behavior', selected.observedBehavior],
                ['Desired outcome', selected.desiredOutcome],
                ['User impact', selected.userImpact],
                ['Evidence', selected.evidence, 'No evidence supplied'],
                ['Affected area', selected.affectedArea],
                ['Source', selected.source],
                ['Ticket reference', selected.id],
                ['Coding task', selected.codingTaskId],
                ['Deployment action', selected.deploymentActionId],
                ['Deployment state', selected.deploymentState],
                ['Resolution', selected.resolutionSummary, 'No resolution recorded'],
                ['Created', displayDate(selected.createdAt)],
                ['Last updated', displayDate(selected.updatedAt)],
              ].map(([label, value, fallback]) => (
                <div key={label} className="rounded-xl border border-slate-800 bg-slate-950/50 p-3">
                  <dt className="text-[9px] font-black uppercase tracking-wider text-slate-500">{label}</dt>
                  <dd className="mt-1 whitespace-pre-wrap leading-relaxed text-slate-200">{displayValue(value, fallback || undefined)}</dd>
                </div>
              ))}
            </dl>
            {selected.status === 'awaiting_deployment' && selected.deploymentActionId && (
              <div className="border-t border-slate-800 p-4">
                <button type="button" onClick={() => void approveDeployment()} className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-3 py-2 text-xs font-black text-white hover:bg-emerald-500">
                  <Rocket className="h-4 w-4" /> Approve deployment
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
