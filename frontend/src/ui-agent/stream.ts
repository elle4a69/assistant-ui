import type { AgentAction } from './executor';

export interface StreamChatResult {
  type: 'result';
  say: string;
  actions: AgentAction[];
  continue: boolean;
  thread_updated?: boolean;
  diagnostic_report?: Record<string, unknown>;
  diagnostic_mode?: boolean;
  next_demo_stage?: string | null;
}

export const streamChat = async (
  url: string,
  body: Record<string, unknown>,
  onDelta: (text: string) => void,
): Promise<StreamChatResult> => {
  const res = await fetch(url, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });

  if (!res.ok) {
    const errBody = await res.json().catch(() => ({}));
    throw new Error((errBody as { detail?: string }).detail || `HTTP ${res.status}`);
  }

  if (!res.body) {
    throw new Error('Agent stream body is unavailable');
  }

  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = '';
  let result: StreamChatResult | null = null;

  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let idx: number;
    while ((idx = buf.indexOf('\n\n')) >= 0) {
      const line = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      if (!line.startsWith('data: ')) continue;
      const ev = JSON.parse(line.slice(6)) as
        | { type: 'delta'; text: string }
        | StreamChatResult
        | { type: 'error'; detail?: string };
      if (ev.type === 'delta') {
        onDelta(ev.text);
      } else if (ev.type === 'result') {
        result = ev;
      } else if (ev.type === 'error') {
        throw new Error(ev.detail || 'UI agent stream error');
      }
    }
  }

  if (!result) {
    throw new Error('Agent stream ended unexpectedly');
  }
  return result;
};
