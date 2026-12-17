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
import { isDiagnosticModeRequest, recordRachelDiagEvent } from './diagnostics';
import { GUIDED_TOUR_CHAPTERS, isGuidedTourRequest } from './guidedTour';
import { startOpenAILive, type OpenAILiveConnection } from './openaiLive';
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
  totalChapters: GUIDED_TOUR_CHAPTERS.length,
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

type TtsPlayOutcome = 'completed' | 'skipped' | 'aborted';

export function VoiceProvider({
  children,
  apiBase = '/api/ui-agent',
}: {
  children: ReactNode;
  apiBase?: string;
}) {
  const { send, busy, role, navigateAndPoint, clearPointer } = useAgent();
  const [available, setAvailable] = useState(false);
  const [tourState, setTourState] = useState<GuidedTourState>(INITIAL_TOUR_STATE);
  const tourActive = tourState.active;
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
  const wakeExplicitToggleRef = useRef(false);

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
  const tourAbortRef = useRef<AbortController | null>(null);
  const tourNextResolverRef = useRef<(() => void) | null>(null);
  const tourAudioRef = useRef<HTMLAudioElement | null>(null);
  const greetingAudioRef = useRef<HTMLAudioElement | null>(null);
  const greetingCacheRef = useRef<Map<string, string>>(new Map());
  const greetingInFlightRef = useRef<Map<string, Promise<string>>>(new Map());

  const sendRef = useRef(send);
  sendRef.current = send;
  const navigateAndPointRef = useRef(navigateAndPoint);
  navigateAndPointRef.current = navigateAndPoint;
  const clearPointerRef = useRef(clearPointer);
  clearPointerRef.current = clearPointer;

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
    async (text: string, selectedVoice: string, signal?: AbortSignal): Promise<string> => {
      const t0 = performance.now();
      recordRachelDiagEvent('tts_fetch_start', `${text.length} chars, voice=${selectedVoice}`);
      try {
        const res = await fetch(`${apiBase}/voice/tts`, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text, voice: selectedVoice }),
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

  const playTtsUrl = useCallback(
    (url: string, signal: AbortSignal): Promise<TtsPlayOutcome> => {
      if (signal.aborted) {
        return Promise.resolve('aborted');
      }
      const audio = ensureAudioElement(tourAudioRef);
      return new Promise<TtsPlayOutcome>((resolve, reject) => {
        let settled = false;

        const cleanupListeners = () => {
          audio.onended = null;
          audio.onerror = null;
          signal.removeEventListener('abort', onAbort);
          if (tourNextResolverRef.current === onNext) {
            tourNextResolverRef.current = null;
          }
        };

        const finish = (outcome: TtsPlayOutcome) => {
          if (settled) return;
          settled = true;
          cleanupListeners();
          resolve(outcome);
        };

        const fail = (err: Error) => {
          if (settled) return;
          settled = true;
          cleanupListeners();
          reject(err);
        };

        const onAbort = () => {
          try {
            audio.pause();
            audio.currentTime = 0;
          } catch {
            // ignore
          }
          finish('aborted');
        };

        const onNext = () => {
          try {
            audio.pause();
            audio.currentTime = 0;
          } catch {
            // ignore
          }
          finish('skipped');
        };

        tourNextResolverRef.current = onNext;
        signal.addEventListener('abort', onAbort, { once: true });

        audio.onended = () => {
          recordRachelDiagEvent('audio_play_ended', 'tour');
          finish('completed');
        };
        audio.onerror = () => {
          const mediaErr = audio.error;
          const detail = `MediaError(code=${mediaErr?.code ?? 'unknown'}): ${mediaErr?.message || 'Audio playback failed during Guided Tour.'}`;
          recordRachelDiagEvent('audio_play_error', `tour: ${detail}`);
          fail(new Error(detail));
        };

        audio.src = url;
        audio.currentTime = 0;
        recordRachelDiagEvent('audio_play_start', 'tour');
        const playPromise = audio.play();
        if (playPromise) {
          playPromise.catch((err: unknown) => {
            if (settled) return;
            const formatted =
              err instanceof Error ? `${err.name}: ${err.message}` : String(err ?? 'Playback blocked');
            recordRachelDiagEvent('audio_play_error', `tour: ${formatted}`);
            fail(
              err instanceof Error
                ? new Error(`Audio playback blocked: ${formatted}`)
                : new Error('Audio playback was blocked by the browser.'),
            );
          });
        }
      });
    },
    [ensureAudioElement],
  );

  const pauseGuidedTour = useCallback(() => {
    const audio = tourAudioRef.current;
    if (audio && !audio.paused) {
      try {
        audio.pause();
      } catch {
        // ignore
      }
    }
    setTourState((prev) => (prev.active ? { ...prev, paused: true } : prev));
  }, []);

  const resumeGuidedTour = useCallback(() => {
    const audio = tourAudioRef.current;
    if (audio && audio.paused && audio.src) {
      void audio.play().catch((err: unknown) => {
        setError(err instanceof Error ? err.message : 'Unable to resume tour audio.');
      });
    }
    setTourState((prev) => (prev.active ? { ...prev, paused: false } : prev));
  }, []);

  const nextGuidedTourChapter = useCallback(() => {
    setTourState((prev) => (prev.active ? { ...prev, paused: false } : prev));
    if (tourNextResolverRef.current) {
      const fn = tourNextResolverRef.current;
      tourNextResolverRef.current = null;
      fn();
    }
  }, []);

  const stopGuidedTour = useCallback(() => {
    if (tourAbortRef.current) {
      recordRachelDiagEvent('tour_abort', 'user_stop');
      tourAbortRef.current.abort();
      tourAbortRef.current = null;
    }
    tourNextResolverRef.current = null;
    if (tourAudioRef.current) {
      try {
        tourAudioRef.current.pause();
        tourAudioRef.current.removeAttribute('src');
        tourAudioRef.current.load();
      } catch {
        // ignore
      }
    }
    setTourState(INITIAL_TOUR_STATE);
    clearPointerRef.current();
    if (!conn.current) {
      setState('off');
    }
  }, []);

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
    return () => {
      cancelled = true;
      tourAbortRef.current?.abort();
      tourAbortRef.current = null;
      tourNextResolverRef.current = null;
      if (tourAudioRef.current) {
        try {
          tourAudioRef.current.pause();
        } catch {
          // ignore
        }
      }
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

  const startGuidedTourRef = useRef<() => Promise<void>>(async () => {});

  const onDelegate = useCallback(
    async (text: string, reply: (content: string) => void) => {
      if (!text) {
        reply("I didn't catch a request. Could you repeat that?");
        return;
      }
      setCaption('');
      if (isDiagnosticModeRequest(text)) {
        openDiagnostics(true);
        reply('Opening Diagnostic Mode now and running all checks.');
        return;
      }
      if (isGuidedTourRequest(text)) {
        reply('Starting the guided tour now.');
        void startGuidedTourRef.current();
        return;
      }
      const said = await sendRef.current(text, { source: 'voice' });
      reply(said === null ? "I'm still working on the previous request." : said || 'Done.');
    },
    [openDiagnostics],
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
          onEnd: () => {
            stopGreetingAudio();
            conn.current = null;
            if (!tourAbortRef.current) {
              setState('off');
            }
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

  const startGuidedTour = useCallback(async () => {
    // Synchronously unlock audio element on user click gesture
    recordRachelDiagEvent('tour_start', `${GUIDED_TOUR_CHAPTERS.length} chapters, voice=${voice}`);
    unlockAudioElement(tourAudioRef);
    stopGreetingAudio();

    // Stop live voice cleanly first so the mic never talks over or interrupts the tour
    if (conn.current) {
      const activeConn = conn.current;
      conn.current = null;
      activeConn.stop();
    }

    if (tourAbortRef.current) {
      tourAbortRef.current.abort();
    }
    const ac = new AbortController();
    tourAbortRef.current = ac;

    setError('');
    setNotice('');
    touch();

    const waitCancellable = (ms: number) =>
      new Promise<void>((resolve) => {
        if (ac.signal.aborted) {
          resolve();
          return;
        }
        const t = window.setTimeout(() => {
          ac.signal.removeEventListener('abort', onAbort);
          resolve();
        }, ms);
        const onAbort = () => {
          window.clearTimeout(t);
          resolve();
        };
        ac.signal.addEventListener('abort', onAbort, { once: true });
      });

    let completedNaturally = false;
    let prefetchedPromise: Promise<string> | null = null;

    try {
      for (let i = 0; i < GUIDED_TOUR_CHAPTERS.length; i++) {
        if (ac.signal.aborted) break;
        const chapter = GUIDED_TOUR_CHAPTERS[i];
        touch();

        setTourState({
          active: true,
          chapterIndex: i,
          totalChapters: GUIDED_TOUR_CHAPTERS.length,
          title: chapter.title,
          subtitle: chapter.spokenScript,
          paused: false,
          loading: true,
        });

        const audioPromise =
          prefetchedPromise ?? fetchTtsAudioBlob(chapter.spokenScript, voice, ac.signal);
        prefetchedPromise = null;

        let audioUrl: string | null = null;
        try {
          recordRachelDiagEvent('tour_chapter_nav', `${i + 1}/${GUIDED_TOUR_CHAPTERS.length} ${chapter.path}`);
          const [resolvedUrl] = await Promise.all([
            audioPromise,
            navigateAndPointRef.current(chapter.path, chapter.targetSelectors, chapter.pointerLabel),
          ]);
          audioUrl = resolvedUrl;

          if (ac.signal.aborted) {
            break;
          }

          // Pre-fetch next chapter audio in the background while current chapter plays
          if (i + 1 < GUIDED_TOUR_CHAPTERS.length) {
            const nextChapter = GUIDED_TOUR_CHAPTERS[i + 1];
            prefetchedPromise = fetchTtsAudioBlob(nextChapter.spokenScript, voice, ac.signal);
            prefetchedPromise.catch(() => {
              // Handled when awaited or ignored if aborted
            });
          }

          setTourState((prev) => (prev.active ? { ...prev, loading: false, paused: false } : prev));
          setState('speaking');
          touch();

          recordRachelDiagEvent('tour_chapter_play', `${i + 1}/${GUIDED_TOUR_CHAPTERS.length} ${chapter.title}`);
          const outcome = await playTtsUrl(audioUrl, ac.signal);
          touch();
          recordRachelDiagEvent('tour_chapter_done', `${i + 1}/${GUIDED_TOUR_CHAPTERS.length} outcome=${outcome}`);

          if (outcome === 'aborted') {
            break;
          }
          if (outcome === 'completed' && i < GUIDED_TOUR_CHAPTERS.length - 1 && !ac.signal.aborted) {
            await waitCancellable(350);
          }
        } finally {
          if (audioUrl) {
            URL.revokeObjectURL(audioUrl);
          }
        }

        if (i === GUIDED_TOUR_CHAPTERS.length - 1 && !ac.signal.aborted) {
          completedNaturally = true;
        }
      }
    } catch (err) {
      if (!ac.signal.aborted) {
        const msg = err instanceof Error ? `${err.name}: ${err.message}` : String(err);
        recordRachelDiagEvent('tour_error', msg);
        setError(err instanceof Error ? err.message : 'Guided Tour audio failed.');
      }
    } finally {
      // Revoke any prefetched blob URL that wasn't consumed
      if (prefetchedPromise) {
        void prefetchedPromise
          .then((unusedUrl) => {
            URL.revokeObjectURL(unusedUrl);
          })
          .catch(() => {
            // ignore
          });
      }
      if (tourAbortRef.current === ac) {
        tourAbortRef.current = null;
      }
      tourNextResolverRef.current = null;
      if (tourAudioRef.current) {
        try {
          tourAudioRef.current.pause();
          tourAudioRef.current.removeAttribute('src');
          tourAudioRef.current.load();
        } catch {
          // ignore
        }
      }
      setTourState(INITIAL_TOUR_STATE);
      clearPointerRef.current();
      if (!conn.current) {
        setState('off');
      }
    }

    if (completedNaturally && available) {
      void start({ greet: false });
    }
  }, [
    available,
    voice,
    touch,
    unlockAudioElement,
    stopGreetingAudio,
    fetchTtsAudioBlob,
    playTtsUrl,
    start,
  ]);

  startGuidedTourRef.current = startGuidedTour;

  const stop = useCallback(() => {
    recordRachelDiagEvent('voice_stop');
    stopGuidedTour();
    stopGreetingAudio();
    conn.current?.stop();
  }, [stopGuidedTour, stopGreetingAudio]);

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
  };

  return <VoiceCtx.Provider value={value}>{children}</VoiceCtx.Provider>;
}
