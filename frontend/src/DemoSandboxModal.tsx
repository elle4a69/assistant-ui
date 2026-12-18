import { useCallback, useEffect, useState } from 'react';
import {
  AlertCircle,
  AlarmClock,
  CalendarPlus,
  CheckCircle2,
  FlaskConical,
  HelpCircle,
  Loader2,
  RefreshCw,
  Trash2,
  UserCheck,
  Users,
  X,
} from 'lucide-react';
import {
  getDemoSandboxStatus,
  runDemoSandboxAction,
  type DemoSandboxAction,
  type DemoSandboxStatus,
} from './api';

interface DemoSandboxModalProps {
  mode?: 'modal' | 'inline';
  open?: boolean;
  onClose?: () => void;
  onActionComplete?: (action: DemoSandboxAction) => void;
}

interface DemoActionDef {
  action: DemoSandboxAction;
  label: string;
  description: string;
  icon: typeof CalendarPlus;
  variant: 'primary' | 'danger';
}

const DEMO_ACTIONS: DemoActionDef[] = [
  {
    action: 'simulate_booking',
    label: 'Simulate Client Booking',
    description: 'Adds [DEMO] Sam (1 hr, $300) and fires New Booking chime.',
    icon: CalendarPlus,
    variant: 'primary',
  },
  {
    action: 'simulate_arrival',
    label: 'Simulate Client Arrival',
    description: 'Checks [DEMO] Sam in with client message → green ARRIVED & Daily Tally.',
    icon: UserCheck,
    variant: 'primary',
  },
  {
    action: 'simulate_overlap_arrival',
    label: 'Simulate Overlapping Arrival',
    description: 'Marks Sam in-room and checks in [DEMO] Liam as Waiting (Deferred).',
    icon: Users,
    variant: 'primary',
  },
  {
    action: 'simulate_question',
    label: 'Simulate Question',
    description: 'Adds a [DEMO] parking question on the Questions tab + 2 gentle beeps.',
    icon: HelpCircle,
    variant: 'primary',
  },
  {
    action: 'simulate_end_of_booking',
    label: 'Simulate End of Booking',
    description: 'Fires the 5-minute End of Booking warning for [DEMO] Sam.',
    icon: AlarmClock,
    variant: 'primary',
  },
  {
    action: 'reset_demo',
    label: 'Reset / Clear All Demo Data',
    description: 'Wipes all [DEMO] bookings, arrivals, and questions cleanly in 1 tap.',
    icon: Trash2,
    variant: 'danger',
  },
];

export default function DemoSandboxModal({
  mode = 'modal',
  open = true,
  onClose,
  onActionComplete,
}: DemoSandboxModalProps) {
  const [status, setStatus] = useState<DemoSandboxStatus | null>(null);
  const [loadingStatus, setLoadingStatus] = useState(false);
  const [runningAction, setRunningAction] = useState<DemoSandboxAction | null>(null);
  const [feedback, setFeedback] = useState<{ kind: 'success' | 'error'; text: string } | null>(null);

  const isDark = mode === 'modal';

  const loadStatus = useCallback(async () => {
    setLoadingStatus(true);
    try {
      const data = await getDemoSandboxStatus();
      setStatus(data);
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Failed to load demo sandbox status.',
      });
    } finally {
      setLoadingStatus(false);
    }
  }, []);

  useEffect(() => {
    if (mode === 'inline' || open) {
      void loadStatus();
    }
  }, [mode, open, loadStatus]);

  useEffect(() => {
    if (mode !== 'modal' || !open || !onClose) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [mode, open, onClose]);

  const handleRun = async (action: DemoSandboxAction) => {
    setRunningAction(action);
    setFeedback(null);
    try {
      const res = await runDemoSandboxAction(action);
      setStatus(res.status);
      setFeedback({ kind: 'success', text: res.summary || 'Demo action completed.' });
      onActionComplete?.(action);
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Demo action failed.',
      });
    } finally {
      setRunningAction(null);
    }
  };

  if (mode === 'modal' && !open) {
    return null;
  }

  const bookingsCount = status?.counts.bookings ?? 0;
  const arrivalsCount = status?.counts.arrivalSessions ?? 0;
  const questionsCount = status?.counts.pendingQuestions ?? 0;
  const hasActiveDemo = Boolean(status?.activeDemo);

  const body = (
    <div className="flex flex-col gap-3">
      {/* Header & Status Pill */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <div
            className={`flex h-7 w-7 items-center justify-center rounded-lg border shrink-0 ${
              isDark
                ? 'border-violet-400/35 bg-violet-500/15 text-violet-300'
                : 'border-violet-200 bg-violet-50 text-violet-700'
            }`}
          >
            <FlaskConical className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <h3 className={`text-xs font-bold ${isDark ? 'text-white' : 'text-slate-800'}`}>
              Programmable Demo Sandbox
            </h3>
            <p className={`text-[10px] ${isDark ? 'text-slate-400' : 'text-slate-500'}`}>
              Local-only [DEMO] actions — zero real SMS, zero Google Calendar, zero learned-knowledge writes.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          <span
            data-testid="demo-sandbox-status-pill"
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[10px] font-bold ${
              hasActiveDemo
                ? isDark
                  ? 'border-emerald-400/35 bg-emerald-500/15 text-emerald-200'
                  : 'border-emerald-200 bg-emerald-50 text-emerald-700'
                : isDark
                  ? 'border-slate-700 bg-slate-800/80 text-slate-300'
                  : 'border-slate-200 bg-white text-slate-600'
            }`}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                hasActiveDemo ? 'bg-emerald-400' : 'bg-slate-400'
              }`}
            />
            <span>
              Bookings: {bookingsCount} · Arrivals: {arrivalsCount} · Questions: {questionsCount}
            </span>
          </span>
          <button
            type="button"
            onClick={() => void loadStatus()}
            disabled={loadingStatus || runningAction !== null}
            title="Refresh demo status"
            className={`rounded-lg border p-1.5 transition-colors cursor-pointer disabled:opacity-50 ${
              isDark
                ? 'border-slate-700 bg-slate-800/80 text-slate-300 hover:bg-slate-700'
                : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-100'
            }`}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loadingStatus ? 'animate-spin' : ''}`} />
          </button>
          {mode === 'modal' && onClose && (
            <button
              type="button"
              data-testid="demo-sandbox-close-btn"
              onClick={onClose}
              aria-label="Close Demo Controls"
              className="rounded-lg border border-slate-700 bg-slate-800/80 p-1.5 text-slate-300 hover:bg-slate-700 cursor-pointer"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Feedback Banner */}
      {feedback && (
        <div
          data-testid="demo-sandbox-feedback"
          className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-[11px] font-medium ${
            feedback.kind === 'success'
              ? isDark
                ? 'border-emerald-500/35 bg-emerald-950/50 text-emerald-200'
                : 'border-emerald-200 bg-emerald-50 text-emerald-800'
              : isDark
                ? 'border-rose-500/35 bg-rose-950/50 text-rose-200'
                : 'border-rose-200 bg-rose-50 text-rose-800'
          }`}
        >
          {feedback.kind === 'success' ? (
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
          ) : (
            <AlertCircle className="h-3.5 w-3.5 shrink-0" />
          )}
          <span className="min-w-0 break-words">{feedback.text}</span>
        </div>
      )}

      {/* 6 Crisp 1-Tap Action Buttons */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        {DEMO_ACTIONS.map((item) => {
          const Icon = item.icon;
          const isBusy = runningAction === item.action;
          const isDanger = item.variant === 'danger';
          return (
            <button
              key={item.action}
              type="button"
              data-testid={`demo-sandbox-btn-${item.action}`}
              disabled={runningAction !== null}
              onClick={() => void handleRun(item.action)}
              className={`flex items-start gap-2.5 rounded-xl border p-3 text-left transition-colors cursor-pointer disabled:opacity-50 ${
                isDanger
                  ? isDark
                    ? 'border-rose-500/45 bg-rose-950/30 hover:bg-rose-950/60 text-rose-200'
                    : 'border-rose-300 bg-white hover:bg-rose-50 text-rose-700'
                  : isDark
                    ? 'border-slate-700/80 bg-slate-800/70 hover:border-violet-400/50 hover:bg-slate-800 text-slate-100'
                    : 'border-slate-200 bg-white hover:border-violet-300 hover:bg-violet-50/40 text-slate-800'
              }`}
            >
              <div
                className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border ${
                  isDanger
                    ? isDark
                      ? 'border-rose-500/40 bg-rose-500/15 text-rose-300'
                      : 'border-rose-200 bg-rose-50 text-rose-600'
                    : isDark
                      ? 'border-violet-400/30 bg-violet-500/15 text-violet-300'
                      : 'border-violet-200 bg-violet-50 text-violet-700'
                }`}
              >
                {isBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Icon className="h-3.5 w-3.5" />}
              </div>
              <div className="min-w-0 flex-1">
                <div className="text-xs font-bold leading-snug">{item.label}</div>
                <div
                  className={`mt-0.5 text-[10px] leading-relaxed ${
                    isDanger
                      ? isDark
                        ? 'text-rose-200/80'
                        : 'text-rose-600/90'
                      : isDark
                        ? 'text-slate-400'
                        : 'text-slate-500'
                  }`}
                >
                  {item.description}
                </div>
              </div>
            </button>
          );
        })}
      </div>
    </div>
  );

  if (mode === 'inline') {
    return (
      <div
        data-testid="settings-demo-sandbox-panel"
        className="rounded-xl border border-slate-200 bg-slate-50 p-4"
      >
        {body}
      </div>
    );
  }

  return (
    <div
      data-testid="demo-sandbox-modal-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose?.();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-xs"
    >
      <div
        data-testid="demo-sandbox-modal"
        className="w-full max-w-2xl rounded-2xl border border-slate-700/90 bg-slate-900 p-4 shadow-2xl"
      >
        {body}
      </div>
    </div>
  );
}
