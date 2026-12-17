import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  Loader2,
  Play,
  Trash2,
  X,
  XCircle,
} from 'lucide-react';
import { useAgent } from './AgentProvider';
import { useVoice } from './VoiceProvider';
import {
  clearRachelDiagEvents,
  formatDiagnosticsMarkdown,
  getRachelDiagEvents,
  runRachelDiagnostics,
  type DiagStatus,
  type RachelDiagCheck,
  type RachelDiagEvent,
  type RachelDiagReport,
} from './diagnostics';

function StatusBadge({ status }: { status: DiagStatus }) {
  if (status === 'PASS') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-black uppercase tracking-wider text-emerald-300">
        <CheckCircle2 className="h-3 w-3" />
        PASS
      </span>
    );
  }
  if (status === 'WARN') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-black uppercase tracking-wider text-amber-200">
        <AlertTriangle className="h-3 w-3" />
        WARN
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-[10px] font-black uppercase tracking-wider text-rose-200">
      <XCircle className="h-3 w-3" />
      FAIL
    </span>
  );
}

export function RachelDiagnosticsModal() {
  const { role } = useAgent();
  const voice = useVoice();
  const [running, setRunning] = useState(false);
  const [liveChecks, setLiveChecks] = useState<RachelDiagCheck[]>([]);
  const [report, setReport] = useState<RachelDiagReport | null>(null);
  const [events, setEvents] = useState<RachelDiagEvent[]>([]);
  const [traceOpen, setTraceOpen] = useState(false);
  const [copied, setCopied] = useState(false);
  const [fallbackMarkdown, setFallbackMarkdown] = useState<string | null>(null);
  const fallbackTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const lastRunNonceRef = useRef<number>(0);

  const executeDiagnostics = useCallback(async () => {
    setRunning(true);
    setLiveChecks([]);
    setReport(null);
    setCopied(false);
    setFallbackMarkdown(null);
    try {
      const result = await runRachelDiagnostics({
        apiBase: voice.apiBase,
        voiceName: voice.voice,
        role,
        voiceState: voice.state,
        wakeEnabled: voice.wakeEnabled,
        wakePhrase: voice.wakePhrase,
        wakeSupported: voice.wakeSupported,
        tourActive: voice.tourActive,
        onProgress: (partial) => {
          setLiveChecks(partial);
          setEvents(getRachelDiagEvents());
        },
      });
      setReport(result);
      setLiveChecks(result.checks);
      setEvents(result.events);
    } finally {
      setRunning(false);
    }
  }, [
    role,
    voice.apiBase,
    voice.voice,
    voice.state,
    voice.wakeEnabled,
    voice.wakePhrase,
    voice.wakeSupported,
    voice.tourActive,
  ]);

  useEffect(() => {
    if (!voice.diagnosticsOpen) {
      return;
    }
    setEvents(getRachelDiagEvents());
    if (voice.diagnosticsAutoRun && voice.diagnosticsRunNonce !== lastRunNonceRef.current) {
      lastRunNonceRef.current = voice.diagnosticsRunNonce;
      void executeDiagnostics();
    }
  }, [
    voice.diagnosticsOpen,
    voice.diagnosticsAutoRun,
    voice.diagnosticsRunNonce,
    executeDiagnostics,
  ]);

  if (!voice.diagnosticsOpen) {
    return null;
  }

  const displayedChecks = report ? report.checks : liveChecks;
  const markdownText = report
    ? formatDiagnosticsMarkdown({ ...report, events })
    : formatDiagnosticsMarkdown({
        startedAt: new Date().toISOString(),
        finishedAt: new Date().toISOString(),
        totalDurationMs: 0,
        summary: {
          pass: displayedChecks.filter((c) => c.status === 'PASS').length,
          warn: displayedChecks.filter((c) => c.status === 'WARN').length,
          fail: displayedChecks.filter((c) => c.status === 'FAIL').length,
        },
        checks: displayedChecks,
        events,
      });

  const handleCopyReport = async () => {
    setCopied(false);
    setFallbackMarkdown(null);
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        await navigator.clipboard.writeText(markdownText);
        setCopied(true);
        window.setTimeout(() => setCopied(false), 2500);
        return;
      }
    } catch {
      // Fall through to selectable textarea fallback in restricted WebViews
    }
    setFallbackMarkdown(markdownText);
    window.setTimeout(() => {
      fallbackTextareaRef.current?.focus();
      fallbackTextareaRef.current?.select();
    }, 50);
  };

  const handleClearTrace = () => {
    clearRachelDiagEvents();
    setEvents([]);
  };

  return (
    <div
      data-agent-ignore="true"
      data-testid="rachel-diagnostics-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="rachel-diagnostics-title"
      className="fixed inset-0 z-[92] flex items-center justify-center bg-slate-950/85 p-3 sm:p-5 backdrop-blur-sm"
    >
      <div className="flex max-h-[90dvh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-slate-700/90 bg-slate-900 text-slate-100 shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between gap-3 border-b border-slate-800 bg-slate-950/80 px-4 py-3.5">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-cyan-500/35 bg-cyan-500/15 text-cyan-300">
              <Activity className="h-4.5 w-4.5" />
            </div>
            <div className="min-w-0">
              <h2 id="rachel-diagnostics-title" className="text-sm font-black tracking-wide text-white">
                Rachel Diagnostic Mode
              </h2>
              <p className="text-[11px] text-slate-400 truncate">
                Live client + server rundown sheet · copy &amp; send to engineering
              </p>
            </div>
          </div>
          <button
            type="button"
            data-testid="rachel-diag-close-btn"
            onClick={voice.closeDiagnostics}
            aria-label="Close Diagnostics"
            className="rounded-lg border border-slate-700 bg-slate-800/80 p-1.5 text-slate-300 hover:bg-slate-700 hover:text-white cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Summary & Action Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/90 px-4 py-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              data-testid="rachel-diag-run-btn"
              disabled={running}
              onClick={() => void executeDiagnostics()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-500 px-3 py-1.5 text-xs font-black text-slate-950 hover:bg-cyan-400 disabled:opacity-50 cursor-pointer"
            >
              {running ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Play className="h-3.5 w-3.5 fill-current" />
              )}
              {running ? 'Running Checks…' : 'Run Diagnostics Now'}
            </button>

            <button
              type="button"
              data-testid="rachel-diag-copy-btn"
              disabled={running}
              onClick={() => void handleCopyReport()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-400/40 bg-indigo-500/20 px-3 py-1.5 text-xs font-bold text-indigo-200 hover:bg-indigo-500/30 disabled:opacity-50 cursor-pointer"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-emerald-300" /> : <Copy className="h-3.5 w-3.5" />}
              {copied ? 'Copied!' : 'Copy Full Report'}
            </button>

            <button
              type="button"
              data-testid="rachel-diag-clear-trace-btn"
              disabled={running}
              onClick={handleClearTrace}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs font-semibold text-slate-300 hover:bg-slate-700 hover:text-white disabled:opacity-50 cursor-pointer"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Clear Trace
            </button>
          </div>

          {report && (
            <div className="flex items-center gap-2 text-[11px] font-bold">
              <span className="text-emerald-300">{report.summary.pass} PASS</span>
              <span className="text-amber-300">{report.summary.warn} WARN</span>
              <span className="text-rose-300">{report.summary.fail} FAIL</span>
              <span className="text-slate-400">· {report.totalDurationMs}ms</span>
            </div>
          )}
        </div>

        {/* Body */}
        <div className="flex-1 space-y-3 overflow-y-auto px-4 py-4">
          {displayedChecks.length === 0 && !running && (
            <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 text-center text-xs text-slate-400">
              Tap <strong className="text-cyan-300">Run Diagnostics Now</strong> to execute all 6 live client &amp; server checks.
            </div>
          )}

          {displayedChecks.map((check) => (
            <div
              key={check.id}
              data-testid={`rachel-diag-check-${check.id}`}
              className="rounded-xl border border-slate-800 bg-slate-950/75 p-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-extrabold text-slate-100">{check.label}</span>
                <div className="flex items-center gap-2">
                  <span className="font-mono text-[10px] text-slate-400">{check.durationMs} ms</span>
                  <StatusBadge status={check.status} />
                </div>
              </div>
              <pre className="mt-2 whitespace-pre-wrap break-words rounded-lg bg-black/40 p-2.5 font-mono text-[11px] leading-relaxed text-slate-300">
                {check.detail}
              </pre>
            </div>
          ))}

          {running && (
            <div className="flex items-center gap-2 rounded-xl border border-cyan-500/30 bg-cyan-500/10 px-3 py-2.5 text-xs font-semibold text-cyan-200">
              <Loader2 className="h-4 w-4 animate-spin" />
              Running check {Math.min(displayedChecks.length + 1, 6)} of 6…
            </div>
          )}

          {/* Clipboard Fallback Textarea (for restricted WebViews) */}
          {fallbackMarkdown && (
            <div className="rounded-xl border border-amber-500/40 bg-amber-950/25 p-3">
              <p className="mb-1.5 text-[11px] font-bold text-amber-200">
                Clipboard API unavailable in this browser — select &amp; copy the report below:
              </p>
              <textarea
                ref={fallbackTextareaRef}
                readOnly
                value={fallbackMarkdown}
                rows={7}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 p-2 font-mono text-[11px] text-slate-200 outline-none"
              />
            </div>
          )}

          {/* Collapsible Recent Live Event Trace */}
          <div className="rounded-xl border border-slate-800 bg-slate-950/60">
            <button
              type="button"
              data-testid="rachel-diag-trace-toggle"
              onClick={() => setTraceOpen((prev) => !prev)}
              className="flex w-full items-center justify-between px-3 py-2.5 text-left text-xs font-bold text-slate-200 hover:bg-slate-800/50 cursor-pointer"
            >
              <span className="inline-flex items-center gap-1.5">
                {traceOpen ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                Recent Live Event Trace (last {events.length} / 40 events)
              </span>
              <span className="font-mono text-[10px] text-slate-400">
                {traceOpen ? 'Hide' : 'Show'}
              </span>
            </button>
            {traceOpen && (
              <div className="border-t border-slate-800 p-3">
                {events.length === 0 ? (
                  <p className="text-[11px] text-slate-400">No Rachel events recorded yet.</p>
                ) : (
                  <div className="max-h-56 space-y-1 overflow-y-auto font-mono text-[10px] leading-relaxed">
                    {events.map((ev, idx) => (
                      <div key={`${ev.ts}-${ev.kind}-${idx}`} className="text-slate-300">
                        <span className="text-slate-500">{ev.ts.slice(11, 23)}</span>{' '}
                        <span className="font-bold text-cyan-300">[{ev.kind}]</span>
                        {ev.detail ? <span className="text-slate-200"> {ev.detail}</span> : null}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
