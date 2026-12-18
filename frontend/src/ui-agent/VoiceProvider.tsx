import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useAgent } from './AgentProvider';
import { recordRachelDiagEvent } from './diagnostics';
import { type TourDemoStage } from './guidedTour';
import { startOpenAILive, type OpenAILiveConnection } from './openaiLive';
import { createScreenWakeLockController, type ScreenWakeLockController } from './wakeLock';
import { startWakeListener, wakeSupported } from './wakeWord';

export const OPENAI_LIVE_VOICES = [
  'marin',
  'cedar',
  'quartz',
  'ripple',
  'vesper',
  'willow',
  'stone',
  'gleam',
  'meridian',
  'bossa',
  'tempo',
  'beacon',
  'delta',
  'cinder',
] as const;

export const SLEEP_OPTIONS = [0, 30, 60, 120, 300] as const;

export type VoiceState = 'off' | 'connecting' | 'listening' | 'speaking';

export interface GuidedTourState {
  active: boolean;
  chapterIndex: number;
  totalChapters: number;
  title: string;
  subtitle: string;
  paused: boolean;
  loading: boolean;
}

const INITIAL_TOUR_STATE: GuidedTourState = {
  active: false,
  chapterIndex: 0,
  totalChapters: 0,
  title: '',
  subtitle: '',
  paused: false,
  loading: false,
};

export interface VoiceStartOptions {
  greet?: boolean;
  initialInstruction?: string;
  onReady?: () => void;
}

export interface BackendDiagnosticReport {
  verdict: 'Working' | 'Degraded' | 'Broken' | 'Cached' | string;
  summary: string;
  working?: string[];
  not_working?: string[];
  cannot_do?: string;
  next_step?: string;
  throttled?: boolean;
  terminal?: boolean;
  details?: Record<string, unknown>;
}

export interface VoiceContextValue {
  apiBase: string;
  available: boolean;
  voice: string;
  setVoice: (voice: string) => void;
  sleepAfter: number;
  setSleepAfter: (seconds: number) => void;
  idleLeft: number | null;
  notice: string;
  state: VoiceState;
  caption: string;
  error: string;
  start: (opts?: VoiceStartOptions) => Promise<void>;
  startGuidedTour: () => Promise<void>;
  pauseGuidedTour: () => void;
  resumeGuidedTour: () => void;
  nextGuidedTourChapter: () => void;
  stopGuidedTour: () => void;
  tourActive: boolean;
  tourState: GuidedTourState;
  tourDemoStage: TourDemoStage;
  demoTypedAnswer: string;
  stop: () => void;
  toggle: () => void;
  active: boolean;
  wakeEnabled: boolean;
  setWakeEnabled: (enabled: boolean) => void;
  wakePhrase: string;
  setWakePhrase: (phrase: string) => void;
  wakeListening: boolean;
  wakeHint: string;
  wakeSupported: boolean;
  providerLabel: string;
  diagnosticsOpen: boolean;
  diagnosticsAutoRun: boolean;
  diagnosticsRunNonce: number;
  openDiagnostics: (autoRun?: boolean) => void;
  closeDiagnostics: () => void;
  diagnosticMode: boolean;
  setDiagnosticMode: (enabled: boolean) => Promise<boolean>;
  lastBackendDiagnosticReport: BackendDiagnosticReport | null;
  runBackendDiagnosticReport: () => Promise<BackendDiagnosticReport | null>;
}

const VoiceCtx = createContext<VoiceContextValue | null>(null);

export const useVoice = (): VoiceContextValue => {
  const ctx = useContext(VoiceCtx);
  if (!ctx) throw new Error('useVoice must be used inside UiAgentProvider');
  return ctx;
};

const RACHEL_WAKE_MIGRATION_KEY = 'ui_agent_wake_migrated_rachel_v1';
const SILENT_WAV_DATA_URI =
  'data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA';

function runRachelWakeMigration(): void {
  try {
    if (localStorage.getItem(RACHEL_WAKE_MIGRATION_KEY) === '1') return;
    const rawPhrase = localStorage.getItem('ui_agent_wake_phrase');
    let parsedPhrase = '';
    if (rawPhrase !== null) {
      try {
        parsedPhrase = String(JSON.parse(rawPhrase) ?? '').trim();
      } catch {
        parsedPhrase = rawPhrase.trim();
      }
    }
    if (!parsedPhrase || /^hey guide$/i.test(parsedPhrase)) {
      localStorage.setItem('ui_agent_wake_phrase', JSON.stringify('Rachel'));
    }
    localStorage.setItem('ui_agent_wake_enabled', JSON.stringify(true));
    localStorage.setItem(RACHEL_WAKE_MIGRATION_KEY, '1');
  } catch {
    // ignore storage errors
  }
}

runRachelWakeMigration();

function loadPersisted<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    if (raw === null) return fallback;
    return (JSON.parse(raw) as T) ?? fallback;
  } catch {
    return fallback;
  }
}

function usePersisted<T>(key: string, init: T): [T, (next: T) => void] {
  const [val, setVal] = useState<T>(() => loadPersisted(key, init));
  const set = useCallback(
    (next: T) => {
      setVal(next);
      try {
        localStorage.setItem(key, JSON.stringify(next));
      } catch {
        // ignore storage quota errors
      }
    },
    [key],
  );
  return [val, set];
}

export function VoiceProvider({
  children,
  apiBase = '/api/ui-agent',
}: {
  children: ReactNode;
  apiBase?: string;
}) {
  const { send, busy } = useAgent();
  const [available, setAvailable] = useState(false);
  const tourState: GuidedTourState = INITIAL_TOUR_STATE;
  const tourDemoStage: TourDemoStage = 'none';
  const demoTypedAnswer = '';
  const tourActive = false;
  const [voice, setVoice] = usePersisted<string>('ui_agent_voice', 'marin');
  const [wakeEnabled, setWakeEnabledPersisted] = usePersisted<boolean>('ui_agent_wake_enabled', true);
  const [wakePhrase, setWakePhrase] = usePersisted<string>('ui_agent_wake_phrase', 'Rachel');
  const [sleepAfter, setSleepAfter] = usePersisted<number>('ui_agent_sleep_after', 60);
  const [idleLeft, setIdleLeft] = useState<number | null>(null);
  const [notice, setNotice] = useState('');
  const [state, setState] = useState<VoiceState>('off');
  const [caption, setCaption] = useState('');
  const [error, setError] = useState('');
  const [wakeListening, setWakeListening] = useState(false);
  const [wakeHint, setWakeHint] = useState('');
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false);
  const [diagnosticsAutoRun, setDiagnosticsAutoRun] = useState(false);
  const [diagnosticsRunNonce, setDiagnosticsRunNonce] = useState(0);
  const [diagnosticMode, setDiagnosticModeState] = useState(false);
  const [lastBackendDiagnosticReport, setLastBackendDiagnosticReport] =
    useState<BackendDiagnosticReport | null>(null);
  const [webrtcIceState, setWebrtcIceState] = useState<string>('new');
  const [currentRoute, setCurrentRoute] = useState<string>(() =>
    typeof window !== 'undefined' ? `${window.location.pathname}${window.location.search}` : '/assistant',
  );
  const wakeExplicitToggleRef = useRef(false);
  const snapshotTimerRef = useRef<number | null>(null);
  const startVoiceRef = useRef<(opts?: VoiceStartOptions) => Promise<void>>(async () => {});

  const openDiagnostics = useCallback((autoRun = true) => {
    recordRachelDiagEvent('diag_modal_open', `autoRun=${autoRun}`);
    setDiagnosticsAutoRun(autoRun);
    if (autoRun) {
      setDiagnosticsRunNonce((n) => n + 1);
    }
    setDiagnosticsOpen(true);
  }, []);

  const closeDiagnostics = useCallback(() => {
    setDiagnosticsOpen(false);
  }, []);

  const setWakeEnabled = useCallback(
    (enabled: boolean) => {
      wakeExplicitToggleRef.current = enabled;
      setWakeHint('');
      if (!enabled) {
        setError('');
      }
      setWakeEnabledPersisted(enabled);
    },
    [setWakeEnabledPersisted],
  );

  const lastActive = useRef(Date.now());
  const touch = useCallback(() => {
    lastActive.current = Date.now();
  }, []);

  const conn = useRef<OpenAILiveConnection | null>(null);
  const wakeLockRef = useRef<ScreenWakeLockController | null>(null);
  const liveAudioRef = useRef<HTMLAudioElement | null>(null);

  const pendingNextStageRef = useRef<string | null>(null);
  const autoAdvanceTimerRef = useRef<number | null>(null);
  const awaitingSpeechForStageRef = useRef(false);
  const stageSpokeRef = useRef(false);
  const autoAdvanceNonceRef = useRef(0);
  const demoWalkthroughActiveRef = useRef<boolean>(false);

  const resetDemoSandboxIfActive = useCallback(() => {
    if (!demoWalkthroughActiveRef.current) return;
    demoWalkthroughActiveRef.current = false;
    const demoSandboxBase = apiBase.replace(/\/ui-agent\/?$/, '');
    void fetch(`${demoSandboxBase}/demo-sandbox/run`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'reset_demo' }),
      keepalive: true,
    }).catch(() => {
      // best-effort cleanup when voice shuts down mid-walkthrough
    });
  }, [apiBase]);

  const cancelAutoAdvance = useCallback(() => {
    if (autoAdvanceTimerRef.current !== null) {
      window.clearTimeout(autoAdvanceTimerRef.current);
      autoAdvanceTimerRef.current = null;
    }
    pendingNextStageRef.current = null;
    awaitingSpeechForStageRef.current = false;
    stageSpokeRef.current = false;
    autoAdvanceNonceRef.current += 1;
  }, []);

  const handleStageMeta = useCallback((meta: { nextDemoStage?: string | null }) => {
    const nextStage = meta.nextDemoStage;
    if (typeof nextStage === 'string' && nextStage.trim()) {
      demoWalkthroughActiveRef.current = true;
      pendingNextStageRef.current = nextStage.trim();
      awaitingSpeechForStageRef.current = true;
      stageSpokeRef.current = false;
    } else if (nextStage === null) {
      demoWalkthroughActiveRef.current = false;
      pendingNextStageRef.current = null;
      awaitingSpeechForStageRef.current = false;
      stageSpokeRef.current = false;
    }
  }, []);

  const sendRef = useRef(send);
  sendRef.current = send;

  const ensureLiveAudioElement = useCallback((): HTMLAudioElement => {
    let el = liveAudioRef.current;
    if (!el) {
      el = document.createElement('audio');
      el.autoplay = true;
      (el as HTMLAudioElement & { playsInline?: boolean }).playsInline = true;
      el.setAttribute('playsinline', 'true');
      el.setAttribute('webkit-playsinline', 'true');
      el.hidden = true;
      el.muted = false;
      el.volume = 1;
      el.setAttribute('data-rachel-live-audio', 'true');
      liveAudioRef.current = el;
    }
    if (typeof document !== 'undefined' && document.body && !el.isConnected) {
      document.body.appendChild(el);
    }
    return el;
  }, []);

  const unlockAudioElement = useCallback((audio: HTMLAudioElement) => {
    try {
      audio.muted = false;
      audio.volume = 1;
      if (!audio.src || audio.paused) {
        const prevSrc = audio.src;
        if (!prevSrc) {
          audio.src = SILENT_WAV_DATA_URI;
          const playPromise = audio.play();
          if (playPromise) {
            playPromise
              .then(() => {
                if (!audio.srcObject && audio.src === SILENT_WAV_DATA_URI) {
                  audio.pause();
                  audio.removeAttribute('src');
                  audio.load();
                }
              })
              .catch(() => {
                // Browser may still allow playback on the live WebRTC stream shortly after
              });
          }
        }
      }
    } catch {
      // Ignore audio unlock errors in restricted environments
    }
  }, []);

  const pauseGuidedTour = useCallback(() => {}, []);
  const resumeGuidedTour = useCallback(() => {}, []);
  const nextGuidedTourChapter = useCallback(() => {}, []);
  const stopGuidedTour = useCallback(() => {}, []);

  useEffect(() => {
    let cancelled = false;
    fetch(`${apiBase}/voice/providers`, { credentials: 'same-origin' })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: { openai?: boolean } | null) => {
        if (!cancelled && data) {
          setAvailable(Boolean(data.openai));
        }
      })
      .catch(() => {
        // leave unavailable on network error
      });
    fetch(`${apiBase}/diagnostic-mode`, { credentials: 'same-origin' })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: { diagnostic_mode?: boolean; enabled?: boolean } | null) => {
        if (!cancelled && data) {
          setDiagnosticModeState(Boolean(data.diagnostic_mode ?? data.enabled));
        }
      })
      .catch(() => {
        // ignore
      });
    return () => {
      cancelled = true;
      conn.current?.stop();
    };
  }, [apiBase]);

  const getCurrentSessionId = useCallback((): string | undefined => {
    try {
      return localStorage.getItem('ui_agent_session') || undefined;
    } catch {
      return undefined;
    }
  }, []);

  const setDiagnosticMode = useCallback(
    async (enabled: boolean): Promise<boolean> => {
      const res = await fetch(`${apiBase}/diagnostic-mode`, {
        method: 'PATCH',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ diagnostic_mode: enabled, enabled }),
      });
      if (!res.ok) {
        const errBody = (await res.json().catch(() => ({}))) as { detail?: string };
        throw new Error(errBody.detail || `Failed to update diagnostic mode (HTTP ${res.status})`);
      }
      const data = (await res.json()) as { diagnostic_mode?: boolean; enabled?: boolean };
      const next = Boolean(data.diagnostic_mode ?? data.enabled ?? enabled);
      setDiagnosticModeState(next);
      recordRachelDiagEvent('diagnostic_mode_toggled', `enabled=${next}`);
      // Reconnect gpt-live-1 immediately if live voice is active so diagnostic voice instructions take effect
      if (conn.current) {
        const activeConn = conn.current;
        conn.current = null;
        activeConn.stop();
        window.setTimeout(() => {
          void startVoiceRef.current({ greet: false });
        }, 180);
      }
      return next;
    },
    [apiBase],
  );

  const runBackendDiagnosticReport = useCallback(async (): Promise<BackendDiagnosticReport | null> => {
    const res = await fetch(`${apiBase}/diagnostics/run`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        session_id: getCurrentSessionId(),
        include_tool_log: true,
        page_state: {
          path: typeof window !== 'undefined' ? `${window.location.pathname}${window.location.search}` : '/assistant',
        },
      }),
    });
    if (!res.ok) {
      const errBody = (await res.json().catch(() => ({}))) as { detail?: string };
      throw new Error(errBody.detail || `Backend diagnostics failed (HTTP ${res.status})`);
    }
    const report = (await res.json()) as BackendDiagnosticReport;
    setLastBackendDiagnosticReport(report);
    window.dispatchEvent(new CustomEvent('assistant-thread-updated'));
    return report;
  }, [apiBase, getCurrentSessionId]);

  useEffect(() => {
    const onDiagUpdate = (ev: Event) => {
      const detail = (ev as CustomEvent<{
        diagnostic_mode?: boolean;
        diagnostic_report?: BackendDiagnosticReport;
      }>).detail;
      if (!detail) return;
      if (typeof detail.diagnostic_mode === 'boolean') {
        setDiagnosticModeState(detail.diagnostic_mode);
      }
      if (detail.diagnostic_report && typeof detail.diagnostic_report === 'object') {
        setLastBackendDiagnosticReport(detail.diagnostic_report);
      }
    };
    window.addEventListener('ui-agent-diagnostic-update', onDiagUpdate);
    return () => window.removeEventListener('ui-agent-diagnostic-update', onDiagUpdate);
  }, []);

  // Track SPA route changes for client snapshot reporting
  useEffect(() => {
    const updateRoute = () => {
      const next = `${window.location.pathname}${window.location.search}`;
      setCurrentRoute((prev) => (prev === next ? prev : next));
    };
    window.addEventListener('popstate', updateRoute);
    const interval = window.setInterval(updateRoute, 1500);
    return () => {
      window.removeEventListener('popstate', updateRoute);
      window.clearInterval(interval);
    };
  }, []);

  // Debounced, non-blocking client-state snapshot sync to backend
  useEffect(() => {
    if (snapshotTimerRef.current !== null) {
      window.clearTimeout(snapshotTimerRef.current);
    }
    snapshotTimerRef.current = window.setTimeout(() => {
      snapshotTimerRef.current = null;
      void fetch(`${apiBase}/client-state`, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: getCurrentSessionId(),
          route: currentRoute,
          voice_state: state,
          webrtc_ice_state: webrtcIceState,
          wake_word_enabled: wakeEnabled,
          wake_word_listening: wakeListening,
          active_tour: tourActive,
          last_client_error: error || null,
        }),
      }).catch(() => {
        // non-blocking telemetry
      });
    }, 400);
    return () => {
      if (snapshotTimerRef.current !== null) {
        window.clearTimeout(snapshotTimerRef.current);
        snapshotTimerRef.current = null;
      }
    };
  }, [
    apiBase,
    currentRoute,
    state,
    webrtcIceState,
    wakeEnabled,
    wakeListening,
    tourActive,
    error,
    getCurrentSessionId,
  ]);

  const onDelegate = useCallback(
    async (text: string, reply: (content: string) => void) => {
      cancelAutoAdvance();
      if (!text) {
        reply("I didn't catch a request. Could you repeat that?");
        return;
      }
      setCaption('');
      const said = await sendRef.current(text, {
        source: 'voice',
        onMeta: handleStageMeta,
      });
      reply(said === null ? "I'm still working on the previous request." : said || 'Done.');
    },
    [cancelAutoAdvance, handleStageMeta],
  );

  const start = useCallback(
    async ({ greet = true, initialInstruction, onReady }: VoiceStartOptions = {}) => {
      if (conn.current) {
        onReady?.();
        return;
      }
      recordRachelDiagEvent('voice_start', `greet=${greet}, voice=${voice}`);
      const liveAudio = ensureLiveAudioElement();
      unlockAudioElement(liveAudio);
      setError('');
      setNotice('');
      setState('connecting');
      touch();

      try {
        conn.current = await startOpenAILive({
          apiBase,
          greet,
          initialInstruction,
          voice,
          audioElement: liveAudio,
          onReady,
          onDelegate,
          onError: setError,
          onCaption: (c) => {
            touch();
            setCaption(c);
            if (c.trim()) {
              cancelAutoAdvance();
            }
          },
          onStatus: (st) => {
            touch();
            setState(st);
            if (st === 'speaking' && awaitingSpeechForStageRef.current) {
              stageSpokeRef.current = true;
            } else if (
              st === 'listening' &&
              stageSpokeRef.current &&
              pendingNextStageRef.current
            ) {
              awaitingSpeechForStageRef.current = false;
              stageSpokeRef.current = false;
              if (autoAdvanceTimerRef.current !== null) {
                window.clearTimeout(autoAdvanceTimerRef.current);
                autoAdvanceTimerRef.current = null;
              }
              const nonce = autoAdvanceNonceRef.current;
              autoAdvanceTimerRef.current = window.setTimeout(() => {
                autoAdvanceTimerRef.current = null;
                if (!conn.current || nonce !== autoAdvanceNonceRef.current) return;
                const nextStage = pendingNextStageRef.current;
                if (!nextStage) return;
                pendingNextStageRef.current = null;
                void (async () => {
                  const said = await sendRef.current(
                    `Continue the demo walkthrough to stage ${nextStage}.`,
                    {
                      source: 'voice',
                      onMeta: (meta) => {
                        if (nonce === autoAdvanceNonceRef.current) {
                          handleStageMeta(meta);
                        }
                      },
                    },
                  );
                  if (!conn.current || nonce !== autoAdvanceNonceRef.current) return;
                  if (said && said.trim()) {
                    conn.current.speak(said);
                  }
                })();
              }, 2500);
            }
          },
          onIceState: (ice) => {
            setWebrtcIceState(ice);
          },
          onEnd: () => {
            cancelAutoAdvance();
            resetDemoSandboxIfActive();
            conn.current = null;
            setWebrtcIceState('closed');
            setState('off');
            setCaption('');
          },
        });
      } catch (e) {
        conn.current = null;
        setError(e instanceof Error ? e.message : 'Unable to start voice session');
        setState('off');
        onReady?.();
      }
    },
    [
      apiBase,
      voice,
      onDelegate,
      touch,
      ensureLiveAudioElement,
      unlockAudioElement,
      cancelAutoAdvance,
      handleStageMeta,
      resetDemoSandboxIfActive,
    ],
  );

  startVoiceRef.current = start;

  const startGuidedTour = useCallback(async () => {}, []);

  const stop = useCallback(() => {
    cancelAutoAdvance();
    resetDemoSandboxIfActive();
    recordRachelDiagEvent('voice_stop');
    conn.current?.stop();
  }, [cancelAutoAdvance, resetDemoSandboxIfActive]);

  const toggle = useCallback(() => {
    if (conn.current) {
      stop();
    } else {
      void start({ greet: true });
    }
  }, [start, stop]);

  useEffect(() => {
    if (!wakeEnabled || state !== 'off' || tourActive || !available || !wakeSupported()) {
      setWakeListening(false);
      return undefined;
    }
    const stopWake = startWakeListener(
      wakePhrase,
      () => {
        recordRachelDiagEvent('wake_heard', wakePhrase);
        wakeExplicitToggleRef.current = false;
        setWakeHint('');
        void start({ greet: true });
      },
      (msg) => {
        recordRachelDiagEvent('wake_error', msg);
        setWakeListening(false);
        if (wakeExplicitToggleRef.current) {
          wakeExplicitToggleRef.current = false;
          setError(msg);
          setWakeEnabledPersisted(false);
        } else {
          setWakeHint(
            `Tap the mic once or re-toggle Wake Word to allow hands-free “${wakePhrase}” listening.`,
          );
        }
      },
    );
    setWakeListening(true);
    setWakeHint('');
    return () => {
      stopWake();
      setWakeListening(false);
    };
  }, [wakeEnabled, wakePhrase, state, tourActive, available, start, setWakeEnabledPersisted]);

  useEffect(() => {
    if (busy || tourActive) touch();
  }, [busy, tourActive, touch]);

  const keepScreenAwake = state !== 'off';

  useEffect(() => {
    if (!wakeLockRef.current) {
      wakeLockRef.current = createScreenWakeLockController();
    }
    if (keepScreenAwake) {
      wakeLockRef.current.acquire('rachel_active');
    } else {
      wakeLockRef.current.release();
    }
  }, [keepScreenAwake]);

  useEffect(() => {
    return () => {
      cancelAutoAdvance();
      wakeLockRef.current?.release();
      wakeLockRef.current = null;
      if (liveAudioRef.current) {
        try {
          liveAudioRef.current.pause();
          liveAudioRef.current.srcObject = null;
          liveAudioRef.current.remove();
        } catch {
          // ignore
        }
        liveAudioRef.current = null;
      }
    };
  }, [cancelAutoAdvance]);

  useEffect(() => {
    if (state === 'off' || state === 'connecting' || tourActive || !sleepAfter) {
      setIdleLeft(null);
      return undefined;
    }
    const timer = window.setInterval(() => {
      if (busy || tourActive) touch();
      const left = Math.ceil(sleepAfter - (Date.now() - lastActive.current) / 1000);
      setIdleLeft(left);
      if (left <= 0) {
        window.clearInterval(timer);
        conn.current?.stop();
        setNotice(
          wakeEnabled
            ? `Rachel went to sleep. Say “${wakePhrase}” to wake her.`
            : 'Rachel went to sleep after inactivity.',
        );
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [state, sleepAfter, busy, tourActive, touch, wakeEnabled, wakePhrase]);

  const value: VoiceContextValue = {
    apiBase,
    available,
    voice,
    setVoice,
    sleepAfter,
    setSleepAfter,
    idleLeft,
    notice,
    state,
    caption,
    error,
    start,
    startGuidedTour,
    pauseGuidedTour,
    resumeGuidedTour,
    nextGuidedTourChapter,
    stopGuidedTour,
    tourActive,
    tourState,
    tourDemoStage,
    demoTypedAnswer,
    stop,
    toggle,
    active: state !== 'off',
    wakeEnabled,
    setWakeEnabled,
    wakePhrase,
    setWakePhrase,
    wakeListening,
    wakeHint,
    wakeSupported: wakeSupported(),
    providerLabel: 'Rachel · GPT-Live',
    diagnosticsOpen,
    diagnosticsAutoRun,
    diagnosticsRunNonce,
    openDiagnostics,
    closeDiagnostics,
    diagnosticMode,
    setDiagnosticMode,
    lastBackendDiagnosticReport,
    runBackendDiagnosticReport,
  };

  return <VoiceCtx.Provider value={value}>{children}</VoiceCtx.Provider>;
}
