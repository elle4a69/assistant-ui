import { getUserNativeBridge } from '../useArrivalVoiceCall';

export interface OpenAILiveOptions {
  apiBase: string;
  greet?: boolean;
  voice?: string;
  onStatus: (status: 'listening' | 'speaking') => void;
  onCaption: (caption: string) => void;
  onDelegate: (text: string, reply: (content: string) => void) => void | Promise<void>;
  onError: (message: string) => void;
  onEnd: () => void;
}

export interface OpenAILiveConnection {
  stop: () => void;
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
  voice,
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

  const cleanup = () => {
    if (ended) return;
    ended = true;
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
        onStatus('listening');
        if (greet) {
          send({
            type: 'session.instructions.append',
            event_id: 'wake_greet',
            delegation_id: null,
            content:
              "The user just said the wake word. Greet them in a few words, like 'Hi, how can I help?'",
          });
        }
      } else if (ev.type === 'session.input_transcript.delta') {
        heard += ev.delta || '';
        onCaption(heard);
        onStatus('listening');
      } else if (ev.type === 'session.output_transcript.delta') {
        onStatus('speaking');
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
    cleanup();
    const errBody = await res.json().catch(() => ({}));
    throw new Error((errBody as { detail?: string }).detail || 'GPT-Live session failed');
  }

  const result = (await res.json()) as { transport?: { sdp?: string } };
  if (!result.transport?.sdp) {
    cleanup();
    throw new Error('GPT-Live session returned no SDP answer');
  }
  await pc.setRemoteDescription({ type: 'answer', sdp: result.transport.sdp });

  return {
    stop: () => {
      if (!send({ type: 'session.close' })) {
        cleanup();
      }
      window.setTimeout(cleanup, 4000);
    },
  };
};
