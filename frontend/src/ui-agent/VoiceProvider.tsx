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

export interface VoiceStartOptions {
  greet?: boolean;
  initialInstruction?: string;
  onReady?: () => void;
}

export interface VoiceContextValue {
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
  stopGuidedTour: () => void;
  tourActive: boolean;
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
}

const VoiceCtx = createContext<VoiceContextValue | null>(null);

export const useVoice = (): VoiceContextValue => {
  const ctx = useContext(VoiceCtx);
  if (!ctx) throw new Error('useVoice must be used inside UiAgentProvider');
  return ctx;
};

const RACHEL_WAKE_MIGRATION_KEY = 'ui_agent_wake_migrated_rachel_v1';

const FULL_GUIDED_TOUR_PROMPT =
  'Give me a full guided tour of the entire app — walk me through Bookings and Availability, Daily Tally, Arrivals and overlapping bookings, and the Assistant page including Bird in the Hand, Smart Ripple, Quiet Hours, Arrival Validation, and all notification rules.';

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
  const { send, busy, navigateAndPoint, clearPointer } = useAgent();
  const [available, setAvailable] = useState(false);
  const [tourActive, setTourActive] = useState(false);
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
  const wakeExplicitToggleRef = useRef(false);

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
  const sendRef = useRef(send);
  sendRef.current = send;
  const navigateAndPointRef = useRef(navigateAndPoint);
  navigateAndPointRef.current = navigateAndPoint;
  const clearPointerRef = useRef(clearPointer);
  clearPointerRef.current = clearPointer;

  const stopGuidedTour = useCallback(() => {
    if (tourAbortRef.current) {
      tourAbortRef.current.abort();
      tourAbortRef.current = null;
    }
    setTourActive(false);
    clearPointerRef.current();
  }, []);

  const runGuidedTourOnActiveConnection = useCallback(async () => {
    if (!conn.current) return;
    if (tourAbortRef.current) {
      tourAbortRef.current.abort();
    }
    const ac = new AbortController();
    tourAbortRef.current = ac;
    setTourActive(true);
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

    try {
      for (let i = 0; i < GUIDED_TOUR_CHAPTERS.length; i++) {
        if (ac.signal.aborted || !conn.current) break;
        const chapter = GUIDED_TOUR_CHAPTERS[i];
        touch();
        await navigateAndPointRef.current(chapter.path, chapter.targetSelectors, chapter.label);
        if (ac.signal.aborted || !conn.current) break;

        const outcome = await conn.current.speakAndWait(chapter.instruction, {
          signal: ac.signal,
        });
        touch();
        if (outcome === 'interrupted' || outcome === 'aborted') {
          break;
        }
        if (i < GUIDED_TOUR_CHAPTERS.length - 1 && !ac.signal.aborted) {
          await waitCancellable(400);
        }
      }
    } finally {
      if (tourAbortRef.current === ac) {
        tourAbortRef.current = null;
      }
      setTourActive(false);
      clearPointerRef.current();
    }
  }, [touch]);

  const runGuidedTourRef = useRef(runGuidedTourOnActiveConnection);
  runGuidedTourRef.current = runGuidedTourOnActiveConnection;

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
    return () => {
      cancelled = true;
      tourAbortRef.current?.abort();
      tourAbortRef.current = null;
      conn.current?.stop();
    };
  }, [apiBase]);

  const onDelegate = useCallback(async (text: string, reply: (content: string) => void) => {
    if (!text) {
      reply("I didn't catch a request. Could you repeat that?");
      return;
    }
    setCaption('');
    if (isGuidedTourRequest(text)) {
      reply("Starting the guided tour now — stay quiet for a second while I open Bookings.");
      void runGuidedTourRef.current();
      return;
    }
    const said = await sendRef.current(text, { source: 'voice' });
    reply(said === null ? "I'm still working on the previous request." : said || 'Done.');
  }, []);

  const start = useCallback(
    async ({ greet = false, initialInstruction, onReady }: VoiceStartOptions = {}) => {
      if (conn.current) {
        onReady?.();
        return;
      }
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
          onReady,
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
            if (tourAbortRef.current) {
              tourAbortRef.current.abort();
              tourAbortRef.current = null;
            }
            setTourActive(false);
            clearPointerRef.current();
            conn.current = null;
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
    [apiBase, voice, onDelegate, touch],
  );

  const startGuidedTour = useCallback(async () => {
    if (available && !conn.current) {
      let resolveReady: (() => void) | null = null;
      const readyPromise = new Promise<void>((resolve) => {
        resolveReady = resolve;
      });
      await start({
        onReady: () => resolveReady?.(),
      });
      if (conn.current) {
        await Promise.race([
          readyPromise,
          new Promise<void>((resolve) => window.setTimeout(resolve, 8000)),
        ]);
      }
    }

    if (conn.current) {
      await runGuidedTourRef.current();
      return;
    }

    await sendRef.current(FULL_GUIDED_TOUR_PROMPT, { source: 'assistant_page' });
  }, [available, start]);

  const stop = useCallback(() => {
    stopGuidedTour();
    conn.current?.stop();
  }, [stopGuidedTour]);

  const toggle = useCallback(() => {
    if (conn.current) {
      stop();
    } else {
      void start();
    }
  }, [start, stop]);

  useEffect(() => {
    if (!wakeEnabled || state !== 'off' || !available || !wakeSupported()) {
      setWakeListening(false);
      return undefined;
    }
    const stopWake = startWakeListener(
      wakePhrase,
      () => {
        wakeExplicitToggleRef.current = false;
        setWakeHint('');
        void start({ greet: true });
      },
      (msg) => {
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
  }, [wakeEnabled, wakePhrase, state, available, start, setWakeEnabledPersisted]);

  useEffect(() => {
    if (busy || tourActive) touch();
  }, [busy, tourActive, touch]);

  useEffect(() => {
    if (state === 'off' || state === 'connecting' || !sleepAfter) {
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
    stopGuidedTour,
    tourActive,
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
  };

  return <VoiceCtx.Provider value={value}>{children}</VoiceCtx.Provider>;
}
