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
  const { send, busy, role } = useAgent();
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
  const greetingAudioRef = useRef<HTMLAudioElement | null>(null);
  const greetingCacheRef = useRef<Map<string, string>>(new Map());
  const greetingInFlightRef = useRef<Map<string, Promise<string>>>(new Map());

  const sendRef = useRef(send);
  sendRef.current = send;

  const ensureAudioElement = useCallback((ref: { current: HTMLAudioElement | null }): HTMLAudioElement => {
    if (!ref.current) {
      const el = new Audio();
      el.preload = 'auto';
      ref.current = el;
    }
    return ref.current;
  }, []);

  const unlockAudioElement = useCallback(
    (ref: { current: HTMLAudioElement | null }) => {
      try {
        const audio = ensureAudioElement(ref);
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
                  if (audio.src === SILENT_WAV_DATA_URI) {
                    audio.pause();
                    audio.removeAttribute('src');
                    audio.load();
                  }
                })
                .catch(() => {
                  // Browser may still allow playback on the real TTS URL shortly after
                });
            }
          }
        }
      } catch {
        // Ignore audio unlock errors in restricted environments
      }
    },
    [ensureAudioElement],
  );

  const fetchTtsAudioBlob = useCallback(
    async (
      text: string,
      selectedVoice: string,
      signal?: AbortSignal,
      instructions?: string,
    ): Promise<string> => {
      const t0 = performance.now();
      recordRachelDiagEvent('tts_fetch_start', `${text.length} chars, voice=${selectedVoice}`);
      try {
        const res = await fetch(`${apiBase}/voice/tts`, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            text,
            voice: selectedVoice,
            ...(instructions ? { instructions } : {}),
          }),
          signal,
        });
        if (!res.ok) {
          let detail = `Voice audio failed (${res.status})`;
          try {
            const errBody = (await res.json()) as { detail?: string };
            if (errBody?.detail) detail = errBody.detail;
          } catch {
            // ignore non-JSON error body
          }
          recordRachelDiagEvent('tts_fetch_error', detail);
          throw new Error(detail);
        }
        const blob = await res.blob();
        if (!blob || blob.size === 0) {
          recordRachelDiagEvent('tts_fetch_error', 'Empty TTS audio blob');
          throw new Error('Voice audio returned an empty response.');
        }
        const ms = Math.round(performance.now() - t0);
        recordRachelDiagEvent('tts_fetch_ok', `${blob.size} bytes in ${ms}ms`);
        return URL.createObjectURL(blob);
      } catch (err) {
        if (!(err instanceof Error && err.name === 'AbortError')) {
          const msg = err instanceof Error ? `${err.name}: ${err.message}` : String(err);
          recordRachelDiagEvent('tts_fetch_error', msg);
        }
        throw err;
      }
    },
    [apiBase],
  );

  const getOrFetchGreetingUrl = useCallback(
    (targetRole: 'user' | 'admin', selectedVoice: string): Promise<string> => {
      const cacheKey = `${targetRole}:${selectedVoice}`;
      const cached = greetingCacheRef.current.get(cacheKey);
      if (cached) {
        return Promise.resolve(cached);
      }
      const inFlight = greetingInFlightRef.current.get(cacheKey);
      if (inFlight) {
        return inFlight;
      }
      const greetingText =
        targetRole === 'user'
          ? "Hey Tori, it's Rachel — what do you need?"
          : 'Hi, Rachel here — how can I help?';
      const p = fetchTtsAudioBlob(greetingText, selectedVoice)
        .then((url) => {
          greetingCacheRef.current.set(cacheKey, url);
          return url;
        })
        .finally(() => {
          greetingInFlightRef.current.delete(cacheKey);
        });
      greetingInFlightRef.current.set(cacheKey, p);
      return p;
    },
    [fetchTtsAudioBlob],
  );

  const stopGreetingAudio = useCallback(() => {
    const el = greetingAudioRef.current;
    if (!el) return;
    try {
      el.pause();
      el.currentTime = 0;
    } catch {
      // ignore
    }
  }, []);

  const pauseGuidedTour = useCallback(() => {}, []);
  const resumeGuidedTour = useCallback(() => {}, []);
  const nextGuidedTourChapter = useCallback(() => {}, []);
  const stopGuidedTour = useCallback(() => {}, []);

  useEffect(() => {
    let cancelled = false;
    const greetingCache = greetingCacheRef.current;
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
      if (greetingAudioRef.current) {
        try {
          greetingAudioRef.current.pause();
        } catch {
          // ignore
        }
      }
      greetingCache.forEach((url) => URL.revokeObjectURL(url));
      greetingCache.clear();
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
      if (!text) {
        reply("I didn't catch a request. Could you repeat that?");
        return;
      }
      setCaption('');
      const said = await sendRef.current(text, { source: 'voice' });
      reply(said === null ? "I'm still working on the previous request." : said || 'Done.');
    },
    [],
  );

  const start = useCallback(
    async ({ greet = true, initialInstruction, onReady }: VoiceStartOptions = {}) => {
      if (conn.current) {
        onReady?.();
        return;
      }
      recordRachelDiagEvent('voice_start', `greet=${greet}, voice=${voice}`);
      if (greet) {
        unlockAudioElement(greetingAudioRef);
      }
      setError('');
      setNotice('');
      setState('connecting');
      touch();

      const greetingPromise = greet
        ? getOrFetchGreetingUrl(role, voice).catch(() => null)
        : Promise.resolve(null);

      try {
        conn.current = await startOpenAILive({
          apiBase,
          greet: false,
          initialInstruction,
          voice,
          onReady: () => {
            onReady?.();
            if (greet) {
              void greetingPromise.then((url) => {
                if (!url || !conn.current) return;
                const el = ensureAudioElement(greetingAudioRef);
                el.src = url;
                el.currentTime = 0;
                touch();
                setState('speaking');
                el.onended = () => {
                  recordRachelDiagEvent('audio_play_ended', 'greeting');
                  if (conn.current) {
                    setState('listening');
                  }
                };
                el.onerror = () => {
                  const mediaErr = el.error;
                  recordRachelDiagEvent(
                    'audio_play_error',
                    `greeting: MediaError(code=${mediaErr?.code ?? 'unknown'}): ${mediaErr?.message || 'playback error'}`,
                  );
                  if (conn.current) {
                    setState('listening');
                  }
                };
                recordRachelDiagEvent('audio_play_start', 'greeting');
                void el.play().catch((playErr: unknown) => {
                  const msg =
                    playErr instanceof Error ? `${playErr.name}: ${playErr.message}` : String(playErr);
                  recordRachelDiagEvent('audio_play_error', `greeting: ${msg}`);
                  if (conn.current) {
                    setState('listening');
                  }
                });
              });
            }
          },
          onDelegate,
          onError: setError,
          onCaption: (c) => {
            touch();
            setCaption(c);
          },
          onStatus: (st) => {
            touch();
            setState(st);
          },
          onIceState: (ice) => {
            setWebrtcIceState(ice);
          },
          onEnd: () => {
            stopGreetingAudio();
            conn.current = null;
            setWebrtcIceState('closed');
            setState('off');
            setCaption('');
          },
        });
      } catch (e) {
        stopGreetingAudio();
        conn.current = null;
        setError(e instanceof Error ? e.message : 'Unable to start voice session');
        setState('off');
        onReady?.();
      }
    },
    [
      apiBase,
      voice,
      role,
      onDelegate,
      touch,
      unlockAudioElement,
      getOrFetchGreetingUrl,
      ensureAudioElement,
      stopGreetingAudio,
    ],
  );

  startVoiceRef.current = start;

  const startGuidedTour = useCallback(async () => {}, []);

  const stop = useCallback(() => {
    recordRachelDiagEvent('voice_stop');
    stopGreetingAudio();
    conn.current?.stop();
  }, [stopGreetingAudio]);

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
      wakeLockRef.current?.release();
      wakeLockRef.current = null;
    };
  }, []);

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
