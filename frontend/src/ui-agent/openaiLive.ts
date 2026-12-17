import { getUserNativeBridge } from '../useArrivalVoiceCall';

export interface OpenAILiveOptions {
  apiBase: string;
  greet?: boolean;
  initialInstruction?: string;
  voice?: string;
  onReady?: () => void;
  onStatus: (status: 'listening' | 'speaking') => void;
  onCaption: (caption: string) => void;
  onDelegate: (text: string, reply: (content: string) => void) => void | Promise<void>;
  onError: (message: string) => void;
  onEnd: () => void;
}

export type SpeakAndWaitResult = 'completed' | 'interrupted' | 'aborted' | 'timeout';

export interface SpeakAndWaitOptions {
  silenceMs?: number;
  startTimeoutMs?: number;
  maxWaitMs?: number;
  signal?: AbortSignal;
}

export interface OpenAILiveConnection {
  stop: () => void;
  instruct: (content: string) => boolean;
  speakAndWait: (instruction: string, opts?: SpeakAndWaitOptions) => Promise<SpeakAndWaitResult>;
}

const waitIce = (pc: RTCPeerConnection): Promise<void> =>
  new Promise((resolve) => {
    if (pc.iceGatheringState === 'complete') {
      resolve();
      return;
    }
    const timer = window.setTimeout(resolve, 3000);
    pc.addEventListener('icegatheringstatechange', () => {
      if (pc.iceGatheringState === 'complete') {
        window.clearTimeout(timer);
        resolve();
      }
    });
  });

// GPT-Live (client delegation): GPT-Live handles speech, UI agent drives the DOM.
export const startOpenAILive = async ({
  apiBase,
  greet,
  initialInstruction,
  voice,
  onReady,
  onStatus,
  onCaption,
  onDelegate,
  onError,
  onEnd,
}: OpenAILiveOptions): Promise<OpenAILiveConnection> => {
  const pc = new RTCPeerConnection();
  const audio = new Audio();
  audio.autoplay = true;

  pc.ontrack = (e) => {
    audio.srcObject = new MediaStream([e.track]);
    audio.play().catch(() => {});
  };

  getUserNativeBridge()?.enterCallAudioMode?.(true);
  let mic: MediaStream;
  try {
    mic = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true },
    });
  } catch (err) {
    try {
      getUserNativeBridge()?.exitCallAudioMode?.();
    } catch {
      // ignore
    }
    throw err;
  }
  mic.getAudioTracks().forEach((t) => pc.addTrack(t, mic));

  const dc = pc.createDataChannel('oai-events');
  const send = (ev: Record<string, unknown>): boolean => {
    if (dc.readyState !== 'open') return false;
    dc.send(JSON.stringify(ev));
    return true;
  };

  let heard = '';
  let ended = false;
  let started = false;
  let lastOutputTranscriptAt = 0;
  let speakingResetTimer: number | null = null;
  const pendingInstructions: string[] = [];

  type SpeechWaiter = {
    onOutputDelta: () => void;
    onInputDelta: (delta: string) => void;
    onClose: () => void;
  };
  const speechWaiters = new Set<SpeechWaiter>();

  const clearSpeakingResetTimer = () => {
    if (speakingResetTimer !== null) {
      window.clearTimeout(speakingResetTimer);
      speakingResetTimer = null;
    }
  };

  const sendInstruction = (content: string, eventId?: string): boolean => {
    const trimmed = content.trim();
    if (!trimmed) return false;
    return send({
      type: 'session.instructions.append',
      event_id: eventId || `inst_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      delegation_id: null,
      content: trimmed.slice(0, 2400),
    });
  };

  const cleanup = () => {
    if (ended) return;
    ended = true;
    clearSpeakingResetTimer();
    speechWaiters.forEach((w) => w.onClose());
    speechWaiters.clear();
    mic.getTracks().forEach((t) => t.stop());
    try {
      dc.close();
    } catch {
      // ignore
    }
    try {
      pc.close();
    } catch {
      // ignore
    }
    audio.srcObject = null;
    try {
      getUserNativeBridge()?.exitCallAudioMode?.();
    } catch {
      // ignore
    }
    onEnd();
  };

  dc.onmessage = ({ data }) => {
    try {
      const ev = JSON.parse(String(data)) as {
        type?: string;
        delta?: string;
        delegation?: { id: string };
        error?: { message?: string };
      };
      if (ev.type === 'session.started') {
        started = true;
        onStatus('listening');
        if (initialInstruction) {
          sendInstruction(initialInstruction, 'init_instruction');
        } else if (greet) {
          sendInstruction(
            "Tori just said the wake word ('Rachel' or 'Hey Rachel'). Greet her warmly in a few words as Rachel, like 'Hey Tori, I'm here — what do you need?'",
            'wake_greet',
          );
        }
        while (pendingInstructions.length > 0) {
          const nextInst = pendingInstructions.shift();
          if (nextInst) {
            sendInstruction(nextInst);
          }
        }
        onReady?.();
      } else if (ev.type === 'session.input_transcript.delta') {
        const delta = ev.delta || '';
        heard += delta;
        onCaption(heard);
        clearSpeakingResetTimer();
        onStatus('listening');
        if (delta) {
          speechWaiters.forEach((w) => w.onInputDelta(delta));
        }
      } else if (ev.type === 'session.output_transcript.delta') {
        lastOutputTranscriptAt = Date.now();
        onStatus('speaking');
        clearSpeakingResetTimer();
        speakingResetTimer = window.setTimeout(() => {
          speakingResetTimer = null;
          if (!ended && Date.now() - lastOutputTranscriptAt >= 1750) {
            onStatus('listening');
          }
        }, 1800);
        speechWaiters.forEach((w) => w.onOutputDelta());
      } else if (ev.type === 'session.delegation.created' && ev.delegation?.id) {
        const id = ev.delegation.id;
        window.setTimeout(() => {
          const text = heard.trim();
          heard = '';
          void onDelegate(text, (content) => {
            send({
              type: 'session.commentary.append',
              event_id: `res_${Date.now()}`,
              delegation_id: id,
              content: content.slice(0, 1800),
            });
          });
        }, 600);
      } else if (ev.type === 'session.closed') {
        cleanup();
      } else if (ev.type === 'error' || ev.type === 'session.error') {
        onError(ev.error?.message || 'GPT-Live error');
      }
    } catch {
      // ignore malformed frames
    }
  };
  dc.onclose = cleanup;

  try {
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    await waitIce(pc);

    const res = await fetch(`${apiBase}/voice/openai/session`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sdp: pc.localDescription?.sdp || '', voice }),
    });

    if (!res.ok) {
      const errBody = await res.json().catch(() => ({}));
      throw new Error((errBody as { detail?: string }).detail || 'GPT-Live session failed');
    }

    const result = (await res.json()) as { transport?: { sdp?: string } };
    if (!result.transport?.sdp) {
      throw new Error('GPT-Live session returned no SDP answer');
    }
    await pc.setRemoteDescription({ type: 'answer', sdp: result.transport.sdp });
  } catch (err) {
    cleanup();
    throw err;
  }

  return {
    stop: () => {
      if (!send({ type: 'session.close' })) {
        cleanup();
      }
      window.setTimeout(cleanup, 4000);
    },
    instruct: (content: string) => {
      if (ended) return false;
      const trimmed = content.trim();
      if (!trimmed) return false;
      if (started && dc.readyState === 'open') {
        return sendInstruction(trimmed);
      }
      pendingInstructions.push(trimmed);
      return true;
    },
    speakAndWait: async (
      instruction: string,
      opts: SpeakAndWaitOptions = {},
    ): Promise<SpeakAndWaitResult> => {
      const {
        silenceMs = 1900,
        startTimeoutMs = 7000,
        maxWaitMs = 50000,
        signal,
      } = opts;

      const trimmed = instruction.trim();
      if (!trimmed || ended || signal?.aborted) {
        return 'aborted';
      }

      if (started) {
        if (!sendInstruction(trimmed)) {
          return 'aborted';
        }
      } else {
        pendingInstructions.push(trimmed);
      }

      let startTimer: number | null = null;
      let silenceTimer: number | null = null;
      let maxTimer: number | null = null;
      let waiter: SpeechWaiter | null = null;
      let onAbort: (() => void) | null = null;

      try {
        return await new Promise<SpeakAndWaitResult>((resolve) => {
          let settled = false;
          let outputStarted = false;
          let interruptText = '';

          const finish = (result: SpeakAndWaitResult) => {
            if (settled) return;
            settled = true;
            resolve(result);
          };

          const armSilenceTimer = () => {
            if (silenceTimer !== null) {
              window.clearTimeout(silenceTimer);
            }
            silenceTimer = window.setTimeout(() => {
              silenceTimer = null;
              finish('completed');
            }, silenceMs);
          };

          startTimer = window.setTimeout(() => {
            startTimer = null;
            if (!outputStarted) {
              finish('timeout');
            }
          }, startTimeoutMs);

          maxTimer = window.setTimeout(() => {
            maxTimer = null;
            finish(outputStarted ? 'completed' : 'timeout');
          }, maxWaitMs);

          waiter = {
            onOutputDelta: () => {
              if (!outputStarted) {
                outputStarted = true;
                interruptText = '';
                if (startTimer !== null) {
                  window.clearTimeout(startTimer);
                  startTimer = null;
                }
              }
              armSilenceTimer();
            },
            onInputDelta: (delta: string) => {
              if (!outputStarted) return;
              interruptText += delta;
              if (interruptText.trim().length >= 2) {
                finish('interrupted');
              }
            },
            onClose: () => {
              finish('aborted');
            },
          };
          speechWaiters.add(waiter);

          if (signal) {
            onAbort = () => finish('aborted');
            if (signal.aborted) {
              finish('aborted');
            } else {
              signal.addEventListener('abort', onAbort, { once: true });
            }
          }
        });
      } finally {
        if (startTimer !== null) window.clearTimeout(startTimer);
        if (silenceTimer !== null) window.clearTimeout(silenceTimer);
        if (maxTimer !== null) window.clearTimeout(maxTimer);
        if (waiter) speechWaiters.delete(waiter);
        if (signal && onAbort) {
          signal.removeEventListener('abort', onAbort);
        }
      }
    },
  };
};
