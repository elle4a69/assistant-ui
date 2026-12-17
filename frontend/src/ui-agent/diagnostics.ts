import { getUserNativeBridge } from '../useArrivalVoiceCall';
import { streamChat } from './stream';
import { isScreenWakeLockSupported } from './wakeLock';

export const DIAGNOSTIC_MODE_TRIGGER_RE =
  /\b(diagnostic\s*mode|run\s+diagnostics?|diagnostics?\s+sheet|check\s+diagnostics?)\b/i;

export function isDiagnosticModeRequest(text: string): boolean {
  return DIAGNOSTIC_MODE_TRIGGER_RE.test(text || '');
}

export interface RachelDiagEvent {
  ts: string;
  kind: string;
  detail?: string;
}

const MAX_DIAG_EVENTS = 40;
const eventRingBuffer: RachelDiagEvent[] = [];

export function recordRachelDiagEvent(kind: string, detail?: string): void {
  const entry: RachelDiagEvent = {
    ts: new Date().toISOString(),
    kind,
    ...(detail ? { detail: detail.slice(0, 400) } : {}),
  };
  eventRingBuffer.push(entry);
  if (eventRingBuffer.length > MAX_DIAG_EVENTS) {
    eventRingBuffer.splice(0, eventRingBuffer.length - MAX_DIAG_EVENTS);
  }
}

export function getRachelDiagEvents(): RachelDiagEvent[] {
  return [...eventRingBuffer];
}

export function clearRachelDiagEvents(): void {
  eventRingBuffer.length = 0;
}

export type DiagStatus = 'PASS' | 'FAIL' | 'WARN';

export interface RachelDiagCheck {
  id: string;
  label: string;
  status: DiagStatus;
  durationMs: number;
  detail: string;
}

export interface RachelDiagReport {
  startedAt: string;
  finishedAt: string;
  totalDurationMs: number;
  summary: {
    pass: number;
    warn: number;
    fail: number;
  };
  checks: RachelDiagCheck[];
  events: RachelDiagEvent[];
}

export interface RunRachelDiagnosticsOptions {
  apiBase: string;
  voiceName: string;
  role: string;
  voiceState: string;
  wakeEnabled: boolean;
  wakePhrase: string;
  wakeSupported: boolean;
  tourActive: boolean;
  onProgress?: (checks: RachelDiagCheck[]) => void;
}

function formatErr(err: unknown): string {
  if (err instanceof Error) {
    return `${err.name || 'Error'}: ${err.message || 'Unknown error'}`;
  }
  return String(err ?? 'Unknown error');
}

export async function runRachelDiagnostics(
  opts: RunRachelDiagnosticsOptions,
): Promise<RachelDiagReport> {
  const startedAt = new Date().toISOString();
  const totalStart = performance.now();
  const checks: RachelDiagCheck[] = [];

  const pushCheck = (check: RachelDiagCheck) => {
    checks.push(check);
    opts.onProgress?.([...checks]);
  };

  recordRachelDiagEvent('diag_run_start', `role=${opts.role}, voice=${opts.voiceName}`);

  // 1. Environment & Capabilities
  {
    const t0 = performance.now();
    const ua = typeof navigator !== 'undefined' ? navigator.userAgent : 'unknown';
    const secure = typeof window !== 'undefined' ? Boolean(window.isSecureContext) : false;
    const nativeBridgeDetected = Boolean(getUserNativeBridge());
    const screenWakeLockSupported = isScreenWakeLockSupported();
    const hasGetUserMedia = Boolean(
      typeof navigator !== 'undefined' && navigator.mediaDevices?.getUserMedia,
    );
    const href = typeof window !== 'undefined' ? window.location.href : 'unknown';
    const route =
      typeof window !== 'undefined'
        ? `${window.location.pathname}${window.location.search}`
        : 'unknown';

    let status: DiagStatus = 'PASS';
    if (!secure || !hasGetUserMedia) {
      status = 'FAIL';
    } else if (!opts.wakeSupported) {
      status = 'WARN';
    }

    const detailLines = [
      `User-Agent: ${ua}`,
      `isSecureContext: ${secure ? 'yes' : 'no'} | Android UserNativeBridge: ${nativeBridgeDetected ? 'yes' : 'no'}`,
      `getUserMedia: ${hasGetUserMedia ? 'yes' : 'no'} | SpeechRecognition (wake): ${opts.wakeSupported ? 'yes' : 'no'} | screenWakeLockSupported: ${screenWakeLockSupported ? 'yes' : 'no'}`,
      `URL: ${href}`,
      `Route: ${route} | Role: ${opts.role}`,
      `Voice State: ${opts.voiceState} | Voice: ${opts.voiceName} | Tour Active: ${opts.tourActive ? 'yes' : 'no'}`,
      `Wake Word: enabled=${opts.wakeEnabled ? 'yes' : 'no'}, phrase="${opts.wakePhrase}"`,
    ];

    pushCheck({
      id: 'environment',
      label: '1. Environment & Capabilities',
      status,
      durationMs: Math.round(performance.now() - t0),
      detail: detailLines.join('\n'),
    });
  }

  // 2. Backend Diagnostics (GET /api/ui-agent/diagnostics)
  {
    const t0 = performance.now();
    try {
      const res = await fetch(`${opts.apiBase}/diagnostics`, {
        method: 'GET',
        credentials: 'include',
      });
      const durationMs = Math.round(performance.now() - t0);
      if (!res.ok) {
        let errText = `HTTP ${res.status}`;
        try {
          const body = (await res.json()) as { detail?: string };
          if (body?.detail) errText = `HTTP ${res.status}: ${body.detail}`;
        } catch {
          // ignore non-JSON body
        }
        pushCheck({
          id: 'backend_diagnostics',
          label: '2. Backend Diagnostics (/diagnostics)',
          status: 'FAIL',
          durationMs,
          detail: errText,
        });
      } else {
        const data = (await res.json()) as {
          timestamp?: string;
          auth?: { role?: string; username?: string; canLogout?: boolean; isTestUser?: boolean };
          config?: {
            userAssistantAiEnabled?: boolean;
            openaiKeyConfigured?: boolean;
            uiAgentModel?: string;
            appointmentAssistantModel?: string;
            openaiLiveModel?: string;
            uiAgentTtsModel?: string;
          };
          knowledge?: {
            loaded?: boolean;
            version?: string | null;
            userPagesCount?: number;
            adminPagesCount?: number;
            playbooksCount?: number;
            error?: string | null;
          };
          memory?: {
            activeMemoriesCount?: number;
            threadMessagesCount?: number;
            threadScope?: string | null;
          };
          activeSessionHistoryKeys?: number;
        };

        const auth = data.auth || {};
        const cfg = data.config || {};
        const kb = data.knowledge || {};
        const mem = data.memory || {};

        let status: DiagStatus = 'PASS';
        if (!cfg.openaiKeyConfigured || !kb.loaded) {
          status = 'FAIL';
        } else if (auth.role === 'user' && cfg.userAssistantAiEnabled === false) {
          status = 'WARN';
        }

        const detailLines = [
          `Auth: username=${auth.username ?? 'unknown'}, role=${auth.role ?? 'unknown'}, isTestUser=${Boolean(auth.isTestUser)}, canLogout=${Boolean(auth.canLogout)}`,
          `Flags: userAssistantAiEnabled=${Boolean(cfg.userAssistantAiEnabled)}, openaiKeyConfigured=${Boolean(cfg.openaiKeyConfigured)}`,
          `Models: uiAgent=${cfg.uiAgentModel ?? '?'}, assistant=${cfg.appointmentAssistantModel ?? '?'}, live=${cfg.openaiLiveModel ?? '?'}, tts=${cfg.uiAgentTtsModel ?? '?'}`,
          `Knowledge: loaded=${Boolean(kb.loaded)}, v=${kb.version ?? 'none'}, userPages=${kb.userPagesCount ?? 0}, adminPages=${kb.adminPagesCount ?? 0}, playbooks=${kb.playbooksCount ?? 0}${kb.error ? ` | error=${kb.error}` : ''}`,
          `Memory: activeMemories=${mem.activeMemoriesCount ?? 0}, threadMessages=${mem.threadMessagesCount ?? 0}, threadScope=${mem.threadScope ?? 'live-shared'}, sessionHistoryKeys=${data.activeSessionHistoryKeys ?? 0}`,
        ];

        pushCheck({
          id: 'backend_diagnostics',
          label: '2. Backend Diagnostics (/diagnostics)',
          status,
          durationMs,
          detail: detailLines.join('\n'),
        });
      }
    } catch (err) {
      pushCheck({
        id: 'backend_diagnostics',
        label: '2. Backend Diagnostics (/diagnostics)',
        status: 'FAIL',
        durationMs: Math.round(performance.now() - t0),
        detail: formatErr(err),
      });
    }
  }

  // 3. Voice Providers (GET /api/ui-agent/voice/providers)
  {
    const t0 = performance.now();
    try {
      const res = await fetch(`${opts.apiBase}/voice/providers`, {
        method: 'GET',
        credentials: 'include',
      });
      const durationMs = Math.round(performance.now() - t0);
      if (!res.ok) {
        pushCheck({
          id: 'voice_providers',
          label: '3. Voice Providers (/voice/providers)',
          status: 'FAIL',
          durationMs,
          detail: `HTTP ${res.status} ${res.statusText}`,
        });
      } else {
        const data = (await res.json()) as { openai?: boolean };
        const ok = data?.openai === true;
        pushCheck({
          id: 'voice_providers',
          label: '3. Voice Providers (/voice/providers)',
          status: ok ? 'PASS' : 'FAIL',
          durationMs,
          detail: `openai=${String(Boolean(data?.openai))} (${durationMs}ms)`,
        });
      }
    } catch (err) {
      pushCheck({
        id: 'voice_providers',
        label: '3. Voice Providers (/voice/providers)',
        status: 'FAIL',
        durationMs: Math.round(performance.now() - t0),
        detail: formatErr(err),
      });
    }
  }

  // 4. OpenAI TTS Fetch + Live Audio Playback Probe
  {
    const t0 = performance.now();
    let objectUrl: string | null = null;
    try {
      recordRachelDiagEvent('tts_fetch_start', 'probe: Diagnostic audio check one two.');
      const res = await fetch(`${opts.apiBase}/voice/tts`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          text: 'Diagnostic audio check one two.',
          voice: opts.voiceName,
        }),
      });
      const fetchMs = Math.round(performance.now() - t0);
      if (!res.ok) {
        let errDetail = `TTS HTTP ${res.status}`;
        try {
          const errBody = (await res.json()) as { detail?: string };
          if (errBody?.detail) errDetail = `TTS HTTP ${res.status}: ${errBody.detail}`;
        } catch {
          // ignore
        }
        recordRachelDiagEvent('tts_fetch_error', errDetail);
        pushCheck({
          id: 'tts_audio_playback',
          label: '4. OpenAI TTS Fetch + Audio Playback',
          status: 'FAIL',
          durationMs: fetchMs,
          detail: errDetail,
        });
      } else {
        const blob = await res.blob();
        if (!blob || blob.size === 0) {
          recordRachelDiagEvent('tts_fetch_error', 'Empty TTS audio blob');
          pushCheck({
            id: 'tts_audio_playback',
            label: '4. OpenAI TTS Fetch + Audio Playback',
            status: 'FAIL',
            durationMs: fetchMs,
            detail: `HTTP 200 but empty audio blob (${fetchMs}ms)`,
          });
        } else {
          recordRachelDiagEvent('tts_fetch_ok', `probe: ${blob.size} bytes in ${fetchMs}ms`);
          objectUrl = URL.createObjectURL(blob);
          const audio = new Audio();
          audio.preload = 'auto';
          audio.src = objectUrl;
          audio.muted = false;
          audio.volume = 1;

          const playT0 = performance.now();
          try {
            recordRachelDiagEvent('audio_play_start', 'probe: TTS playback');
            await new Promise<void>((resolve, reject) => {
              let settled = false;
              const timeoutId = window.setTimeout(() => {
                if (settled) return;
                settled = true;
                cleanup();
                reject(new Error('TimeoutError: Audio playback did not fire onended within 12s.'));
              }, 12000);

              const cleanup = () => {
                window.clearTimeout(timeoutId);
                audio.onended = null;
                audio.onerror = null;
              };

              audio.onended = () => {
                if (settled) return;
                settled = true;
                cleanup();
                resolve();
              };

              audio.onerror = () => {
                if (settled) return;
                settled = true;
                cleanup();
                const mediaErr = audio.error;
                reject(
                  new Error(
                    `MediaError(code=${mediaErr?.code ?? 'unknown'}): ${mediaErr?.message || 'HTMLAudioElement playback error'}`,
                  ),
                );
              };

              const p = audio.play();
              if (p) {
                p.catch((playErr: unknown) => {
                  if (settled) return;
                  settled = true;
                  cleanup();
                  reject(playErr);
                });
              }
            });

            const playMs = Math.round(performance.now() - playT0);
            recordRachelDiagEvent('audio_play_ended', `probe: ${playMs}ms`);
            pushCheck({
              id: 'tts_audio_playback',
              label: '4. OpenAI TTS Fetch + Audio Playback',
              status: 'PASS',
              durationMs: Math.round(performance.now() - t0),
              detail: `TTS HTTP 200 (${blob.size} bytes in ${fetchMs}ms) -> audio.play() succeeded & onended fired cleanly (${playMs}ms).`,
            });
          } catch (playErr) {
            const formatted = formatErr(playErr);
            recordRachelDiagEvent('audio_play_error', `probe: ${formatted}`);
            pushCheck({
              id: 'tts_audio_playback',
              label: '4. OpenAI TTS Fetch + Audio Playback',
              status: 'FAIL',
              durationMs: Math.round(performance.now() - t0),
              detail: `TTS HTTP 200 (${blob.size} bytes in ${fetchMs}ms), but audio.play() failed: ${formatted}`,
            });
          }
        }
      }
    } catch (err) {
      const formatted = formatErr(err);
      recordRachelDiagEvent('tts_fetch_error', `probe: ${formatted}`);
      pushCheck({
        id: 'tts_audio_playback',
        label: '4. OpenAI TTS Fetch + Audio Playback',
        status: 'FAIL',
        durationMs: Math.round(performance.now() - t0),
        detail: formatted,
      });
    } finally {
      if (objectUrl) {
        URL.revokeObjectURL(objectUrl);
      }
    }
  }

  // 5. gpt-6-luna Chat Stream Probe
  {
    const t0 = performance.now();
    try {
      const result = await streamChat(
        `${opts.apiBase}/chat/stream`,
        {
          session_id: 'diag-probe',
          message: 'Diagnostic ping. Reply briefly with your name and no actions.',
          page_state: {},
          source: 'widget',
        },
        () => {},
      );
      const durationMs = Math.round(performance.now() - t0);
      const sayText = (result.say || '').trim();
      pushCheck({
        id: 'chat_stream_probe',
        label: '5. gpt-6-luna Chat Stream (/chat/stream)',
        status: sayText ? 'PASS' : 'WARN',
        durationMs,
        detail: sayText
          ? `SSE result received (${durationMs}ms). say: "${sayText.slice(0, 220)}" | actions=${result.actions?.length ?? 0}`
          : `SSE result received (${durationMs}ms) with empty say field.`,
      });
    } catch (err) {
      pushCheck({
        id: 'chat_stream_probe',
        label: '5. gpt-6-luna Chat Stream (/chat/stream)',
        status: 'FAIL',
        durationMs: Math.round(performance.now() - t0),
        detail: formatErr(err),
      });
    }
  }

  // 6. Microphone Permission Probe
  {
    const t0 = performance.now();
    let permState = 'unsupported';
    try {
      if (typeof navigator !== 'undefined' && navigator.permissions?.query) {
        const perm = await navigator.permissions.query({
          name: 'microphone' as PermissionName,
        });
        permState = perm.state;
      }
    } catch (permErr) {
      permState = `query-error (${formatErr(permErr)})`;
    }

    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      pushCheck({
        id: 'mic_permission',
        label: '6. Microphone Permission Probe',
        status: 'FAIL',
        durationMs: Math.round(performance.now() - t0),
        detail: `permissions.query=${permState} | navigator.mediaDevices.getUserMedia is unavailable.`,
      });
    } else {
      let stream: MediaStream | null = null;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        const tracks = stream.getAudioTracks();
        const trackSummary = tracks
          .map((t) => `${t.label || 'unnamed-mic'} (${t.readyState})`)
          .join(', ');
        pushCheck({
          id: 'mic_permission',
          label: '6. Microphone Permission Probe',
          status: tracks.length > 0 ? 'PASS' : 'WARN',
          durationMs: Math.round(performance.now() - t0),
          detail: `permissions.query=${permState} | getUserMedia ok (${tracks.length} audio track(s): ${trackSummary || 'none'}; stopped immediately).`,
        });
      } catch (micErr) {
        pushCheck({
          id: 'mic_permission',
          label: '6. Microphone Permission Probe',
          status: 'FAIL',
          durationMs: Math.round(performance.now() - t0),
          detail: `permissions.query=${permState} | getUserMedia failed: ${formatErr(micErr)}`,
        });
      } finally {
        if (stream) {
          stream.getTracks().forEach((t) => {
            try {
              t.stop();
            } catch {
              // ignore
            }
          });
        }
      }
    }
  }

  const finishedAt = new Date().toISOString();
  const totalDurationMs = Math.round(performance.now() - totalStart);
  const summary = {
    pass: checks.filter((c) => c.status === 'PASS').length,
    warn: checks.filter((c) => c.status === 'WARN').length,
    fail: checks.filter((c) => c.status === 'FAIL').length,
  };

  recordRachelDiagEvent(
    'diag_run_done',
    `PASS=${summary.pass} WARN=${summary.warn} FAIL=${summary.fail} (${totalDurationMs}ms)`,
  );

  return {
    startedAt,
    finishedAt,
    totalDurationMs,
    summary,
    checks,
    events: getRachelDiagEvents(),
  };
}

export function formatDiagnosticsMarkdown(report: RachelDiagReport): string {
  const lines: string[] = [
    '# Rachel Diagnostic Mode — Engineering Rundown Sheet',
    '',
    `- **Started:** ${report.startedAt}`,
    `- **Finished:** ${report.finishedAt}`,
    `- **Total Duration:** ${report.totalDurationMs} ms`,
    `- **Summary:** ${report.summary.pass} PASS · ${report.summary.warn} WARN · ${report.summary.fail} FAIL`,
    '',
    '## Live Probe Results',
    '',
  ];

  for (const check of report.checks) {
    lines.push(`### [${check.status}] ${check.label} (${check.durationMs} ms)`);
    lines.push('```text');
    lines.push(check.detail);
    lines.push('```');
    lines.push('');
  }

  lines.push(`## Recent Live Event Trace (last ${report.events.length} events)`);
  lines.push('');
  if (report.events.length === 0) {
    lines.push('_No recorded Rachel events._');
  } else {
    lines.push('```text');
    for (const ev of report.events) {
      lines.push(ev.detail ? `${ev.ts}  [${ev.kind}]  ${ev.detail}` : `${ev.ts}  [${ev.kind}]`);
    }
    lines.push('```');
  }

  return lines.join('\n');
}
