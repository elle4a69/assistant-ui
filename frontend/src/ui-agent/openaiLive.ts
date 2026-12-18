import { getUserNativeBridge } from '../useArrivalVoiceCall';
import { recordRachelDiagEvent } from './diagnostics';

export interface OpenAILiveOptions {
  apiBase: string;
  greet?: boolean;
  initialInstruction?: string;
  voice?: string;
  audioElement?: HTMLAudioElement | null;
  onReady?: () => void;
  onStatus: (status: 'listening' | 'speaking') => void;
  onIceState?: (iceState: string) => void;
  onCaption: (caption: string) => void;
  onDelegate: (text: string, reply: (content: string) => void) => void | Promise<void>;
  onError: (message: string) => void;
  onEnd: () => void;
}

export type SpeakAndWaitResult = 'completed' | 'interrupted' | 'aborted';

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
  audioElement,
  onReady,
  onStatus,
  onIceState,
  onCaption,
  onDelegate,
  onError,
  onEnd,
}: OpenAILiveOptions): Promise<OpenAILiveConnection> => {
  const pc = new RTCPeerConnection();
  const ownsAudioElement = !audioElement;
  const audio = audioElement ?? document.createElement('audio');
  audio.autoplay = true;
  (audio as HTMLAudioElement & { playsInline?: boolean }).playsInline = true;
  audio.setAttribute('playsinline', 'true');
  audio.setAttribute('webkit-playsinline', 'true');
  audio.muted = false;
  audio.volume = 1;
  if (ownsAudioElement) {
    audio.hidden = true;
    audio.setAttribute('data-rachel-live-audio', 'true');
    if (typeof document !== 'undefined' && document.body && !audio.isConnected) {
      document.body.appendChild(audio);
    }
  }

  let ended = false;
  let speakerRouteTimer: number | null = null;
  let gestureRetryCleanup: (() => void) | null = null;

  const applySpeakerRoute = () => {
    try {
      getUserNativeBridge()?.enterCallAudioMode?.(true);
    } catch {
      // ignore native bridge errors
    }
  };

  const clearSpeakerRouteTimer = () => {
    if (speakerRouteTimer !== null) {
      window.clearTimeout(speakerRouteTimer);
      speakerRouteTimer = null;
    }
  };

  const clearGestureRetry = () => {
    if (gestureRetryCleanup) {
      gestureRetryCleanup();
      gestureRetryCleanup = null;
    }
  };

  const attachGestureRetry = () => {
    clearGestureRetry();
    if (ended || typeof window === 'undefined') return;
    const retryPlay = () => {
      clearGestureRetry();
      if (ended) return;
      audio.muted = false;
      audio.volume = 1;
      applySpeakerRoute();
      void audio
        .play()
        .then(() => {
          if (ended) return;
          recordRachelDiagEvent('audio_play_resumed', 'webrtc_remote: user_gesture');
          onError('');
        })
        .catch((retryErr: unknown) => {
          const retryMsg =
            retryErr instanceof Error ? `${retryErr.name}: ${retryErr.message}` : String(retryErr);
          recordRachelDiagEvent('audio_play_error', `webrtc_remote_retry: ${retryMsg}`);
          onError('Audio blocked by browser — tap anywhere to hear Rachel');
          if (!ended) {
            attachGestureRetry();
          }
        });
    };
    window.addEventListener('pointerdown', retryPlay, { once: true });
    window.addEventListener('click', retryPlay, { once: true });
    gestureRetryCleanup = () => {
      window.removeEventListener('pointerdown', retryPlay);
      window.removeEventListener('click', retryPlay);
    };
  };

  recordRachelDiagEvent('webrtc_connect_start', `voice=${voice || 'marin'}`);

  pc.oniceconnectionstatechange = () => {
    recordRachelDiagEvent('webrtc_ice_state', pc.iceConnectionState);
    onIceState?.(pc.iceConnectionState);
  };

  pc.ontrack = (e) => {
    if (audio.hasAttribute('src')) {
      audio.removeAttribute('src');
    }
    audio.srcObject = e.streams[0] ?? new MediaStream([e.track]);
    audio.muted = false;
    audio.volume = 1;
    applySpeakerRoute();
    clearSpeakerRouteTimer();
    speakerRouteTimer = window.setTimeout(() => {
      speakerRouteTimer = null;
      if (!ended) {
        applySpeakerRoute();
      }
    }, 350);
    audio
      .play()
      .then(() => {
        if (ended) return;
        clearGestureRetry();
        recordRachelDiagEvent('audio_play_start', 'webrtc_remote');
      })
      .catch((err: unknown) => {
        const msg = err instanceof Error ? `${err.name}: ${err.message}` : String(err);
        recordRachelDiagEvent('audio_play_error', `webrtc_remote: ${msg}`);
        onError('Audio blocked by browser — tap anywhere to hear Rachel');
        attachGestureRetry();
      });
  };

  applySpeakerRoute();
  let mic: MediaStream;
  try {
    mic = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true },
    });
  } catch (err) {
    if (ownsAudioElement) {
      try {
        audio.pause();
        audio.srcObject = null;
        audio.remove();
      } catch {
        // ignore
      }
    }
    try {
      getUserNativeBridge()?.exitCallAudioMode?.();
    } catch {
      // ignore
    }
    throw err;
  }
  applySpeakerRoute();
  mic.getAudioTracks().forEach((t) => pc.addTrack(t, mic));

  const dc = pc.createDataChannel('oai-events');
  const send = (ev: Record<string, unknown>): boolean => {
    if (dc.readyState !== 'open') return false;
    dc.send(JSON.stringify(ev));
    return true;
  };

  let heard = '';
  let started = false;
  let inputBurstLogged = false;
  let outputBurstLogged = false;
  let lastOutputTranscriptAt = 0;
  let speakingResetTimer: number | null = null;
  const pendingInstructions: string[] = [];
  const pendingCommentary: string[] = [];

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

  const sendCommentary = (content: string, eventId?: string): boolean => {
    const trimmed = content.trim();
    if (!trimmed) return false;
    const sent = send({
      type: 'session.commentary.append',
      event_id: eventId || `step_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      delegation_id: null,
      content: trimmed.slice(0, 1800),
    });
    if (!sent) {
      recordRachelDiagEvent(
        'webrtc_dc_send_dropped',
        `step_commentary, readyState=${dc.readyState}`,
      );
    }
    return sent;
  };

  const cleanup = () => {
    if (ended) return;
    ended = true;
    recordRachelDiagEvent('webrtc_closed');
    clearSpeakingResetTimer();
    clearSpeakerRouteTimer();
    clearGestureRetry();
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
    try {
      audio.pause();
    } catch {
      // ignore
    }
    audio.srcObject = null;
    if (ownsAudioElement) {
      try {
        audio.remove();
      } catch {
        // ignore
      }
    }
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
        recordRachelDiagEvent('webrtc_session_started');
        onStatus('listening');
        if (initialInstruction) {
          sendInstruction(initialInstruction, 'init_instruction');
        } else if (greet) {
          sendInstruction(
            "Tori just activated voice. Greet her warmly in one very short sentence as Rachel, like 'Hey Tori, what do you need?' and wait for her to speak.",
            'wake_greet',
          );
        }
        while (pendingInstructions.length > 0) {
          const nextInst = pendingInstructions.shift();
          if (nextInst) {
            sendInstruction(nextInst);
          }
        }
        while (pendingCommentary.length > 0) {
          const nextComm = pendingCommentary.shift();
          if (nextComm) {
            sendCommentary(nextComm);
          }
        }
        onReady?.();
      } else if (ev.type === 'session.input_transcript.delta') {
        const delta = ev.delta || '';
        heard += delta;
        if (delta && !inputBurstLogged) {
          inputBurstLogged = true;
          recordRachelDiagEvent('webrtc_input_transcript', delta.trim().slice(0, 80));
        }
        onCaption(heard);
        clearSpeakingResetTimer();
        onStatus('listening');
        if (delta) {
          speechWaiters.forEach((w) => w.onInputDelta(delta));
        }
      } else if (ev.type === 'session.output_transcript.delta') {
        lastOutputTranscriptAt = Date.now();
        if (!outputBurstLogged) {
          outputBurstLogged = true;
          recordRachelDiagEvent('webrtc_output_transcript', (ev.delta || '').trim().slice(0, 80));
        }
        onStatus('speaking');
        clearSpeakingResetTimer();
        speakingResetTimer = window.setTimeout(() => {
          speakingResetTimer = null;
          outputBurstLogged = false;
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
          inputBurstLogged = false;
          recordRachelDiagEvent('webrtc_delegation', text.slice(0, 140) || '(empty)');
          void onDelegate(text, (content) => {
            const sent = send({
              type: 'session.commentary.append',
              event_id: `res_${Date.now()}`,
              delegation_id: id,
              content: content.slice(0, 1800),
            });
            if (!sent) {
              recordRachelDiagEvent(
                'webrtc_dc_send_dropped',
                `delegation=${id}, readyState=${dc.readyState}`,
              );
            }
          });
        }, 600);
      } else if (ev.type === 'session.closed') {
        cleanup();
      } else if (ev.type === 'error' || ev.type === 'session.error') {
        const errMsg = ev.error?.message || 'GPT-Live error';
        recordRachelDiagEvent('webrtc_error', errMsg);
        onError(errMsg);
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
    const msg = err instanceof Error ? `${err.name}: ${err.message}` : String(err);
    recordRachelDiagEvent('webrtc_error', msg);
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
      text: string,
      opts: SpeakAndWaitOptions = {},
    ): Promise<SpeakAndWaitResult> => {
      const {
        silenceMs = 1400,
        startTimeoutMs = 10_000,
        maxWaitMs = 45_000,
        signal,
      } = opts;

      const trimmed = text.trim();
      if (!trimmed || ended || signal?.aborted) {
        return 'aborted';
      }

      if (started) {
        if (!sendCommentary(trimmed)) {
          return 'aborted';
        }
      } else {
        pendingCommentary.push(trimmed);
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
              finish('aborted');
            }
          }, startTimeoutMs);

          maxTimer = window.setTimeout(() => {
            maxTimer = null;
            finish('aborted');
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
