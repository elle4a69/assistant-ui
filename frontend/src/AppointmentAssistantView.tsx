import { FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  AlertCircle,
  AudioLines,
  BellRing,
  Bot,
  CalendarClock,
  CheckCircle2,
  Compass,
  Ear,
  Loader2,
  MessageSquare,
  Mic,
  MicOff,
  RefreshCw,
  Send,
  Settings,
  ShieldAlert,
  Sparkles,
  Square,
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
import {
  isDiagnosticModeRequest,
  OPENAI_LIVE_VOICES,
  SLEEP_OPTIONS,
  useAgent,
  useVoice,
  type AgentSpeed,
} from './ui-agent';

const WALKTHROUGH_INTENT_RE =
  /^(?:please\s+)?(?:show me|walk me through|give me a (?:quick )?tour|tour(?:\s+(?:my|the))?\b|take me to|open (?:the\s+)?[\w\s]+(?:page|tab|screen|view|modal|guide|settings)|navigate to)\b/i;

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
  const agent = useAgent();
  const voice = useVoice();
  const [voiceSettingsOpen, setVoiceSettingsOpen] = useState(false);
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
    const handleThreadUpdated = () => {
      void loadThread(false);
    };
    document.addEventListener('visibilitychange', refreshIfVisible);
    window.addEventListener('user-native-sse', handleSse);
    window.addEventListener('employee-native-sse', handleSse);
    window.addEventListener('assistant-thread-updated', handleThreadUpdated);
    return () => {
      window.clearInterval(intervalId);
      document.removeEventListener('visibilitychange', refreshIfVisible);
      window.removeEventListener('user-native-sse', handleSse);
      window.removeEventListener('employee-native-sse', handleSse);
      window.removeEventListener('assistant-thread-updated', handleThreadUpdated);
    };
  }, [loadThread]);

  useEffect(() => {
    if (messages.length > prevMessageCountRef.current) {
      messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
    prevMessageCountRef.current = messages.length;
  }, [messages.length]);

  const sendOperationalPrompt = async (promptText: string) => {
    const trimmed = promptText.trim();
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

  const handleSend = async (event: FormEvent) => {
    event.preventDefault();
    const trimmed = draft.trim();
    if (!trimmed) return;
    if (sending || agent.busy || isUserAiDisabled) return;
    if (isDiagnosticModeRequest(trimmed) || WALKTHROUGH_INTENT_RE.test(trimmed)) {
      setDraft('');
      setError(null);
      await agent.send(trimmed, { source: 'assistant_page' });
      void loadThread(false);
      return;
    }
    await sendOperationalPrompt(trimmed);
  };

  const handleQuickChip = async (promptText: string, mode: 'operational' | 'walkthrough') => {
    if (isUserAiDisabled || sending || agent.busy) return;
    setActiveTab('chat');
    setError(null);
    if (mode === 'walkthrough') {
      await agent.send(promptText, { source: 'assistant_page' });
      void loadThread(false);
    } else {
      await sendOperationalPrompt(promptText);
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
              <h1 className="text-sm font-black tracking-wide text-white">Rachel — Voice Assistant</h1>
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
              Wake word: &ldquo;{voice.wakePhrase}&rdquo; / &ldquo;Hey {voice.wakePhrase}&rdquo; · Monitors late arrivals, coordinates client follow-ups &amp; reschedules, and answers booking enquiries.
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

      {/* Docked Live Voice & Walkthrough Bar */}
      {!isUserAiDisabled && (
        <div
          data-testid="assistant-voice-walkthrough-bar"
          className="relative border-b border-slate-800/90 bg-slate-900/75 px-4 py-2.5 shrink-0"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            {/* Voice Controls + Live Status */}
            <div className="flex flex-wrap items-center gap-2 min-w-0">
              <button
                type="button"
                data-testid={voice.active ? 'assistant-voice-stop-btn' : 'assistant-voice-start-btn'}
                onClick={voice.toggle}
                disabled={!voice.available || voice.state === 'connecting'}
                title={voice.available ? 'Toggle GPT-Live voice' : 'Voice requires OPENAI_API_KEY on server'}
                className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-1.5 text-[11px] font-extrabold transition-all disabled:opacity-45 cursor-pointer ${
                  voice.active
                    ? 'bg-pink-500 text-white shadow-[0_0_16px_rgba(236,72,153,0.45)] hover:bg-pink-400'
                    : 'border border-cyan-500/40 bg-cyan-500/15 text-cyan-200 hover:bg-cyan-500/25'
                }`}
              >
                {voice.state === 'connecting' ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : voice.active ? (
                  <MicOff className="h-3.5 w-3.5" />
                ) : (
                  <Mic className="h-3.5 w-3.5" />
                )}
                {voice.state === 'connecting'
                  ? 'Connecting…'
                  : voice.active
                    ? 'Stop Rachel'
                    : 'Talk to Rachel'}
              </button>

              <button
                type="button"
                data-testid="assistant-start-guided-tour-btn"
                disabled={agent.busy || voice.tourActive || sending}
                onClick={() => void voice.startGuidedTour()}
                className="inline-flex items-center gap-1.5 rounded-xl border border-amber-400/50 bg-amber-500/20 px-3 py-1.5 text-[11px] font-extrabold text-amber-200 hover:bg-amber-500/30 disabled:opacity-45 cursor-pointer transition-colors"
              >
                <Compass className="h-3.5 w-3.5 text-amber-300" />
                Start Full Guided Voice Tour with Rachel
              </button>

              {voice.active && (
                <span
                  data-testid="assistant-voice-state-badge"
                  className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-bold uppercase tracking-wider ${
                    voice.state === 'speaking'
                      ? 'border-pink-400/50 bg-pink-500/15 text-pink-200'
                      : 'border-cyan-400/50 bg-cyan-500/15 text-cyan-200'
                  }`}
                >
                  <AudioLines className="h-3 w-3 animate-pulse" />
                  {voice.state === 'speaking'
                    ? 'Speaking'
                    : voice.tourActive
                      ? 'Guided Tour'
                      : agent.busy
                        ? 'Thinking'
                        : 'Listening'}
                  {voice.idleLeft !== null && voice.idleLeft <= 10 && (
                    <span className="ml-0.5 text-amber-300">· {Math.max(voice.idleLeft, 0)}s</span>
                  )}
                </span>
              )}

              {voice.wakeListening && !voice.active && (
                <span className="inline-flex items-center gap-1 rounded-full border border-cyan-500/30 bg-cyan-500/10 px-2 py-0.5 text-[10px] font-semibold text-cyan-300">
                  <Ear className="h-3 w-3 animate-pulse" />
                  “{voice.wakePhrase}”
                </span>
              )}

              {(agent.busy || voice.tourActive) && (
                <button
                  type="button"
                  data-testid="assistant-stop-walkthrough-btn"
                  onClick={() => {
                    voice.stopGuidedTour();
                    agent.stop();
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-[11px] font-bold text-rose-200 hover:bg-rose-500/25 cursor-pointer"
                >
                  <Square className="h-3 w-3 fill-current" />
                  Stop Walkthrough
                </button>
              )}

              <button
                type="button"
                data-testid="assistant-voice-settings-btn"
                onClick={() => setVoiceSettingsOpen((prev) => !prev)}
                className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-[11px] font-bold transition-colors cursor-pointer ${
                  voiceSettingsOpen
                    ? 'border-amber-400/50 bg-amber-500/20 text-amber-200'
                    : 'border-slate-700 bg-slate-800/80 text-slate-300 hover:bg-slate-800 hover:text-white'
                }`}
                aria-expanded={voiceSettingsOpen}
              >
                <Settings className="h-3.5 w-3.5" />
                Rachel Settings
              </button>

              {voice.diagnosticMode && (
                <span
                  data-testid="assistant-diagnostic-mode-badge"
                  className="inline-flex items-center gap-1 rounded-full border border-amber-400/50 bg-amber-500/20 px-2 py-0.5 text-[10px] font-black uppercase tracking-wider text-amber-200"
                >
                  <span className="h-1.5 w-1.5 rounded-full bg-amber-400 animate-pulse" />
                  DIAGNOSTIC MODE
                </span>
              )}

              <button
                type="button"
                data-testid="assistant-diagnostics-btn"
                onClick={() => voice.openDiagnostics(true)}
                className="inline-flex items-center gap-1 rounded-lg border border-cyan-500/40 bg-cyan-500/15 px-2.5 py-1.5 text-[11px] font-bold text-cyan-200 hover:bg-cyan-500/25 transition-colors cursor-pointer"
              >
                <Activity className="h-3.5 w-3.5" />
                Diagnostics
              </button>
            </div>

            {/* Quick Action & Walkthrough Chips */}
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                data-testid="assistant-chip-next-booking"
                disabled={sending || agent.busy}
                onClick={() => void handleQuickChip("What's my next booking?", 'operational')}
                className="inline-flex items-center gap-1 rounded-full border border-slate-700/90 bg-slate-800/90 px-2.5 py-1 text-[11px] font-semibold text-slate-200 hover:border-amber-500/50 hover:text-amber-200 disabled:opacity-45 cursor-pointer"
              >
                <CalendarClock className="h-3 w-3 text-amber-400" />
                What&apos;s my next booking?
              </button>
              <button
                type="button"
                data-testid="assistant-chip-today-tally"
                disabled={sending || agent.busy}
                onClick={() => void handleQuickChip("Today's tally", 'operational')}
                className="inline-flex items-center gap-1 rounded-full border border-slate-700/90 bg-slate-800/90 px-2.5 py-1 text-[11px] font-semibold text-slate-200 hover:border-emerald-500/50 hover:text-emerald-200 disabled:opacity-45 cursor-pointer"
              >
                <Sparkles className="h-3 w-3 text-emerald-400" />
                Today&apos;s tally
              </button>
              <button
                type="button"
                data-testid="assistant-chip-tour"
                disabled={sending || agent.busy}
                onClick={() => void handleQuickChip('Tour my app', 'walkthrough')}
                className="inline-flex items-center gap-1 rounded-full border border-slate-700/90 bg-slate-800/90 px-2.5 py-1 text-[11px] font-semibold text-slate-200 hover:border-cyan-500/50 hover:text-cyan-200 disabled:opacity-45 cursor-pointer"
              >
                <Compass className="h-3 w-3 text-cyan-400" />
                Tour my app
              </button>
              <button
                type="button"
                data-testid="assistant-chip-arrivals-walkthrough"
                disabled={sending || agent.busy}
                onClick={() => void handleQuickChip('Show me how to check arrivals', 'walkthrough')}
                className="inline-flex items-center gap-1 rounded-full border border-slate-700/90 bg-slate-800/90 px-2.5 py-1 text-[11px] font-semibold text-slate-200 hover:border-cyan-500/50 hover:text-cyan-200 disabled:opacity-45 cursor-pointer"
              >
                <Compass className="h-3 w-3 text-cyan-400" />
                Show me how to check arrivals
              </button>
              {role === 'admin' && (
                <button
                  type="button"
                  data-testid="assistant-chip-admin-sim"
                  disabled={sending || agent.busy}
                  onClick={() =>
                    void handleQuickChip(
                      'Take me to Settings and show the Full Assistant Simulation',
                      'walkthrough',
                    )
                  }
                  className="inline-flex items-center gap-1 rounded-full border border-indigo-500/40 bg-indigo-500/15 px-2.5 py-1 text-[11px] font-semibold text-indigo-200 hover:bg-indigo-500/25 disabled:opacity-45 cursor-pointer"
                >
                  <Sparkles className="h-3 w-3 text-indigo-300" />
                  Run Simulation
                </button>
              )}
            </div>
          </div>

          {/* Live Caption / Voice Error Strip */}
          {(voice.caption || voice.error || (!voice.active && voice.notice)) && (
            <div
              data-testid="assistant-voice-caption-strip"
              className={`mt-2 rounded-lg border px-3 py-1.5 text-[11px] ${
                voice.error
                  ? 'border-rose-500/40 bg-rose-950/60 text-rose-200'
                  : 'border-cyan-500/25 bg-slate-950/80 text-slate-200'
              }`}
            >
              {voice.error
                ? voice.error
                : voice.caption
                  ? `“${voice.caption}”`
                  : voice.notice}
            </div>
          )}

          {/* Voice Settings Popover */}
          {voiceSettingsOpen && (
            <div
              data-testid="assistant-voice-settings-popover"
              className="mt-2.5 grid gap-3 rounded-xl border border-slate-700/90 bg-slate-950/95 p-3.5 text-xs shadow-xl sm:grid-cols-2 lg:grid-cols-4"
            >
              <div className="space-y-1.5">
                <label
                  htmlFor="assistant-voice-select"
                  className="block text-[10px] font-bold uppercase tracking-wider text-slate-400"
                >
                  Voice (GPT-Live)
                </label>
                <select
                  id="assistant-voice-select"
                  data-testid="assistant-voice-select"
                  value={voice.voice}
                  disabled={voice.active || !voice.available}
                  onChange={(e) => voice.setVoice(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs capitalize text-slate-100 disabled:opacity-50"
                >
                  {OPENAI_LIVE_VOICES.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
                {!voice.available && (
                  <p className="text-[10px] text-amber-300/90">
                    Requires OPENAI_API_KEY on server.
                  </p>
                )}
              </div>

              <div className="space-y-1.5">
                <span className="block text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Wake Word
                </span>
                <div className="flex items-center justify-between gap-2">
                  <input
                    data-testid="assistant-wake-phrase-input"
                    value={voice.wakePhrase}
                    onChange={(e) => voice.setWakePhrase(e.target.value)}
                    disabled={!voice.wakeSupported}
                    aria-label="Wake phrase"
                    className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-slate-100 disabled:opacity-45"
                  />
                  <button
                    type="button"
                    role="switch"
                    aria-checked={voice.wakeEnabled}
                    data-testid="assistant-wake-word-toggle"
                    disabled={!voice.wakeSupported || !voice.available}
                    onClick={() => voice.setWakeEnabled(!voice.wakeEnabled)}
                    className={`relative h-5 w-10 shrink-0 rounded-full transition-colors disabled:opacity-35 cursor-pointer ${
                      voice.wakeEnabled ? 'bg-cyan-500' : 'bg-slate-700'
                    }`}
                  >
                    <span
                      className={`absolute left-0 top-0.5 h-4 w-4 rounded-full bg-white transition-transform ${
                        voice.wakeEnabled ? 'translate-x-5' : 'translate-x-0.5'
                      }`}
                    />
                  </button>
                </div>
                <p className="text-[10px] text-slate-400">
                  {!voice.wakeSupported
                    ? 'Unavailable in this WebView/browser.'
                    : voice.wakeListening
                      ? `Wake word: “${voice.wakePhrase}” / “Hey ${voice.wakePhrase}”`
                      : voice.wakeHint
                        ? voice.wakeHint
                        : voice.wakeEnabled
                          ? `Paused while Rachel is active`
                          : 'Off'}
                </p>
              </div>

              <div className="space-y-1.5">
                <span className="block text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Auto-Sleep
                </span>
                <div className="flex flex-wrap gap-1">
                  {SLEEP_OPTIONS.map((sec) => (
                    <button
                      type="button"
                      key={sec}
                      onClick={() => voice.setSleepAfter(sec)}
                      className={`rounded-md border px-2 py-1 text-[11px] font-semibold cursor-pointer ${
                        voice.sleepAfter === sec
                          ? 'border-cyan-400/60 bg-cyan-500/20 text-cyan-200'
                          : 'border-slate-700 text-slate-400 hover:text-slate-100'
                      }`}
                    >
                      {sec === 0 ? 'Never' : sec < 60 ? `${sec}s` : `${sec / 60}m`}
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-1.5">
                <span className="block text-[10px] font-bold uppercase tracking-wider text-slate-400">
                  Walkthrough Speed
                </span>
                <div className="flex flex-wrap gap-1">
                  {(['slow', 'realistic', 'fast'] as AgentSpeed[]).map((spd) => (
                    <button
                      type="button"
                      key={spd}
                      onClick={() => agent.setSpeed(spd)}
                      className={`rounded-md border px-2.5 py-1 text-[11px] font-semibold capitalize cursor-pointer ${
                        agent.speed === spd
                          ? 'border-cyan-400/60 bg-cyan-500/20 text-cyan-200'
                          : 'border-slate-700 text-slate-400 hover:text-slate-100'
                      }`}
                    >
                      {spd}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      )}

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

            {voice.tourActive &&
              (voice.tourDemoStage === 'question_appear' ||
                voice.tourDemoStage === 'question_typing' ||
                voice.tourDemoStage === 'question_saved') && (
                <div
                  data-testid="tour-demo-question-card"
                  className={`rounded-xl border p-3.5 space-y-2.5 shadow-lg transition-colors ${
                    voice.tourDemoStage === 'question_saved'
                      ? 'border-emerald-400/60 bg-emerald-950/35'
                      : 'border-amber-400/60 bg-slate-900/95 ring-2 ring-amber-400/20'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="rounded-full border border-amber-400/60 bg-amber-500/25 px-2 py-0.5 text-[10px] font-black uppercase tracking-wider text-amber-200">
                        DEMO QUESTION
                      </span>
                      <span className="rounded-full border border-cyan-500/40 bg-cyan-500/15 px-2 py-0.5 text-[10px] font-bold text-cyan-200">
                        Sam
                      </span>
                      <span className="text-[11px] font-bold text-amber-200">
                        Parking enquiry (sample preview)
                      </span>
                    </div>
                    <span className="text-[10px] font-semibold text-slate-400">
                      Safe demo — zero DB writes
                    </span>
                  </div>

                  <p className="rounded-lg bg-slate-950/85 border border-slate-800 px-3 py-2 text-xs text-slate-100">
                    &ldquo;Do you have free parking out back?&rdquo;
                  </p>

                  {voice.tourDemoStage === 'question_saved' ? (
                    <div
                      data-testid="tour-demo-question-saved-banner"
                      className="space-y-2"
                    >
                      <div className="rounded-lg border border-slate-700/80 bg-slate-950/75 px-3 py-2 text-xs text-slate-200">
                        <span className="font-bold text-emerald-300">Your answer: </span>
                        {voice.demoTypedAnswer}
                      </div>
                      <div className="flex items-center gap-2 rounded-lg border border-emerald-400/50 bg-emerald-500/20 px-3 py-2 text-xs font-extrabold text-emerald-200">
                        <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-300" />
                        Saved &amp; Sent (DEMO) — Added to Learned Knowledge
                      </div>
                    </div>
                  ) : (
                    <div className="flex flex-col gap-2 sm:flex-row">
                      <input
                        type="text"
                        readOnly
                        data-testid="tour-demo-question-input"
                        value={
                          voice.tourDemoStage === 'question_typing'
                            ? `${voice.demoTypedAnswer}|`
                            : voice.demoTypedAnswer
                        }
                        placeholder="Type your answer so Tori can learn it and reply…"
                        className="flex-1 rounded-lg border border-amber-400/50 bg-slate-950 px-3 py-2 text-xs text-white placeholder-slate-500 focus:outline-none"
                      />
                      <button
                        type="button"
                        data-testid="tour-demo-question-save-btn"
                        tabIndex={-1}
                        className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-amber-500 px-3.5 py-2 text-xs font-extrabold text-slate-950 shadow-sm"
                      >
                        <Send className="h-3.5 w-3.5" />
                        Save &amp; Reply
                      </button>
                    </div>
                  )}
                </div>
              )}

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
                const msgSource = typeof msg.metadata?.source === 'string' ? msg.metadata.source : null;
                const msgKind = typeof msg.metadata?.kind === 'string' ? msg.metadata.kind : null;
                const showVoiceBadge = msgSource === 'voice';
                const showWalkthroughBadge = msgKind === 'ui_walkthrough';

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
                      {(msg.bookingSummary || msg.bookingId || showVoiceBadge || showWalkthroughBadge) && (
                        <div className="mb-1.5 flex flex-wrap items-center gap-1.5">
                          {(msg.bookingSummary || msg.bookingId) && (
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
                          )}
                          {showVoiceBadge && (
                            <span
                              data-testid="assistant-msg-voice-badge"
                              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                                isOutgoing
                                  ? 'bg-pink-500/35 text-pink-100'
                                  : 'border border-pink-500/35 bg-pink-500/10 text-pink-300'
                              }`}
                            >
                              <Mic className="h-2.5 w-2.5" />
                              Voice
                            </span>
                          )}
                          {showWalkthroughBadge && (
                            <span
                              data-testid="assistant-msg-walkthrough-badge"
                              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                                isOutgoing
                                  ? 'bg-cyan-500/35 text-cyan-100'
                                  : 'border border-cyan-500/35 bg-cyan-500/10 text-cyan-300'
                              }`}
                            >
                              <Compass className="h-2.5 w-2.5" />
                              Walkthrough
                            </span>
                          )}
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
                      : 'Ask Rachel… e.g. "Have you heard from the 11am booking?"'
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
