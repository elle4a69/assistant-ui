import { FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  BellRing,
  Bot,
  CalendarClock,
  CheckCircle2,
  Loader2,
  MessageSquare,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import {
  acknowledgeAppointmentAssistantAlerts,
  deleteForwardedInformationRequest,
  getAppointmentAssistantThread,
  getPendingInformationRequests,
  redactPhoneText,
  respondToForwardedInformationRequest,
  runAppointmentCaseAction,
  sendAppointmentAssistantMessage,
  type AppointmentAssistantActionOption,
  type AppointmentAssistantAlert,
  type AppointmentAssistantMessage,
  type AppointmentCaseActionType,
  type AppointmentWorkflowSettings,
  type PendingInformationRequest,
} from './api';

const BUSINESS_TIME_ZONE = 'Australia/Hobart';

function formatHobartDateTime(value: string | null | undefined): string {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
}

function formatHobartTime(value: string | null | undefined): string {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleTimeString('en-AU', {
    timeZone: BUSINESS_TIME_ZONE,
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
}

export interface AppointmentAssistantViewProps {
  role?: 'admin' | 'user';
}

export default function AppointmentAssistantView({ role = 'admin' }: AppointmentAssistantViewProps) {
  const isUser = role === 'user';
  const safeText = useCallback(
    (value: string | null | undefined): string => {
      const raw = String(value ?? '');
      return isUser ? redactPhoneText(raw) : raw;
    },
    [isUser],
  );

  const [activeTab, setActiveTab] = useState<'chat' | 'questions'>('chat');
  const [messages, setMessages] = useState<AppointmentAssistantMessage[]>([]);
  const [activeAlerts, setActiveAlerts] = useState<AppointmentAssistantAlert[]>([]);
  const [settings, setSettings] = useState<AppointmentWorkflowSettings | null>(null);
  const [pendingInfoRequests, setPendingInfoRequests] = useState<PendingInformationRequest[]>([]);
  const [infoAnswers, setInfoAnswers] = useState<Record<string, string>>({});
  const [submittingInfoId, setSubmittingInfoId] = useState<string | null>(null);
  const [deletingInfoId, setDeletingInfoId] = useState<string | null>(null);
  const [infoNotice, setInfoNotice] = useState<string | null>(null);
  const isUserAiDisabled = role === 'user' && settings?.userAssistantAiEnabled === false;

  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [runningActionKey, setRunningActionKey] = useState<string | null>(null);
  const [ackingAlerts, setAckingAlerts] = useState(false);

  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const prevMessageCountRef = useRef(0);

  const loadThread = useCallback(async (isInitial = false) => {
    if (isInitial) {
      setLoading(true);
    } else {
      setRefreshing(true);
    }
    try {
      const [data, infoData] = await Promise.all([
        getAppointmentAssistantThread(100),
        getPendingInformationRequests(),
      ]);
      setMessages(Array.isArray(data.messages) ? data.messages : []);
      setActiveAlerts(Array.isArray(data.activeAlerts) ? data.activeAlerts : []);
      setSettings(data.settings ?? null);
      setPendingInfoRequests(Array.isArray(infoData.items) ? infoData.items : []);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load Appointment Assistant.');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void loadThread(true);
  }, [loadThread]);

  // 8s polling while visible + immediate refresh on SSE and visibility regain
  useEffect(() => {
    const refreshIfVisible = () => {
      if (document.visibilityState === 'visible') {
        void loadThread(false);
      }
    };
    const intervalId = window.setInterval(refreshIfVisible, 8000);
    const handleSse = () => {
      void loadThread(false);
    };
    document.addEventListener('visibilitychange', refreshIfVisible);
    window.addEventListener('user-native-sse', handleSse);
    window.addEventListener('employee-native-sse', handleSse);
    return () => {
      window.clearInterval(intervalId);
      document.removeEventListener('visibilitychange', refreshIfVisible);
      window.removeEventListener('user-native-sse', handleSse);
      window.removeEventListener('employee-native-sse', handleSse);
    };
  }, [loadThread]);

  useEffect(() => {
    if (messages.length > prevMessageCountRef.current) {
      messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
    prevMessageCountRef.current = messages.length;
  }, [messages.length]);

  const handleSend = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = draft.trim();
    if (!trimmed || sending || isUserAiDisabled) return;
    setSending(true);
    setError(null);
    try {
      const response = await sendAppointmentAssistantMessage(trimmed, null);
      setDraft('');
      setMessages((current) => {
        const next = [...current];
        if (response.userMessage && !next.some((item) => item.id === response.userMessage.id)) {
          next.push(response.userMessage);
        }
        if (response.assistantMessage && !next.some((item) => item.id === response.assistantMessage.id)) {
          next.push(response.assistantMessage);
        }
        return next;
      });
      if (Array.isArray(response.activeAlerts)) {
        setActiveAlerts(response.activeAlerts);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to send message to Appointment Assistant.');
    } finally {
      setSending(false);
    }
  };

  const handleCaseAction = async (
    caseId: string,
    action: AppointmentCaseActionType,
    proposedStartTime?: string | null,
  ) => {
    const key = `${caseId}:${action}`;
    if (runningActionKey || (isUserAiDisabled && action === 'send_followup')) return;
    setRunningActionKey(key);
    setError(null);
    try {
      const response = await runAppointmentCaseAction(caseId, {
        action,
        proposedStartTime: proposedStartTime ?? null,
      });
      if (response.assistantMessage) {
        setMessages((current) =>
          current.some((item) => item.id === response.assistantMessage.id)
            ? current
            : [...current, response.assistantMessage],
        );
      }
      await loadThread(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to execute case action.');
    } finally {
      setRunningActionKey(null);
    }
  };

  const handleAckAllAlerts = async () => {
    if (ackingAlerts || activeAlerts.length === 0) return;
    setAckingAlerts(true);
    setError(null);
    try {
      await acknowledgeAppointmentAssistantAlerts({ ackAll: true });
      setActiveAlerts([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to acknowledge alerts.');
    } finally {
      setAckingAlerts(false);
    }
  };

  const handleSubmitInfoRequest = async (requestEventId: string) => {
    const answer = (infoAnswers[requestEventId] ?? '').trim();
    if (!answer || submittingInfoId) return;
    setSubmittingInfoId(requestEventId);
    setError(null);
    setInfoNotice(null);
    try {
      const result = await respondToForwardedInformationRequest(requestEventId, answer);
      setInfoAnswers((prev) => {
        const next = { ...prev };
        delete next[requestEventId];
        return next;
      });
      if (result.status === 'saved_only' || (result.replySent === false && result.knowledgeSaved === true)) {
        setInfoNotice(
          typeof result.message === 'string' && result.message.trim()
            ? result.message
            : 'Saved to learned knowledge for next time (skipped sending SMS because the conversation already moved on).',
        );
      } else if (result.replySent === false) {
        setInfoNotice('Saved to learned knowledge. Reply was saved for follow-up.');
      } else {
        setInfoNotice('Answer saved to learned knowledge and reply sent to the client.');
      }
      await loadThread(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save your answer.');
    } finally {
      setSubmittingInfoId(null);
    }
  };

  const handleDeleteInfoRequest = async (requestEventId: string) => {
    if (role !== 'admin' || deletingInfoId || submittingInfoId) return;
    setDeletingInfoId(requestEventId);
    setError(null);
    setInfoNotice(null);
    try {
      await deleteForwardedInformationRequest(requestEventId);
      setPendingInfoRequests((prev) => prev.filter((item) => item.requestEventId !== requestEventId));
      setInfoAnswers((prev) => {
        const next = { ...prev };
        delete next[requestEventId];
        return next;
      });
      setInfoNotice('Question deleted.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not delete question.');
    } finally {
      setDeletingInfoId(null);
    }
  };

  const renderMessageActionButton = (
    option: AppointmentAssistantActionOption,
    msg: AppointmentAssistantMessage,
    idx: number,
  ) => {
    const targetCaseId = option.caseId || msg.caseId;
    if (!targetCaseId) return null;
    const key = `${targetCaseId}:${option.action}`;
    const busy = runningActionKey === key;
    const aiBlocked = isUserAiDisabled && option.action === 'send_followup';
    const styleClass =
      option.style === 'danger'
        ? 'border-rose-500/40 bg-rose-500/15 text-rose-200 hover:bg-rose-500/25'
        : option.style === 'primary'
          ? 'border-amber-400/50 bg-amber-500/20 text-amber-200 hover:bg-amber-500/30'
          : 'border-slate-700 bg-slate-800 text-slate-200 hover:bg-slate-700';

    return (
      <button
        key={`${msg.id}-action-${idx}-${option.action}`}
        type="button"
        disabled={Boolean(runningActionKey) || aiBlocked}
        title={aiBlocked ? 'Assistant AI responses are turned off by Admin' : undefined}
        onClick={() => void handleCaseAction(targetCaseId, option.action, option.proposedStartTime)}
        className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] font-bold transition-colors disabled:opacity-50 cursor-pointer ${styleClass}`}
      >
        {busy && <Loader2 className="h-3 w-3 animate-spin" />}
        {option.label}
      </button>
    );
  };

  return (
    <div
      data-testid="appointment-assistant-view"
      className="flex min-h-0 flex-1 flex-col bg-slate-950 text-slate-100"
    >
      {/* Top Status Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800/90 bg-slate-900/90 px-4 py-3 shrink-0">
        <div className="flex items-center gap-3 min-w-0">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-amber-500/30 bg-gradient-to-br from-amber-500/20 to-indigo-600/20 text-amber-300">
            <Sparkles className="h-4.5 w-4.5" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h1 className="text-sm font-black tracking-wide text-white">Appointment Assistant</h1>
              {settings && (
                <span
                  data-testid="assistant-workflow-status-pill"
                  className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider ${
                    settings.appointmentWorkflowEnabled
                      ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                      : 'border-slate-700 bg-slate-800 text-slate-400'
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      settings.appointmentWorkflowEnabled ? 'bg-emerald-400 animate-pulse' : 'bg-slate-500'
                    }`}
                  />
                  {settings.appointmentWorkflowEnabled ? 'Autonomous Active' : 'Paused'}
                </span>
              )}
              {isUserAiDisabled && (
                <span
                  data-testid="user-assistant-ai-off-badge"
                  className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider text-amber-200"
                >
                  <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />
                  AI Off
                </span>
              )}
              {activeAlerts.length > 0 && (
                <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/20 px-2 py-0.5 text-[10px] font-extrabold text-amber-200">
                  <BellRing className="h-3 w-3" />
                  {activeAlerts.length} Alert{activeAlerts.length === 1 ? '' : 's'}
                </span>
              )}
            </div>
            <p className="text-[11px] text-slate-400 truncate">
              Monitors late arrivals, coordinates client follow-ups &amp; reschedules, and answers booking enquiries.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0 flex-wrap">
          {/* 2-Tab Switcher: Chat | Questions */}
          <div
            role="tablist"
            aria-label="Assistant sections"
            className="inline-flex items-center rounded-xl border border-slate-700/80 bg-slate-950/90 p-0.5"
          >
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'chat'}
              data-testid="assistant-tab-chat"
              onClick={() => setActiveTab('chat')}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[11px] font-bold transition-colors cursor-pointer ${
                activeTab === 'chat'
                  ? 'bg-amber-500 text-slate-950 shadow-sm'
                  : 'text-slate-300 hover:text-white'
              }`}
            >
              <MessageSquare className="h-3.5 w-3.5" />
              Chat
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === 'questions'}
              data-testid="assistant-tab-questions"
              onClick={() => setActiveTab('questions')}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[11px] font-bold transition-colors cursor-pointer ${
                activeTab === 'questions'
                  ? 'bg-amber-500 text-slate-950 shadow-sm'
                  : 'text-slate-300 hover:text-white'
              }`}
            >
              <BellRing className="h-3.5 w-3.5" />
              Questions
              {pendingInfoRequests.length > 0 && (
                <span
                  data-testid="assistant-tab-questions-badge"
                  className={`inline-flex items-center justify-center rounded-full px-1.5 py-0.2 text-[10px] font-black leading-tight ${
                    activeTab === 'questions'
                      ? 'bg-slate-950 text-amber-300'
                      : 'bg-amber-500/25 text-amber-200 border border-amber-400/40'
                  }`}
                >
                  {pendingInfoRequests.length}
                </span>
              )}
            </button>
          </div>

          {activeAlerts.length > 0 && (
            <button
              type="button"
              onClick={() => void handleAckAllAlerts()}
              disabled={ackingAlerts}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-1.5 text-[11px] font-bold text-amber-200 hover:bg-amber-500/25 disabled:opacity-50 cursor-pointer"
            >
              {ackingAlerts ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckCircle2 className="h-3.5 w-3.5" />}
              Acknowledge Alerts
            </button>
          )}
          <button
            type="button"
            onClick={() => void loadThread(false)}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/80 px-3 py-1.5 text-[11px] font-bold text-slate-200 hover:bg-slate-800 disabled:opacity-50 cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* Inline Error Banner (Fail-Closed Visibility) */}
      {error && (
        <div
          role="alert"
          data-testid="appointment-assistant-error"
          className="mx-4 mt-3 flex items-center justify-between gap-2 rounded-xl border border-rose-500/40 bg-rose-950/60 px-3.5 py-2.5 text-xs font-semibold text-rose-200 shrink-0"
        >
          <div className="flex items-center gap-2 min-w-0">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
            <span className="truncate">{error}</span>
          </div>
          <button
            type="button"
            onClick={() => setError(null)}
            className="rounded p-1 text-rose-300 hover:bg-rose-900/60 cursor-pointer"
            aria-label="Dismiss error"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Inline Notice Banner */}
      {infoNotice && (
        <div
          role="status"
          data-testid="appointment-assistant-notice"
          className="mx-4 mt-3 flex items-center justify-between gap-2 rounded-xl border border-emerald-500/40 bg-emerald-950/60 px-3.5 py-2.5 text-xs font-semibold text-emerald-200 shrink-0"
        >
          <div className="flex items-center gap-2 min-w-0">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
            <span>{infoNotice}</span>
          </div>
          <button
            type="button"
            onClick={() => setInfoNotice(null)}
            className="rounded p-1 text-emerald-300 hover:bg-emerald-900/60 cursor-pointer"
            aria-label="Dismiss notice"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Tab 2: Questions Needing Your Answer */}
      {activeTab === 'questions' ? (
        <section
          aria-label="Questions needing your answer"
          data-testid="appointment-assistant-info-requests"
          className="flex-1 overflow-y-auto px-4 py-4"
        >
          <div className="mx-auto max-w-3xl space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <BellRing className="h-4 w-4 text-amber-400" />
                <h2 className="text-xs font-extrabold uppercase tracking-wider text-amber-200">
                  Questions Needing Your Answer ({pendingInfoRequests.length})
                </h2>
              </div>
              <span className="text-[11px] text-amber-300/80">
                Answers are saved to learned knowledge automatically
              </span>
            </div>

            {loading && pendingInfoRequests.length === 0 ? (
              <div className="flex items-center justify-center gap-2 py-12 text-xs text-slate-400">
                <Loader2 className="h-4 w-4 animate-spin text-amber-400" />
                Loading questions…
              </div>
            ) : pendingInfoRequests.length === 0 ? (
              <div
                data-testid="appointment-assistant-questions-empty"
                className="mx-auto mt-10 max-w-md rounded-2xl border border-slate-800 bg-slate-900/70 p-6 text-center"
              >
                <div className="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-2xl border border-emerald-500/30 bg-emerald-500/10 text-emerald-300">
                  <CheckCircle2 className="h-6 w-6" />
                </div>
                <h3 className="text-sm font-black text-white">No questions waiting right now</h3>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                  When a client asks something that needs your answer, it will appear here so you can reply and teach Tori automatically.
                </p>
              </div>
            ) : (
              <div className="space-y-3">
                {pendingInfoRequests.map((req) => {
                  const answerValue = infoAnswers[req.requestEventId] ?? '';
                  const busy = submittingInfoId === req.requestEventId;
                  const deleting = deletingInfoId === req.requestEventId;
                  const rowBusy = Boolean(submittingInfoId || deletingInfoId);
                  return (
                    <div
                      key={req.requestEventId}
                      data-testid={`assistant-info-request-${req.requestEventId}`}
                      className="rounded-xl border border-amber-500/35 bg-slate-900/90 p-3.5 space-y-2.5"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2 min-w-0">
                          {req.clientName && (
                            <span className="rounded-full border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-bold text-amber-200">
                              {safeText(req.clientName)}
                            </span>
                          )}
                          <span className="text-[11px] font-bold text-amber-200">
                            {safeText(req.reason)}
                          </span>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          {req.createdAt && (
                            <span className="text-[10px] text-slate-500 shrink-0">
                              {formatHobartDateTime(req.createdAt)}
                            </span>
                          )}
                          {role === 'admin' && (
                            <button
                              type="button"
                              data-testid="info-request-delete-button"
                              disabled={rowBusy}
                              onClick={() => void handleDeleteInfoRequest(req.requestEventId)}
                              className="inline-flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-[11px] font-bold text-rose-200 hover:bg-rose-500/25 disabled:opacity-50 cursor-pointer transition-colors"
                            >
                              {deleting ? (
                                <Loader2 className="h-3 w-3 animate-spin" />
                              ) : (
                                <Trash2 className="h-3 w-3" />
                              )}
                              {deleting ? 'Deleting...' : 'Delete'}
                            </button>
                          )}
                        </div>
                      </div>
                      {req.question && (
                        <p className="rounded-lg bg-slate-950/80 border border-slate-800 px-3 py-2 text-xs text-slate-200 whitespace-pre-wrap">
                          &ldquo;{safeText(req.question)}&rdquo;
                        </p>
                      )}
                      <div className="flex flex-col gap-2 sm:flex-row">
                        <input
                          type="text"
                          value={answerValue}
                          onChange={(e) =>
                            setInfoAnswers((prev) => ({
                              ...prev,
                              [req.requestEventId]: e.target.value,
                            }))
                          }
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' && !e.shiftKey) {
                              e.preventDefault();
                              void handleSubmitInfoRequest(req.requestEventId);
                            }
                          }}
                          placeholder="Type your answer so Tori can learn it and reply…"
                          disabled={rowBusy}
                          className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-500 focus:border-amber-500/60 focus:outline-none focus:ring-2 focus:ring-amber-500/20 disabled:opacity-60"
                        />
                        <button
                          type="button"
                          disabled={!answerValue.trim() || rowBusy}
                          onClick={() => void handleSubmitInfoRequest(req.requestEventId)}
                          className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-amber-500 px-3.5 py-2 text-xs font-black text-slate-950 hover:bg-amber-400 disabled:opacity-50 cursor-pointer shrink-0"
                        >
                          {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
                          {busy ? 'Saving…' : 'Save & Reply'}
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </section>
      ) : (
        <>
          {/* Tab 1: Persistent Continuous Chat Thread */}
          <div
            data-testid="appointment-assistant-thread"
            className="flex-1 overflow-y-auto px-4 py-4 space-y-3"
          >
            {loading && messages.length === 0 ? (
              <div className="flex h-full items-center justify-center gap-2 text-xs text-slate-400">
                <Loader2 className="h-4 w-4 animate-spin text-amber-400" />
                Loading conversation…
              </div>
            ) : messages.length === 0 ? (
              <div className="mx-auto mt-10 max-w-md rounded-2xl border border-slate-800 bg-slate-900/70 p-6 text-center">
                <div className="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-2xl border border-amber-500/30 bg-amber-500/10 text-amber-300">
                  <Bot className="h-6 w-6" />
                </div>
                <h2 className="text-sm font-black text-white">Your Autonomous Appointment Assistant</h2>
                <p className="mt-1.5 text-xs leading-relaxed text-slate-400">
                  Ask about any booking status, late client follow-ups, or reschedule options — for example:
                  <span className="mt-2 block font-semibold text-amber-200/90">
                    &ldquo;Have you heard from the 11am booking?&rdquo;
                  </span>
                </p>
              </div>
            ) : (
              messages.map((msg) => {
                if (msg.role === 'system') {
                  return (
                    <div key={msg.id} className="flex justify-center">
                      <div className="max-w-xl rounded-full border border-slate-800 bg-slate-900/80 px-3.5 py-1 text-center text-[11px] text-slate-400">
                        <span>{safeText(msg.text)}</span>
                        <span className="ml-2 text-[10px] text-slate-500">{formatHobartTime(msg.createdAt)}</span>
                      </div>
                    </div>
                  );
                }

                const isOutgoing = msg.role === 'user';
                const actions = Array.isArray(msg.metadata?.actions) ? msg.metadata.actions : [];

                return (
                  <div
                    key={msg.id}
                    className={`flex flex-col ${isOutgoing ? 'items-end' : 'items-start'}`}
                  >
                    <div
                      className={`max-w-[85%] sm:max-w-[72%] rounded-2xl px-4 py-3 text-xs leading-relaxed shadow-sm ${
                        isOutgoing
                          ? 'bg-indigo-600 text-white rounded-br-sm'
                          : 'border border-slate-800 bg-slate-900 text-slate-100 rounded-bl-sm'
                      }`}
                    >
                      {(msg.bookingSummary || msg.bookingId) && (
                        <div className="mb-1.5 flex items-center gap-1.5">
                          <span
                            className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                              isOutgoing
                                ? 'bg-indigo-500/60 text-indigo-100'
                                : 'border border-amber-500/30 bg-amber-500/10 text-amber-300'
                            }`}
                          >
                            <CalendarClock className="h-3 w-3" />
                            {safeText(msg.bookingSummary || msg.bookingId)}
                          </span>
                        </div>
                      )}

                      <p className="whitespace-pre-wrap break-words">{safeText(msg.text)}</p>

                      {actions.length > 0 && (
                        <div className="mt-2.5 flex flex-wrap gap-1.5 pt-2 border-t border-slate-800">
                          {actions.map((option, idx) => renderMessageActionButton(option, msg, idx))}
                        </div>
                      )}

                      <div
                        className={`mt-1.5 text-[10px] ${
                          isOutgoing ? 'text-indigo-200/80 text-right' : 'text-slate-500'
                        }`}
                      >
                        {formatHobartDateTime(msg.createdAt)}
                      </div>
                    </div>
                  </div>
                );
              })
            )}
            <div ref={messagesEndRef} />
          </div>

          {/* Chat Composer */}
          <form
            onSubmit={(e) => void handleSend(e)}
            className="border-t border-slate-800/90 bg-slate-900/90 px-4 py-3 shrink-0"
          >
            <div className="mx-auto flex max-w-4xl flex-col gap-2">
              {isUserAiDisabled && (
                <div
                  role="status"
                  data-testid="user-assistant-ai-disabled-banner"
                  className="flex items-center gap-2 rounded-xl border border-amber-500/35 bg-amber-950/40 px-3.5 py-2.5 text-xs font-medium text-amber-200"
                >
                  <ShieldAlert className="h-4 w-4 shrink-0 text-amber-400" />
                  <span>
                    Assistant AI responses are currently turned off by Admin. Past messages remain visible here.
                  </span>
                </div>
              )}

              <div className="flex items-center gap-2">
                <input
                  type="text"
                  data-testid="appointment-assistant-input"
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  placeholder={
                    isUserAiDisabled
                      ? 'Assistant AI responses are turned off by Admin.'
                      : 'Ask about a booking, e.g. "Have you heard from the 11am booking?"'
                  }
                  disabled={sending || isUserAiDisabled}
                  className="flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-xs text-white placeholder-slate-500 focus:border-amber-500/60 focus:outline-none focus:ring-2 focus:ring-amber-500/20 disabled:opacity-60"
                />
                <button
                  type="submit"
                  data-testid="appointment-assistant-send"
                  disabled={sending || isUserAiDisabled || !draft.trim()}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-amber-500 px-4 py-2.5 text-xs font-black text-slate-950 hover:bg-amber-400 disabled:opacity-50 cursor-pointer shrink-0"
                >
                  {sending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
                  Send
                </button>
              </div>
            </div>
          </form>
        </>
      )}
    </div>
  );
}
