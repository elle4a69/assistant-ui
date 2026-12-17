interface SpeechRecognitionAlternativeLike {
  transcript: string;
}

interface SpeechRecognitionResultLike {
  [index: number]: SpeechRecognitionAlternativeLike;
}

interface SpeechRecognitionEventLike {
  resultIndex: number;
  results: ArrayLike<SpeechRecognitionResultLike>;
}

interface SpeechRecognitionLike {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  abort: () => void;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

const getSpeechRecognitionCtor = (): SpeechRecognitionCtor | null => {
  if (typeof window === 'undefined') return null;
  const w = window as unknown as {
    SpeechRecognition?: SpeechRecognitionCtor;
    webkitSpeechRecognition?: SpeechRecognitionCtor;
  };
  return w.SpeechRecognition || w.webkitSpeechRecognition || null;
};

const norm = (s: string): string =>
  s.toLowerCase().replace(/[^a-z0-9 ]/g, ' ').replace(/\s+/g, ' ').trim();

const skeleton = (s: string): string =>
  norm(s)
    .split(' ')
    .filter(Boolean)
    .map((w) => w[0] + w.slice(1).replace(/[aeiouy]/g, ''))
    .join(' ');

export const wakeSupported = (): boolean => getSpeechRecognitionCtor() !== null;

export const startWakeListener = (
  phrase: string,
  onWake: () => void,
  onError: (msg: string) => void,
): (() => void) => {
  const Ctor = getSpeechRecognitionCtor();
  if (!Ctor) return () => {};

  const rec = new Ctor();
  rec.continuous = true;
  rec.interimResults = true;
  rec.lang = 'en-US';

  const target = norm(phrase);
  const targetSk = skeleton(phrase).replace(/^[aeiouy]/, '');
  let active = true;

  rec.onresult = (e) => {
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const heard = e.results[i]?.[0]?.transcript || '';
      if (target && (norm(heard).includes(target) || (targetSk && skeleton(heard).includes(targetSk)))) {
        active = false;
        rec.abort();
        onWake();
        return;
      }
    }
  };

  rec.onerror = (e) => {
    if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
      active = false;
      onError('Microphone permission is needed for the wake word');
    }
  };

  rec.onend = () => {
    if (active) {
      try {
        rec.start();
      } catch {
        // ignore already started
      }
    }
  };

  try {
    rec.start();
  } catch (err) {
    onError(err instanceof Error ? err.message : 'Wake word listener failed');
  }

  return () => {
    active = false;
    try {
      rec.abort();
    } catch {
      // ignore
    }
  };
};
