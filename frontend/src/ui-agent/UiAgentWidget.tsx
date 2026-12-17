import { useEffect, useRef, useState, type FormEvent } from 'react';
import {
  Activity,
  ArrowLeft,
  AudioLines,
  Bot,
  Ear,
  Loader2,
  Mic,
  MicOff,
  RotateCcw,
  Send,
  Settings,
  Sparkles,
  Square,
  X,
} from 'lucide-react';
import { useAgent, type AgentSpeed } from './AgentProvider';
import { isDiagnosticModeRequest } from './diagnostics';
import { isGuidedTourRequest } from './guidedTour';
import { OPENAI_LIVE_VOICES, SLEEP_OPTIONS, useVoice } from './VoiceProvider';

const STATUS_COLOR: Record<string, string> = {
  IDLE: 'text-slate-400',
  THINKING: 'text-amber-400',
  STOPPED: 'text-rose-400',
};

const USER_SUGGESTIONS = [
  'Give me a full guided tour of my app',
  'Show me how Arrivals & quick replies work',
  'Open the Assistant and explain the Questions tab',
  'Explain how notifications and quiet hours work',
];

const ADMIN_SUGGESTIONS = [
  'Walk me through the Admin portal screens',
  'Take me to Settings and show the Guided Notification Test',
  'Open Bookings and summarize what is on screen',
  'Open the Assistant view',
];

function SettingsView({ onClose }: { onClose: () => void }) {
  const { speed, setSpeed, reset } = useAgent();
  const v = useVoice();

  return (
    <div data-testid="ui-agent-settings" className="flex h-full flex-col">
      <header className="flex items-center gap-2 border-b border-white/10 px-4 py-3">
        <button
          type="button"
          data-testid="agent-settings-close"
          onClick={onClose}
          className="agent-icon-btn"
          aria-label="Back to chat"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <p className="text-sm font-bold text-slate-100">Rachel Settings</p>
      </header>

      <div className="flex-1 overflow-y-auto">
        <section className="space-y-3 border-b border-white/10 px-4 py-4">
          <p className="agent-field-label">Voice (GPT-Live)</p>
          <label htmlFor="ui-agent-voice-select" className="block text-xs text-slate-400">
            Speaking voice
          </label>
          <select
            id="ui-agent-voice-select"
            data-testid="voice-voice-select"
            value={v.voice}
            disabled={v.active || !v.available}
            onChange={(e) => v.setVoice(e.target.value)}
            className="agent-field-input capitalize disabled:opacity-50"
          >
            {OPENAI_LIVE_VOICES.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
          {v.active && (
            <p className="text-xs text-slate-400">Voice changes apply to the next session.</p>
          )}
          {!v.available && (
            <p className="text-xs text-amber-300/90">
              Voice requires OPENAI_API_KEY to be configured on the server.
            </p>
          )}
        </section>

        <section className="space-y-3 border-b border-white/10 px-4 py-4">
          <p className="agent-field-label">Wake word</p>
          <label className="flex cursor-pointer items-center justify-between gap-3">
            <span className="text-xs text-slate-300">Start voice hands-free by saying a phrase</span>
            <button
              type="button"
              role="switch"
              aria-checked={v.wakeEnabled}
              data-testid="wake-word-toggle"
              disabled={!v.wakeSupported || !v.available}
              onClick={() => v.setWakeEnabled(!v.wakeEnabled)}
              className={`relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-35 cursor-pointer ${
                v.wakeEnabled ? 'bg-cyan-500' : 'bg-white/15'
              }`}
            >
              <span
                className={`absolute left-0 top-0.5 h-5 w-5 rounded-full bg-white transition-transform ${
                  v.wakeEnabled ? 'translate-x-5' : 'translate-x-0.5'
                }`}
              />
            </button>
          </label>
          <input
            data-testid="wake-word-input"
            value={v.wakePhrase}
            onChange={(e) => v.setWakePhrase(e.target.value)}
            className="agent-field-input"
            aria-label="Wake phrase"
          />
          <p data-testid="wake-word-status" className="text-xs text-slate-400">
            {!v.wakeSupported
              ? 'Wake word needs Chrome, Edge, or Safari speech recognition.'
              : v.wakeListening
                ? `Wake word: “${v.wakePhrase}” / “Hey ${v.wakePhrase}” — listening…`
                : v.wakeHint
                  ? v.wakeHint
                  : v.wakeEnabled
                    ? 'Paused while a voice session is active.'
                    : 'Off'}
          </p>
        </section>

        <section className="space-y-3 border-b border-white/10 px-4 py-4">
          <p className="agent-field-label">Auto sleep</p>
          <p className="text-xs text-slate-400">
            End the voice session after this much silence.
          </p>
          <div className="flex flex-wrap gap-2">
            {SLEEP_OPTIONS.map((sec) => (
              <button
                type="button"
                key={sec}
                data-testid={`auto-sleep-${sec}`}
                onClick={() => v.setSleepAfter(sec)}
                className={`rounded-md border px-2.5 py-1.5 text-xs transition-colors cursor-pointer ${
                  v.sleepAfter === sec
                    ? 'border-cyan-400/50 bg-cyan-400/15 text-cyan-100'
                    : 'border-white/10 text-slate-400 hover:text-slate-100'
                }`}
              >
                {sec === 0 ? 'Never' : sec < 60 ? `${sec}s` : `${sec / 60}m`}
              </button>
            ))}
          </div>
        </section>

        <section className="space-y-3 border-b border-white/10 px-4 py-4">
          <p className="agent-field-label">Walkthrough speed</p>
          <div className="flex gap-2">
            {(['slow', 'realistic', 'fast'] as AgentSpeed[]).map((s) => (
              <button
                type="button"
                key={s}
                data-testid={`agent-speed-${s}`}
                onClick={() => setSpeed(s)}
                className={`rounded-md border px-3 py-1.5 text-xs capitalize transition-colors cursor-pointer ${
                  speed === s
                    ? 'border-cyan-400/50 bg-cyan-400/15 text-cyan-100'
                    : 'border-white/10 text-slate-400 hover:text-slate-100'
                }`}
              >
                {s}
              </button>
            ))}
          </div>
        </section>

        <section className="space-y-3 px-4 py-4">
          <p className="agent-field-label">Session &amp; Diagnostics</p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              data-testid="settings-diagnostics-btn"
              onClick={() => {
                v.openDiagnostics(true);
                onClose();
              }}
              className="inline-flex items-center gap-2 rounded-md border border-cyan-400/40 bg-cyan-500/15 px-3 py-2 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/25 cursor-pointer"
            >
              <Activity className="h-3.5 w-3.5" />
              Diagnostics
            </button>
            <button
              type="button"
              data-testid="settings-new-session"
              onClick={() => {
                reset();
                onClose();
              }}
              className="inline-flex items-center gap-2 rounded-md border border-white/15 px-3 py-2 text-xs text-slate-200 hover:bg-white/10 cursor-pointer"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Start new session
            </button>
          </div>
        </section>
      </div>
    </div>
  );
}

export function UiAgentWidget({ isAssistantPage = false }: { isAssistantPage?: boolean } = {}) {
  const { send, stop, reset, busy, status, messages, logs, role } = useAgent();
  const v = useVoice();
  const [open, setOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [text, setText] = useState('');
  const [bubble, setBubble] = useState<string | null>(null);

  const chatRef = useRef<HTMLDivElement | null>(null);
  const logRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    chatRef.current?.scrollTo(0, chatRef.current.scrollHeight);
  }, [messages, open]);

  useEffect(() => {
    logRef.current?.scrollTo(0, logRef.current.scrollHeight);
  }, [logs]);

  const lastAgentMsg = [...messages].reverse().find((m) => m.role !== 'user');
  useEffect(() => {
    if (!lastAgentMsg?.text || open) return undefined;
    setBubble(lastAgentMsg.text);
    const timer = window.setTimeout(() => setBubble(null), 8000);
    return () => window.clearTimeout(timer);
  }, [lastAgentMsg?.text, open]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = text.trim();
    if (!trimmed) return;
    if (isGuidedTourRequest(trimmed)) {
      void v.startGuidedTour();
      setOpen(false);
      setText('');
      return;
    }
    if (isDiagnosticModeRequest(trimmed)) {
      v.openDiagnostics(true);
      setText('');
      return;
    }
    if (busy) return;
    void send(trimmed);
    setText('');
  };

  const suggestions = role === 'user' ? USER_SUGGESTIONS : ADMIN_SUGGESTIONS;
  const orbTone =
    v.state === 'speaking'
      ? 'bg-pink-500 shadow-[0_0_26px_rgba(236,72,153,0.75)]'
      : v.active
        ? 'bg-cyan-500 shadow-[0_0_26px_rgba(6,182,212,0.75)]'
        : busy
          ? 'bg-amber-500 shadow-[0_0_22px_rgba(245,158,11,0.65)]'
          : 'bg-indigo-600 shadow-[0_0_22px_rgba(99,102,241,0.55)] hover:bg-indigo-500';

  const floatingText =
    !open &&
    (v.active && v.caption
      ? `“${v.caption}”`
      : bubble || v.error || (!v.active ? v.notice : ''));

  if (isAssistantPage) {
    return null;
  }

  return (
    <div data-agent-ignore="true" data-testid="ui-agent-widget">
      {/* Compact live caption / bubble when card is collapsed */}
      {floatingText && (
        <div
          data-testid="ui-agent-floating-bubble"
          className={`fixed bottom-36 right-4 sm:bottom-22 sm:right-6 z-[70] max-w-[78vw] sm:max-w-xs rounded-2xl rounded-br-sm border px-3.5 py-2.5 text-xs shadow-2xl backdrop-blur-xl ${
            v.error && floatingText === v.error
              ? 'border-rose-500/40 bg-rose-950/90 text-rose-200'
              : 'border-white/10 bg-slate-950/92 text-slate-200'
          }`}
        >
          <p className="line-clamp-4 leading-relaxed">{floatingText}</p>
          {busy && (
            <span className="mt-1 block font-mono text-[10px] uppercase tracking-wider text-amber-300">
              {status}
            </span>
          )}
        </div>
      )}

      {/* Floating ChatCard */}
      {open && (
        <aside
          data-testid="ui-agent-card"
          className="agent-card-enter fixed bottom-20 right-3 left-3 sm:left-auto sm:bottom-22 sm:right-6 z-[75] flex h-[min(74dvh,560px)] sm:w-[370px] flex-col overflow-hidden rounded-2xl border border-white/10 bg-[#0D1322]/96 text-slate-100 shadow-2xl backdrop-blur-xl"
        >
          {settingsOpen ? (
            <SettingsView onClose={() => setSettingsOpen(false)} />
          ) : (
            <>
              <header className="flex items-center justify-between border-b border-white/10 px-4 py-3">
                <div className="flex items-center gap-2.5">
                  <div className="grid h-8 w-8 place-items-center rounded-lg bg-indigo-500/20 text-indigo-300">
                    <Bot className="h-4 w-4" />
                  </div>
                  <div>
                    <p className="text-sm font-bold text-slate-100">
                      {role === 'user' ? 'Rachel — Voice Assistant' : 'Rachel — Admin Assistant'}
                    </p>
                    <p
                      data-testid="agent-status"
                      className={`font-mono text-[10px] tracking-widest ${
                        STATUS_COLOR[status] || 'text-cyan-400'
                      }`}
                    >
                      ● {status}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    data-testid="agent-diagnostics-btn"
                    title="Rachel Diagnostics"
                    onClick={() => v.openDiagnostics(true)}
                    className="agent-icon-btn text-cyan-300 hover:text-cyan-200"
                  >
                    <Activity className="h-4 w-4" />
                  </button>
                  <button
                    type="button"
                    data-testid="agent-reset-btn"
                    title="New session"
                    onClick={reset}
                    className="agent-icon-btn"
                  >
                    <RotateCcw className="h-4 w-4" />
                  </button>
                  <button
                    type="button"
                    data-testid="agent-settings-btn"
                    title="Settings"
                    onClick={() => setSettingsOpen(true)}
                    className="agent-icon-btn"
                  >
                    <Settings className="h-4 w-4" />
                  </button>
                  <button
                    type="button"
                    data-testid="agent-card-close"
                    title="Minimize"
                    onClick={() => setOpen(false)}
                    className="agent-icon-btn"
                  >
                    <X className="h-4 w-4" />
                  </button>
                </div>
              </header>

              {/* Messages */}
              <div
                ref={chatRef}
                data-testid="agent-chat-messages"
                className="flex-1 space-y-2.5 overflow-y-auto px-4 py-3.5"
              >
                {messages.length === 0 && (
                  <div className="space-y-2.5">
                    <p className="text-xs leading-relaxed text-slate-300">
                      {role === 'user'
                        ? 'Say “Hey Rachel”, tap the mic, or ask below. Rachel can check bookings, tally, or walk you through any screen live.'
                        : 'Ask Rachel to navigate, inspect screens, or walk through workflows live.'}
                    </p>
                    <div className="space-y-1.5">
                      {suggestions.map((s, i) => (
                        <button
                          type="button"
                          key={s}
                          data-testid={`agent-suggestion-${i}`}
                          onClick={() => {
                            if (isGuidedTourRequest(s)) {
                              void v.startGuidedTour();
                              setOpen(false);
                              setText('');
                              return;
                            }
                            void send(s);
                          }}
                          disabled={busy}
                          className="agent-chip"
                        >
                          <Sparkles className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
                          <span>{s}</span>
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {messages.map((m, i) => (
                  <div
                    key={m.id || i}
                    data-testid={`agent-message-${i}`}
                    className={`agent-msg agent-msg-${m.role}`}
                  >
                    {m.source === 'voice' && <Mic className="mr-1.5 inline h-3 w-3 opacity-75" />}
                    {m.text}
                  </div>
                ))}

                {busy && status === 'THINKING' && (
                  <div data-testid="agent-thinking" className="agent-dots">
                    <span />
                    <span />
                    <span />
                  </div>
                )}
              </div>

              {/* Compact Action Log */}
              {logs.length > 0 && (
                <div
                  ref={logRef}
                  data-testid="agent-action-log"
                  className="max-h-20 overflow-y-auto border-t border-white/10 bg-black/30 px-3.5 py-1.5 font-mono text-[10px]"
                >
                  {logs.map((l, i) => (
                    <p key={i} className={l.ok ? 'text-cyan-300/80' : 'text-rose-400'}>
                      <span className="text-slate-500">[{l.t}s]</span> {l.text}
                    </p>
                  ))}
                </div>
              )}

              {/* Voice Bar */}
              <div
                data-testid="voice-control"
                className="border-t border-white/10 bg-slate-950/40 px-3.5 py-2.5"
              >
                <div className="flex items-center gap-2">
                  <span
                    data-testid="voice-provider-label"
                    className="rounded bg-pink-500/15 px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider text-pink-300"
                  >
                    {v.providerLabel} · {v.voice}
                  </span>
                  {v.wakeListening && (
                    <span
                      data-testid="wake-word-indicator"
                      title={`Say "${v.wakePhrase}"`}
                      className="flex items-center gap-1 font-mono text-[10px] text-cyan-400/85"
                    >
                      <Ear className="h-3 w-3 animate-pulse" />
                      “{v.wakePhrase}”
                    </span>
                  )}
                  <span
                    data-testid="voice-status"
                    className="ml-auto font-mono text-[10px] uppercase tracking-wider text-slate-400"
                  >
                    {v.active && (
                      <AudioLines
                        className={`mr-1 inline h-3 w-3 animate-pulse ${
                          v.state === 'speaking' ? 'text-pink-400' : 'text-cyan-400'
                        }`}
                      />
                    )}
                    {v.active ? v.state : 'voice off'}
                    {v.active && v.idleLeft !== null && v.idleLeft <= 10 && (
                      <span
                        data-testid="voice-sleep-countdown"
                        className="ml-1 text-amber-400"
                      >
                        · {Math.max(v.idleLeft, 0)}s
                      </span>
                    )}
                  </span>
                  <button
                    type="button"
                    data-testid={v.active ? 'voice-stop-btn' : 'voice-start-btn'}
                    onClick={v.toggle}
                    disabled={!v.available || v.state === 'connecting'}
                    title={v.available ? 'Toggle GPT-Live voice' : 'OpenAI API key not configured'}
                    className={`grid h-8 w-8 place-items-center rounded-full text-white transition-colors disabled:opacity-35 cursor-pointer ${
                      v.active
                        ? 'bg-pink-500 shadow-[0_0_14px_rgba(236,72,153,0.65)] hover:bg-pink-400'
                        : 'bg-white/10 hover:bg-white/20'
                    }`}
                  >
                    {v.state === 'connecting' ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : v.active ? (
                      <MicOff className="h-4 w-4" />
                    ) : (
                      <Mic className="h-4 w-4" />
                    )}
                  </button>
                </div>
                {v.active && v.caption && (
                  <p
                    data-testid="voice-caption"
                    className="mt-1.5 line-clamp-2 text-xs italic text-slate-300"
                  >
                    “{v.caption}”
                  </p>
                )}
                {!v.active && v.notice && (
                  <p data-testid="voice-notice" className="mt-1.5 text-xs text-cyan-300/85">
                    {v.notice}
                  </p>
                )}
                {v.error && (
                  <p data-testid="voice-error" className="mt-1.5 text-xs text-rose-400">
                    {v.error}
                  </p>
                )}
              </div>

              {/* Input Form */}
              <form onSubmit={submit} className="flex items-center gap-2 border-t border-white/10 p-3">
                <input
                  data-testid="agent-chat-input"
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  placeholder={busy ? 'Rachel is working…' : 'Ask Rachel…'}
                  className="flex-1 rounded-lg border border-white/10 bg-black/35 px-3 py-2 text-xs sm:text-sm text-slate-100 outline-none placeholder:text-slate-500 focus:border-indigo-400/60"
                />
                {busy ? (
                  <button
                    type="button"
                    data-testid="agent-stop-btn"
                    onClick={stop}
                    aria-label="Stop"
                    className="agent-send bg-rose-500/85 hover:bg-rose-500"
                  >
                    <Square className="h-4 w-4" />
                  </button>
                ) : (
                  <button
                    type="submit"
                    data-testid="agent-send-btn"
                    aria-label="Send"
                    className="agent-send bg-indigo-500 hover:bg-indigo-400"
                  >
                    <Send className="h-4 w-4" />
                  </button>
                )}
              </form>
            </>
          )}
        </aside>
      )}

      {/* Floating Orb + Mobile Voice FAB cluster */}
      <div className="fixed bottom-20 right-4 sm:bottom-6 sm:right-6 z-[74] flex items-center gap-2.5">
        {!open && (
          <button
            type="button"
            data-testid="ui-agent-mic-fab"
            aria-label={v.active ? 'Stop Rachel voice' : 'Talk to Rachel'}
            title={
              v.available
                ? v.active
                  ? 'Stop Rachel voice'
                  : 'Talk to Rachel (GPT-Live)'
                : 'OpenAI API key not configured'
            }
            onClick={v.toggle}
            disabled={!v.available || v.state === 'connecting'}
            className={`relative grid h-11 w-11 sm:h-12 sm:w-12 place-items-center rounded-full border border-white/15 text-white transition-all disabled:opacity-35 cursor-pointer ${
              v.active
                ? 'bg-pink-500 shadow-[0_0_22px_rgba(236,72,153,0.7)]'
                : 'bg-slate-900/90 hover:bg-slate-800 shadow-lg backdrop-blur-md'
            }`}
          >
            {v.active && (
              <span className="absolute inset-0 animate-ping rounded-full bg-current opacity-20" />
            )}
            {v.state === 'connecting' ? (
              <Loader2 className="h-5 w-5 animate-spin" />
            ) : v.active ? (
              <MicOff className="h-5 w-5" />
            ) : (
              <Mic className="h-5 w-5 text-cyan-300" />
            )}
          </button>
        )}

        <button
          type="button"
          data-testid="ui-agent-orb-btn"
          aria-label={open ? 'Close Rachel assistant' : 'Open Rachel assistant'}
          title={open ? 'Close Rachel assistant' : 'Open Rachel — Voice Assistant'}
          onClick={() => setOpen((prev) => !prev)}
          className={`relative grid h-12 w-12 sm:h-13 sm:w-13 place-items-center rounded-full text-white transition-all cursor-pointer ${orbTone}`}
        >
          {v.active && (
            <span className="absolute inset-0 animate-ping rounded-full bg-current opacity-20" />
          )}
          {open ? <X className="h-5 w-5" /> : <Sparkles className="h-5 w-5" />}
        </button>
      </div>
    </div>
  );
}
