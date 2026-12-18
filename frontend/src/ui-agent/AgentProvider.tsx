import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { scanPage, type RouteInfo } from './scanner';
import { createExecutor, realClick, type ActionResult, type ExecutorUi } from './executor';
import { streamChat } from './stream';
import { VoiceProvider } from './VoiceProvider';
import './ui-agent.css';

export type AgentSpeed = 'slow' | 'realistic' | 'fast';
export type UiAgentRole = 'user' | 'admin';

export const SPEEDS: Record<AgentSpeed, number> = {
  slow: 1.8,
  realistic: 1,
  fast: 0.4,
};

export interface CursorState {
  x: number;
  y: number;
  visible: boolean;
  pulse: boolean;
}

export interface HighlightState {
  x: number;
  y: number;
  w: number;
  h: number;
  label?: string;
}

export type AgentSendSource = 'voice' | 'assistant_page' | 'widget';

export interface AgentMessageItem {
  id?: string;
  role: 'user' | 'agent' | 'error';
  text: string;
  source?: AgentSendSource | 'text';
}

export interface AgentLogItem {
  t: string;
  text: string;
  ok: boolean;
}

export interface AgentSendOptions {
  source?: AgentSendSource | 'text';
  onStepSay?: (say: string) => void;
  onSpeakStep?: (text: string) => Promise<'completed' | 'interrupted' | 'aborted'>;
  onMeta?: (meta: { demoSandboxActive?: boolean }) => void;
}

export interface TourStepOptions {
  path?: string;
  clickSelectors?: string[];
  pointSelectors?: string[];
  pointerLabel?: string;
}

export interface AgentContextValue {
  send: (text: string, opts?: AgentSendOptions) => Promise<string | null>;
  stop: () => void;
  reset: () => void;
  navigateAndPoint: (path: string, targetSelectors: string[], label: string) => Promise<void>;
  performTourStep: (opts: TourStepOptions) => Promise<void>;
  clearPointer: () => void;
  /** Number of visible interactive elements found by the DOM scanner right now. */
  getVisibleElementCount: () => number;
  busy: boolean;
  status: string;
  messages: AgentMessageItem[];
  logs: AgentLogItem[];
  speed: AgentSpeed;
  setSpeed: (s: AgentSpeed) => void;
  role: UiAgentRole;
  cursor: CursorState;
  highlight: HighlightState | null;
}

const MAX_STEPS = 12;
const MAX_VOICE_SUMMARY_CHARS = 1750;

function truncateSentenceBounded(text: string, maxLen = MAX_VOICE_SUMMARY_CHARS): string {
  const cleaned = text.trim();
  if (cleaned.length <= maxLen) return cleaned;
  const slice = cleaned.slice(0, maxLen);
  const lastSentenceEnd = Math.max(
    slice.lastIndexOf('. '),
    slice.lastIndexOf('! '),
    slice.lastIndexOf('? '),
    slice.lastIndexOf('.\n'),
  );
  if (lastSentenceEnd > maxLen * 0.5) {
    return slice.slice(0, lastSentenceEnd + 1).trim();
  }
  const lastSpace = slice.lastIndexOf(' ');
  if (lastSpace > maxLen * 0.6) {
    return `${slice.slice(0, lastSpace).trim()}…`;
  }
  return `${slice.slice(0, maxLen - 1).trim()}…`;
}

const AgentCtx = createContext<AgentContextValue | null>(null);

export const useAgent = (): AgentContextValue => {
  const ctx = useContext(AgentCtx);
  if (!ctx) throw new Error('useAgent must be used inside UiAgentProvider');
  return ctx;
};

const createSessionId = (): string => {
  const id = `s-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
  try {
    localStorage.setItem('ui_agent_session', id);
  } catch {
    // ignore
  }
  return id;
};

const loadSessionId = (): string => {
  try {
    return localStorage.getItem('ui_agent_session') || createSessionId();
  } catch {
    return createSessionId();
  }
};

export interface UiAgentProviderProps {
  children: ReactNode;
  apiBase?: string;
  routes?: RouteInfo[];
  onNavigate: (path: string) => void;
  role?: UiAgentRole;
  contentSelector?: string;
}

export function AgentProvider({
  children,
  apiBase = '/api/ui-agent',
  routes = [],
  onNavigate,
  role = 'admin',
  contentSelector = 'main',
}: UiAgentProviderProps) {
  const [cursor, setCursor] = useState<CursorState>({
    x: typeof window !== 'undefined' ? window.innerWidth / 2 : 200,
    y: 120,
    visible: false,
    pulse: false,
  });
  const [highlight, setHighlight] = useState<HighlightState | null>(null);
  const [status, setStatus] = useState('IDLE');
  const [messages, setMessages] = useState<AgentMessageItem[]>([]);
  const [logs, setLogs] = useState<AgentLogItem[]>([]);
  const [busy, setBusy] = useState(false);
  const [speed, setSpeed] = useState<AgentSpeed>('realistic');

  const sessionRef = useRef<string>(loadSessionId());
  const abortRef = useRef(false);
  const busyRef = useRef(false);
  const speedRef = useRef(1);
  speedRef.current = SPEEDS[speed];
  const t0 = useRef(Date.now());
  const onNavigateRef = useRef(onNavigate);
  onNavigateRef.current = onNavigate;

  const log = useCallback((text: string, ok = true) => {
    setLogs((prev) => [
      ...prev.slice(-80),
      { t: ((Date.now() - t0.current) / 1000).toFixed(1), text, ok },
    ]);
  }, []);

  const ui = useMemo<ExecutorUi>(
    () => ({
      point: (el, label) => {
        const r = el.getBoundingClientRect();
        setCursor((c) => ({
          ...c,
          visible: true,
          x: r.left + Math.min(r.width / 2, 60),
          y: r.top + r.height / 2,
        }));
        setHighlight({ x: r.left, y: r.top, w: r.width, h: r.height, label });
      },
      clickPulse: () => {
        setCursor((c) => ({ ...c, pulse: true }));
        window.setTimeout(() => setCursor((c) => ({ ...c, pulse: false })), 450);
      },
      hide: () => setHighlight(null),
      status: setStatus,
      speed: () => speedRef.current,
      aborted: () => abortRef.current,
    }),
    [],
  );

  const navigateCb = useCallback((path: string) => {
    onNavigateRef.current(path);
  }, []);

  const execute = useMemo(() => createExecutor({ ui, navigate: navigateCb }), [ui, navigateCb]);
  const snapshot = useCallback(
    () => scanPage({ routes, contentSelector }),
    [routes, contentSelector],
  );

  const send = useCallback(
    async (
      text: string,
      { source = 'widget', onStepSay, onSpeakStep, onMeta }: AgentSendOptions = {},
    ) => {
      if (busyRef.current || !text.trim()) return null;
      const apiSource: AgentSendSource = source === 'text' ? 'widget' : source;
      busyRef.current = true;
      abortRef.current = false;
      t0.current = Date.now();
      setBusy(true);
      setMessages((m) => [...m, { role: 'user', text, source: apiSource }]);

      let body: Record<string, unknown> = {
        session_id: sessionRef.current,
        message: text,
        page_state: snapshot(),
        source: apiSource,
      };
      const unspokenSaid: string[] = [];
      let spokenStepsCount = 0;
      let speechInterruptedOrAborted = false;

      try {
        for (let step = 0; step < MAX_STEPS && !abortRef.current; step++) {
          setStatus('THINKING');
          const id = `${Date.now()}-${step}`;
          const upsert = (fn: (cur: string) => string) =>
            setMessages((m) =>
              m.some((x) => x.id === id)
                ? m.map((x) => (x.id === id ? { ...x, text: fn(x.text) } : x))
                : [...m, { id, role: 'agent', text: fn('') }],
            );

          const data = await streamChat(`${apiBase}/chat/stream`, body, (chunk) =>
            upsert((cur) => cur + chunk),
          );
          if (typeof data.demo_sandbox_active === 'boolean') {
            onMeta?.({ demoSandboxActive: data.demo_sandbox_active });
          }
          if (data.thread_updated) {
            window.dispatchEvent(new CustomEvent('assistant-thread-updated'));
          }
          if (data.diagnostic_report !== undefined || typeof data.diagnostic_mode === 'boolean') {
            window.dispatchEvent(
              new CustomEvent('ui-agent-diagnostic-update', {
                detail: {
                  diagnostic_mode: data.diagnostic_mode,
                  diagnostic_report: data.diagnostic_report,
                },
              }),
            );
          }
          const stepSay = data.say?.trim() || '';
          if (data.say) {
            upsert(() => data.say);
            onStepSay?.(data.say);
          }

          const results: ActionResult[] = [];
          for (const action of data.actions || []) {
            if (abortRef.current) break;
            const res = await execute(action);
            log(res.ok ? res.result || 'OK' : `${action.type} failed: ${res.error}`, res.ok);
            results.push(res);
          }

          if (abortRef.current) {
            speechInterruptedOrAborted = true;
            break;
          }

          if (data.continue && onSpeakStep && stepSay) {
            setStatus('SPEAKING');
            const outcome = await onSpeakStep(stepSay);
            spokenStepsCount += 1;
            if (outcome !== 'completed' || abortRef.current) {
              speechInterruptedOrAborted = true;
              break;
            }
          } else if (stepSay) {
            unspokenSaid.push(stepSay);
          }

          if (!data.continue && results.every((r) => r.ok)) {
            break;
          }

          await new Promise((r) => window.setTimeout(r, 300));
          body = {
            session_id: sessionRef.current,
            observation: results,
            page_state: snapshot(),
            source: apiSource,
          };
        }
      } catch (e) {
        const msg = e instanceof Error ? e.message : 'Something went wrong';
        setMessages((m) => [...m, { role: 'error', text: msg }]);
        unspokenSaid.push(`Sorry, something went wrong: ${msg}`);
      } finally {
        busyRef.current = false;
        setBusy(false);
        setStatus(abortRef.current ? 'STOPPED' : 'IDLE');
        setHighlight(null);
        setCursor((c) => ({ ...c, visible: false }));
      }
      if (speechInterruptedOrAborted || abortRef.current) {
        return null;
      }
      if (unspokenSaid.length === 0) {
        return spokenStepsCount > 0 ? null : '';
      }
      return truncateSentenceBounded(unspokenSaid.slice(-2).join(' '));
    },
    [apiBase, execute, log, snapshot],
  );

  const stop = useCallback(() => {
    abortRef.current = true;
    log('Execution stopped by user', false);
  }, [log]);

  const reset = useCallback(() => {
    sessionRef.current = createSessionId();
    setMessages([]);
    setLogs([]);
  }, []);

  const clearPointer = useCallback(() => {
    setHighlight(null);
    setCursor((c) => ({ ...c, visible: false, pulse: false }));
    setStatus('IDLE');
  }, []);

  const findVisibleTarget = useCallback((targetSelectors: string[]): HTMLElement | null => {
    const isVisible = (el: Element | null): el is HTMLElement => {
      if (!(el instanceof HTMLElement)) return false;
      const style = window.getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
        return false;
      }
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    };

    for (const raw of targetSelectors) {
      const sel = raw.trim();
      if (!sel) continue;
      if (sel.toLowerCase().startsWith('text:')) {
        const needle = sel.slice(5).trim().toLowerCase();
        if (!needle) continue;
        const candidates = Array.from(
          document.querySelectorAll('button, a, [role="tab"], [role="button"]'),
        );
        const match = candidates.find(
          (el) =>
            isVisible(el) &&
            !el.closest('[data-agent-ignore="true"]') &&
            (el.textContent || '').trim().toLowerCase().includes(needle),
        );
        if (match && isVisible(match)) return match;
        continue;
      }
      try {
        const matches = Array.from(document.querySelectorAll(sel));
        const visible = matches.find(
          (el) => isVisible(el) && !el.closest('[data-agent-ignore="true"]'),
        );
        if (visible && isVisible(visible)) return visible;
      } catch {
        // Ignore invalid selector syntax and continue to next fallback
      }
    }
    return null;
  }, []);

  const navigateAndPoint = useCallback(
    async (path: string, targetSelectors: string[], label: string) => {
      setStatus(`TOUR · ${label.toUpperCase()}`);
      onNavigateRef.current(path);
      await new Promise((r) => window.setTimeout(r, 450));

      const target = findVisibleTarget(targetSelectors);
      if (!target) {
        setHighlight(null);
        return;
      }

      try {
        target.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
      } catch {
        // ignore
      }
      await new Promise((r) => window.setTimeout(r, 150));
      ui.point(target, label);
      ui.clickPulse();
    },
    [findVisibleTarget, ui],
  );

  const performTourStep = useCallback(
    async ({ path, clickSelectors, pointSelectors, pointerLabel = 'Tour' }: TourStepOptions) => {
      setStatus(`TOUR · ${pointerLabel.toUpperCase()}`);

      if (path) {
        const current =
          typeof window !== 'undefined'
            ? `${window.location.pathname}${window.location.search}`
            : '';
        if (current !== path) {
          onNavigateRef.current(path);
          await new Promise((r) => window.setTimeout(r, 450));
        }
      }

      if (clickSelectors && clickSelectors.length > 0) {
        const clickTarget = findVisibleTarget(clickSelectors);
        if (clickTarget) {
          try {
            clickTarget.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
          } catch {
            // ignore
          }
          await new Promise((r) => window.setTimeout(r, 150));
          ui.point(clickTarget, pointerLabel);
          await new Promise((r) => window.setTimeout(r, 220));
          ui.clickPulse();
          realClick(clickTarget);
          await new Promise((r) => window.setTimeout(r, 280));
        }
      }

      if (pointSelectors && pointSelectors.length > 0) {
        // Allow newly rendered demo cards or tab panels a frame to mount
        let target = findVisibleTarget(pointSelectors);
        if (!target) {
          await new Promise((r) => window.setTimeout(r, 180));
          target = findVisibleTarget(pointSelectors);
        }
        if (!target) {
          setHighlight(null);
          return;
        }
        try {
          target.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
        } catch {
          // ignore
        }
        await new Promise((r) => window.setTimeout(r, 150));
        ui.point(target, pointerLabel);
        ui.clickPulse();
      }
    },
    [findVisibleTarget, ui],
  );

  const getVisibleElementCount = useCallback(() => snapshot().elements.length, [snapshot]);

  const value = useMemo<AgentContextValue>(
    () => ({
      send,
      stop,
      reset,
      navigateAndPoint,
      performTourStep,
      clearPointer,
      getVisibleElementCount,
      busy,
      status,
      messages,
      logs,
      speed,
      setSpeed,
      role,
      cursor,
      highlight,
    }),
    [
      send,
      stop,
      reset,
      navigateAndPoint,
      performTourStep,
      clearPointer,
      getVisibleElementCount,
      busy,
      status,
      messages,
      logs,
      speed,
      role,
      cursor,
      highlight,
    ],
  );

  return (
    <AgentCtx.Provider value={value}>
      <VoiceProvider apiBase={apiBase}>{children}</VoiceProvider>
    </AgentCtx.Provider>
  );
}

export const UiAgentProvider = AgentProvider;
