import type { ArrivalSession, CalendarBooking, ThreadListItem } from './api';
import { getUserNativeBridge } from './useArrivalVoiceCall';

const ENABLED_KEY = 'assistant-ui-incoming-alarm-enabled';
const VOLUME_KEY = 'assistant-ui-incoming-alarm-volume';
const THREAD_SNAPSHOT_KEY = 'assistant-ui-customer-arrival-alarm-snapshot';
const ARRIVAL_SESSION_SNAPSHOT_KEY = 'assistant-ui-arrival-session-alarm-snapshot';
const BOOKING_SEEN_KEY = 'assistant-ui-booking-alarm-seen-v2';
const BOOKING_RESCHEDULE_SNAPSHOT_KEY = 'assistant-ui-booking-reschedule-snapshot-v1';
const MAX_SEEN_BOOKINGS = 5000;

export interface IncomingAlarmSettings {
  enabled: boolean;
  volume: number;
}

export interface CustomerArrivalAlert extends ArrivalSession {
  followupAlertActive?: boolean;
  followupReason?: string | null;
}

let audioContext: AudioContext | null = null;
let activeSirens: Array<{ stop: () => void }> = [];
let activeContinuousSiren: { stop: () => void } | null = null;
let activeManualWakeupAlarm: { stop: () => void } | null = null;
let activeBookingEndRingtoneStop: (() => void) | null = null;
let activeBookingEndRingtoneTimer: number | null = null;

export function getIncomingAlarmSettings(): IncomingAlarmSettings {
  const savedVolume = Number.parseInt(localStorage.getItem(VOLUME_KEY) || '65', 10);
  return {
    enabled: localStorage.getItem(ENABLED_KEY) === 'true',
    volume: Number.isFinite(savedVolume) ? Math.min(100, Math.max(0, savedVolume)) : 65,
  };
}

export function setIncomingAlarmEnabled(enabled: boolean) {
  localStorage.setItem(ENABLED_KEY, String(enabled));
}

export function setIncomingAlarmVolume(volume: number) {
  localStorage.setItem(VOLUME_KEY, String(Math.min(100, Math.max(0, Math.round(volume)))));
}

function getAudioContext(): AudioContext {
  if (!audioContext) {
    const AudioContextConstructor = window.AudioContext
      || (window as typeof window & { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioContextConstructor) throw new Error('This browser does not support Web Audio.');
    audioContext = new AudioContextConstructor();
  }
  return audioContext;
}

export async function unlockIncomingAlarmAudio() {
  const context = getAudioContext();
  if (context.state === 'suspended') await context.resume();
}

/** Two short, gentle sine beeps (~880 Hz, ~140ms each with ~120ms gap) for Question / Assistant alerts. */
export async function playQuestionAlertBeeps(): Promise<void> {
  if (typeof window === 'undefined') return;
  const context = getAudioContext();
  if (context.state === 'suspended') {
    await context.resume();
  }
  const now = context.currentTime;
  const beepDuration = 0.14;
  const gap = 0.12;
  const offsets = [0, beepDuration + gap];

  const oscillator = context.createOscillator();
  const gain = context.createGain();
  oscillator.type = 'sine';
  oscillator.frequency.setValueAtTime(880, now);
  gain.gain.setValueAtTime(0.0001, now);

  offsets.forEach((offset) => {
    const start = now + offset;
    const end = start + beepDuration;
    gain.gain.setValueAtTime(0.0001, start);
    gain.gain.linearRampToValueAtTime(0.14, start + 0.015);
    gain.gain.setValueAtTime(0.14, end - 0.02);
    gain.gain.linearRampToValueAtTime(0.0001, end);
  });

  oscillator.connect(gain);
  gain.connect(context.destination);
  oscillator.start(now);
  oscillator.stop(now + offsets[offsets.length - 1] + beepDuration + 0.02);
}

export function unlockVoiceRingtoneAudio(): void {
  try {
    const context = getAudioContext();
    if (context.state === 'suspended') {
      void context.resume().catch(() => {});
    }
  } catch {
    // Ignore environments where Web Audio is unavailable.
  }
}

export function startIncomingCallRingtone(): () => void {
  let stopped = false;
  let activeNodes: Array<{ oscillator: OscillatorNode; gain: GainNode }> = [];

  const stopActiveNodes = () => {
    activeNodes.forEach(({ oscillator, gain }) => {
      try { oscillator.stop(); } catch { /* already stopped */ }
      try { oscillator.disconnect(); } catch { /* already disconnected */ }
      try { gain.disconnect(); } catch { /* already disconnected */ }
    });
    activeNodes = [];
  };

  const playRingBurst = () => {
    if (stopped) return;
    navigator.vibrate?.([250, 150, 250]);
    try {
      const context = getAudioContext();
      void context.resume().catch(() => {});
      stopActiveNodes();

      const now = context.currentTime;
      const bursts = [0, 0.36];
      const nextNodes: Array<{ oscillator: OscillatorNode; gain: GainNode }> = [];

      [440, 480].forEach((frequency) => {
        const oscillator = context.createOscillator();
        const gain = context.createGain();
        oscillator.type = 'sine';
        oscillator.frequency.value = frequency;
        gain.gain.setValueAtTime(0.0001, now);

        bursts.forEach((offset) => {
          const start = now + offset;
          const end = start + 0.24;
          gain.gain.setValueAtTime(0.0001, start);
          gain.gain.linearRampToValueAtTime(0.075, start + 0.02);
          gain.gain.setValueAtTime(0.075, end - 0.03);
          gain.gain.linearRampToValueAtTime(0.0001, end);
        });

        oscillator.connect(gain);
        gain.connect(context.destination);
        oscillator.start(now);
        oscillator.stop(now + 0.7);
        nextNodes.push({ oscillator, gain });
      });

      activeNodes = nextNodes;
    } catch {
      // Ignore Web Audio errors when autoplay is blocked before gesture unlock.
    }
  };

  playRingBurst();
  const intervalId = window.setInterval(playRingBurst, 3000);

  return () => {
    if (stopped) return;
    stopped = true;
    window.clearInterval(intervalId);
    stopActiveNodes();
    navigator.vibrate?.(0);
  };
}

export function stopBookingEndRingtone(): void {
  if (activeBookingEndRingtoneTimer !== null && typeof window !== 'undefined') {
    window.clearTimeout(activeBookingEndRingtoneTimer);
    activeBookingEndRingtoneTimer = null;
  }
  if (activeBookingEndRingtoneStop) {
    const stop = activeBookingEndRingtoneStop;
    activeBookingEndRingtoneStop = null;
    stop();
  }
}

export function startBookingEndRingtone(durationMs = 30_000): () => void {
  stopBookingEndRingtone();
  if (typeof window === 'undefined') {
    return () => {};
  }
  const stopRing = startIncomingCallRingtone();
  let stopped = false;
  const stop = () => {
    if (stopped) return;
    stopped = true;
    if (activeBookingEndRingtoneTimer !== null) {
      window.clearTimeout(activeBookingEndRingtoneTimer);
      activeBookingEndRingtoneTimer = null;
    }
    if (activeBookingEndRingtoneStop === stop) {
      activeBookingEndRingtoneStop = null;
    }
    stopRing();
  };
  activeBookingEndRingtoneStop = stop;
  if (Number.isFinite(durationMs) && durationMs > 0) {
    activeBookingEndRingtoneTimer = window.setTimeout(stop, durationMs);
  }
  return stop;
}

export function getArrivalSoundEnabled(): boolean {
  return true;
}

export function setArrivalSoundEnabled(_enabled: boolean) {
  setIncomingAlarmEnabled(true);
}

export function stopManualWakeupAlarm(): void {
  if (activeManualWakeupAlarm) {
    const alarm = activeManualWakeupAlarm;
    activeManualWakeupAlarm = null;
    alarm.stop();
  }
}

export function stopIncomingAlarm() {
  stopManualWakeupAlarm();
  if (activeContinuousSiren) {
    activeContinuousSiren.stop();
    activeContinuousSiren = null;
  }
  activeSirens.forEach((siren) => siren.stop());
  activeSirens = [];
}

export function startManualWakeupAlarm(volume?: number): void {
  if (activeManualWakeupAlarm || typeof window === 'undefined') return;
  let stopped = false;
  let activeCycle: { oscillators: OscillatorNode[]; gains: GainNode[] } | null = null;

  const stopActiveCycle = () => {
    if (!activeCycle) return;
    activeCycle.oscillators.forEach((oscillator) => {
      try { oscillator.stop(); } catch { /* already stopped */ }
      try { oscillator.disconnect(); } catch { /* already disconnected */ }
    });
    activeCycle.gains.forEach((gainNode) => {
      try { gainNode.disconnect(); } catch { /* already disconnected */ }
    });
    activeCycle = null;
  };

  const playCycle = () => {
    if (stopped) return;
    navigator.vibrate?.([400, 120, 400, 120, 400]);
    try {
      const context = getAudioContext();
      if (context.state === 'suspended') {
        void context.resume().catch(() => {});
      }
      stopActiveCycle();

      const selectedVolume = volume ?? Math.max(85, getIncomingAlarmSettings().volume);
      const level = Math.min(1, Math.max(0, selectedVolume / 100));
      if (level === 0) return;

      const now = context.currentTime;
      const duration = 2.2;

      const master = context.createGain();
      master.gain.setValueAtTime(0.0001, now);
      master.gain.exponentialRampToValueAtTime(Math.max(0.0001, level * 0.36), now + 0.08);
      master.gain.setValueAtTime(Math.max(0.0001, level * 0.36), now + duration - 0.1);
      master.gain.exponentialRampToValueAtTime(0.0001, now + duration);
      master.connect(context.destination);

      // Layer 1: Sweeping Air Raid Siren (480 Hz -> 1,450 Hz -> 480 Hz over 2.2s)
      const sirenGain = context.createGain();
      sirenGain.gain.setValueAtTime(0.55, now);
      sirenGain.connect(master);

      const sirenOscillators = [-9, 9].map((detune) => {
        const oscillator = context.createOscillator();
        oscillator.type = 'sawtooth';
        oscillator.detune.value = detune;
        oscillator.frequency.setValueAtTime(480, now);
        oscillator.frequency.exponentialRampToValueAtTime(1450, now + 1.1);
        oscillator.frequency.exponentialRampToValueAtTime(480, now + duration);
        oscillator.connect(sirenGain);
        oscillator.start(now);
        oscillator.stop(now + duration + 0.05);
        return oscillator;
      });

      // Layer 2: Piercing High-Pitched Piezo Squeal (3,100-3,850 Hz, 14 Hz rapid warble + pulsing chirp)
      const squealGain = context.createGain();
      squealGain.gain.setValueAtTime(0.0001, now);
      const pulsePeriod = 0.22;
      for (let offset = 0; offset < duration; offset += pulsePeriod) {
        const pulseStart = now + offset;
        const pulseHighEnd = Math.min(now + duration, pulseStart + 0.14);
        const pulseEnd = Math.min(now + duration, pulseStart + pulsePeriod);
        squealGain.gain.setValueAtTime(0.06, pulseStart);
        squealGain.gain.linearRampToValueAtTime(0.48, Math.min(now + duration, pulseStart + 0.012));
        squealGain.gain.setValueAtTime(0.48, pulseHighEnd);
        squealGain.gain.linearRampToValueAtTime(0.06, pulseEnd);
      }
      squealGain.connect(master);

      const squealOsc = context.createOscillator();
      squealOsc.type = 'square';
      squealOsc.frequency.setValueAtTime(3475, now);

      const warbleLfo = context.createOscillator();
      warbleLfo.type = 'sine';
      warbleLfo.frequency.setValueAtTime(14, now);

      const warbleDepth = context.createGain();
      warbleDepth.gain.setValueAtTime(375, now);

      warbleLfo.connect(warbleDepth);
      warbleDepth.connect(squealOsc.frequency);
      squealOsc.connect(squealGain);

      squealOsc.start(now);
      warbleLfo.start(now);
      squealOsc.stop(now + duration + 0.05);
      warbleLfo.stop(now + duration + 0.05);

      activeCycle = {
        oscillators: [...sirenOscillators, squealOsc, warbleLfo],
        gains: [sirenGain, squealGain, warbleDepth, master],
      };
    } catch {
      // Ignore Web Audio errors when autoplay is blocked before gesture unlock.
    }
  };

  activeSirens.forEach((siren) => siren.stop());
  activeSirens = [];

  playCycle();
  const intervalId = window.setInterval(playCycle, 2200);

  activeManualWakeupAlarm = {
    stop: () => {
      if (stopped) return;
      stopped = true;
      window.clearInterval(intervalId);
      stopActiveCycle();
      navigator.vibrate?.(0);
    },
  };
}

export function startContinuousArrivalSiren(volume?: number): void {
  if (activeContinuousSiren || typeof window === 'undefined') return;
  let stopped = false;
  let activeCycle: { oscillators: OscillatorNode[]; master: GainNode } | null = null;

  const stopActiveCycle = () => {
    if (!activeCycle) return;
    activeCycle.oscillators.forEach((oscillator) => {
      try { oscillator.stop(); } catch { /* already stopped */ }
      try { oscillator.disconnect(); } catch { /* already disconnected */ }
    });
    try { activeCycle.master.disconnect(); } catch { /* already disconnected */ }
    activeCycle = null;
  };

  const playCycle = () => {
    if (stopped) return;
    navigator.vibrate?.([300, 150, 300]);
    try {
      const context = getAudioContext();
      if (context.state === 'suspended') {
        void context.resume().catch(() => {});
      }
      stopActiveCycle();

      const selectedVolume = volume ?? getIncomingAlarmSettings().volume;
      const level = Math.min(1, Math.max(0, selectedVolume / 100));
      if (level === 0) return;

      const now = context.currentTime;
      const duration = 2.2;
      const master = context.createGain();
      master.gain.setValueAtTime(0.0001, now);
      master.gain.exponentialRampToValueAtTime(Math.max(0.0001, level * 0.22), now + 0.12);
      master.gain.setValueAtTime(Math.max(0.0001, level * 0.22), now + duration - 0.15);
      master.gain.exponentialRampToValueAtTime(0.0001, now + duration);
      master.connect(context.destination);

      const oscillators = [-9, 9].map((detune) => {
        const oscillator = context.createOscillator();
        oscillator.type = 'sawtooth';
        oscillator.detune.value = detune;
        oscillator.frequency.setValueAtTime(410, now);
        oscillator.frequency.exponentialRampToValueAtTime(880, now + 1.1);
        oscillator.frequency.exponentialRampToValueAtTime(410, now + duration);
        oscillator.connect(master);
        oscillator.start(now);
        oscillator.stop(now + duration + 0.05);
        return oscillator;
      });

      activeCycle = { oscillators, master };
    } catch {
      // Ignore Web Audio errors when autoplay is blocked before gesture unlock.
    }
  };

  activeSirens.forEach((siren) => siren.stop());
  activeSirens = [];

  playCycle();
  const intervalId = window.setInterval(playCycle, 2200);

  activeContinuousSiren = {
    stop: () => {
      if (stopped) return;
      stopped = true;
      window.clearInterval(intervalId);
      stopActiveCycle();
      navigator.vibrate?.(0);
    },
  };
}

export async function playAirRaidSiren(volume?: number, durationMs = 6500) {
  if (activeContinuousSiren) return;
  stopIncomingAlarm();
  const context = getAudioContext();
  if (context.state === 'suspended') await context.resume();

  const selectedVolume = volume ?? getIncomingAlarmSettings().volume;
  const level = Math.min(1, Math.max(0, selectedVolume / 100));
  if (level === 0) return;
  const now = context.currentTime;
  const duration = Math.max(1, durationMs / 1000);
  const master = context.createGain();
  master.gain.setValueAtTime(0.0001, now);
  master.gain.exponentialRampToValueAtTime(Math.max(0.0001, level * 0.22), now + 0.12);
  master.gain.setValueAtTime(Math.max(0.0001, level * 0.22), now + duration - 0.25);
  master.gain.exponentialRampToValueAtTime(0.0001, now + duration);
  master.connect(context.destination);

  const oscillators = [-9, 9].map((detune) => {
    const oscillator = context.createOscillator();
    oscillator.type = 'sawtooth';
    oscillator.detune.value = detune;
    for (let offset = 0; offset < duration; offset += 2.2) {
      const start = now + offset;
      const peak = Math.min(now + duration, start + 1.1);
      const end = Math.min(now + duration, start + 2.2);
      oscillator.frequency.setValueAtTime(410, start);
      oscillator.frequency.exponentialRampToValueAtTime(880, peak);
      oscillator.frequency.exponentialRampToValueAtTime(410, end);
    }
    oscillator.connect(master);
    oscillator.start(now);
    oscillator.stop(now + duration + 0.05);
    return oscillator;
  });

  const siren = {
    stop: () => {
      oscillators.forEach((oscillator) => {
        try { oscillator.stop(); } catch { /* already stopped */ }
        oscillator.disconnect();
      });
      master.disconnect();
    },
  };
  activeSirens = [siren];
  window.setTimeout(() => {
    if (activeSirens.includes(siren)) activeSirens = [];
  }, durationMs + 200);
}

export function isSessionDeferredNow(
  session: Pick<ArrivalSession, 'deferredLoudAlertAt'> | null | undefined,
  nowMs: number = Date.now(),
): boolean {
  if (!session?.deferredLoudAlertAt) return false;
  const deferredUntilMs = Date.parse(session.deferredLoudAlertAt);
  return Number.isFinite(deferredUntilMs) && deferredUntilMs > nowMs;
}

export async function playDeferredArrivalChime(volume?: number): Promise<void> {
  if (typeof navigator !== 'undefined') {
    navigator.vibrate?.([200, 100, 200]);
  }
  const context = getAudioContext();
  if (context.state === 'suspended') await context.resume();

  const selectedVolume = volume ?? getIncomingAlarmSettings().volume;
  const level = Math.min(1, Math.max(0, selectedVolume / 100));
  if (level === 0) return;

  const now = context.currentTime;
  const peakGain = Math.max(0.0001, level * 0.16);
  const notes: Array<{ frequency: number; startOffset: number; duration: number }> = [
    { frequency: 587.33, startOffset: 0, duration: 0.3 },
    { frequency: 880, startOffset: 0.28, duration: 0.42 },
  ];

  notes.forEach(({ frequency, startOffset, duration }) => {
    const oscillator = context.createOscillator();
    const gain = context.createGain();
    const start = now + startOffset;
    const end = start + duration;
    oscillator.type = 'sine';
    oscillator.frequency.setValueAtTime(frequency, start);
    gain.gain.setValueAtTime(0.0001, start);
    gain.gain.linearRampToValueAtTime(peakGain, start + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, end);
    oscillator.connect(gain);
    gain.connect(context.destination);
    oscillator.start(start);
    oscillator.stop(end + 0.02);
  });
}

export async function playBookingAlarm(durationMs = 30000) {
  stopIncomingAlarm();
  const context = getAudioContext();
  if (context.state === 'suspended') await context.resume();

  const now = context.currentTime;
  const duration = Math.max(1, durationMs / 1000);
  const master = context.createGain();
  master.gain.setValueAtTime(0.0001, now);
  master.gain.linearRampToValueAtTime(0.32, now + 0.03);
  master.connect(context.destination);

  const oscillators = [880, 1175].map((frequency, index) => {
    const oscillator = context.createOscillator();
    const gain = context.createGain();
    oscillator.type = 'square';
    oscillator.frequency.value = frequency;
    gain.gain.setValueAtTime(0.0001, now);
    for (let offset = index * 0.16; offset < duration; offset += 1.25) {
      const start = now + offset;
      const end = Math.min(now + duration, start + 0.28);
      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.linearRampToValueAtTime(0.7, start + 0.015);
      gain.gain.setValueAtTime(0.7, Math.max(start + 0.015, end - 0.025));
      gain.gain.linearRampToValueAtTime(0.0001, end);
    }
    oscillator.connect(gain);
    gain.connect(master);
    oscillator.start(now);
    oscillator.stop(now + duration + 0.05);
    return { oscillator, gain };
  });

  const alarm = {
    stop: () => {
      oscillators.forEach(({ oscillator, gain }) => {
        try { oscillator.stop(); } catch { /* already stopped */ }
        oscillator.disconnect();
        gain.disconnect();
      });
      master.disconnect();
    },
  };
  activeSirens = [alarm];
  window.setTimeout(() => {
    if (activeSirens.includes(alarm)) activeSirens = [];
  }, durationMs + 200);
}

export async function dismissArrivalPushNotification(sessionId: string, remainingCount?: number) {
  if (!('serviceWorker' in navigator)) return;
  try {
    const registration = await navigator.serviceWorker.ready;
    registration.active?.postMessage({
      type: 'arrival-acknowledged',
      sessionId,
      remainingCount: typeof remainingCount === 'number' ? remainingCount : null,
    });
  } catch {
    // The server acknowledgement remains authoritative if browser cleanup fails.
  }
}

interface SeenBookings {
  ids: string[];
  fingerprints: string[];
}

let seenBookingsFallback: SeenBookings | null = null;

function bookingFingerprint(booking: CalendarBooking): string {
  const normalizeText = (value: string | null | undefined) => (
    String(value || '').trim().replace(/\s+/g, ' ').toLocaleLowerCase()
  );
  const normalizeTime = (value: string | null | undefined) => {
    const timestamp = Date.parse(String(value || ''));
    return Number.isFinite(timestamp) ? String(timestamp) : normalizeText(value);
  };
  return [
    normalizeText(booking.customerPhone).replace(/\s+/g, ''),
    normalizeText(booking.summary),
    normalizeTime(booking.startTime),
    normalizeTime(booking.endTime),
  ].join('|');
}

function readSeenBookings(): SeenBookings | null {
  try {
    const raw = localStorage.getItem(BOOKING_SEEN_KEY);
    if (!raw) return seenBookingsFallback;
    const parsed = JSON.parse(raw) as Partial<SeenBookings>;
    if (!Array.isArray(parsed.ids) || !Array.isArray(parsed.fingerprints)) return seenBookingsFallback;
    const state = {
      ids: parsed.ids.filter((value): value is string => typeof value === 'string'),
      fingerprints: parsed.fingerprints.filter((value): value is string => typeof value === 'string'),
    };
    seenBookingsFallback = state;
    return state;
  } catch {
    return seenBookingsFallback;
  }
}

function writeSeenBookings(state: SeenBookings) {
  const bounded = {
    ids: state.ids.slice(-MAX_SEEN_BOOKINGS),
    fingerprints: state.fingerprints.slice(-MAX_SEEN_BOOKINGS),
  };
  seenBookingsFallback = bounded;
  try {
    localStorage.setItem(BOOKING_SEEN_KEY, JSON.stringify(bounded));
  } catch {
    // The in-memory fallback still prevents repeats during this app session.
  }
}

export function processBookingSnapshot(bookings: CalendarBooking[]): CalendarBooking[] {
  const previous = readSeenBookings();
  const previousIds = new Set(previous?.ids || []);
  const previousFingerprints = new Set(previous?.fingerprints || []);
  const allIds = new Set(previousIds);
  const allFingerprints = new Set(previousFingerprints);
  const newFingerprints = new Set<string>();
  const newlyCreated: CalendarBooking[] = [];

  bookings.forEach((booking) => {
    const id = String(booking.id || '').trim();
    const fingerprint = bookingFingerprint(booking);
    const wasSeen = (id && previousIds.has(id)) || previousFingerprints.has(fingerprint);
    const startTimestamp = Date.parse(String(booking.startTime || ''));
    const isUpcoming = Number.isFinite(startTimestamp) && startTimestamp > Date.now();
    const isScheduled = !booking.status || booking.status === 'scheduled';

    if (id) allIds.add(id);
    allFingerprints.add(fingerprint);
    if (!previous || wasSeen || !isUpcoming || !isScheduled || newFingerprints.has(fingerprint)) return;

    newFingerprints.add(fingerprint);
    newlyCreated.push(booking);
  });

  writeSeenBookings({
    ids: Array.from(allIds),
    fingerprints: Array.from(allFingerprints),
  });
  return newlyCreated;
}

let bookingRescheduleFallback: Record<string, string> | null = null;

function readBookingRescheduleSnapshot(): Record<string, string> | null {
  try {
    const raw = localStorage.getItem(BOOKING_RESCHEDULE_SNAPSHOT_KEY);
    if (!raw) return bookingRescheduleFallback;
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return bookingRescheduleFallback;
    const record: Record<string, string> = {};
    for (const [key, value] of Object.entries(parsed)) {
      if (typeof value === 'string') record[key] = value;
    }
    bookingRescheduleFallback = record;
    return record;
  } catch {
    return bookingRescheduleFallback;
  }
}

export function processBookingRescheduleSnapshot(bookings: CalendarBooking[]): CalendarBooking[] {
  const previous = readBookingRescheduleSnapshot();
  const nextSnapshot: Record<string, string> = {};
  const rescheduled: CalendarBooking[] = [];

  bookings.forEach((booking) => {
    const id = String(booking.id || '').trim();
    if (!id) return;
    const timeKey = `${booking.startTime || ''}|${booking.endTime || ''}`;
    nextSnapshot[id] = timeKey;
    const isScheduled = !booking.status || booking.status === 'scheduled';
    if (previous && previous[id] && previous[id] !== timeKey && isScheduled) {
      rescheduled.push(booking);
    }
  });

  bookingRescheduleFallback = nextSnapshot;
  try {
    localStorage.setItem(BOOKING_RESCHEDULE_SNAPSHOT_KEY, JSON.stringify(nextSnapshot));
  } catch {
    // In-memory fallback still prevents repeats during this app session.
  }
  return previous ? rescheduled : [];
}

export function rememberDismissedBooking(booking: CalendarBooking) {
  const previous = readSeenBookings() || { ids: [], fingerprints: [] };
  const ids = new Set(previous.ids);
  const fingerprints = new Set(previous.fingerprints);
  const id = String(booking.id || '').trim();
  if (id) ids.add(id);
  fingerprints.add(bookingFingerprint(booking));
  writeSeenBookings({ ids: Array.from(ids), fingerprints: Array.from(fingerprints) });
}

function readPreviousSnapshot(): Record<string, string> | null {
  try {
    const raw = localStorage.getItem(THREAD_SNAPSHOT_KEY);
    return raw ? JSON.parse(raw) as Record<string, string> : null;
  } catch {
    return null;
  }
}

export function processArrivalThreadSnapshot(threads: ThreadListItem[]) {
  const snapshot: Record<string, string> = {};
  threads.forEach((thread) => {
    snapshot[thread.id] = thread.lastArrivalEventId || '';
  });

  const previous = readPreviousSnapshot();
  localStorage.setItem(THREAD_SNAPSHOT_KEY, JSON.stringify(snapshot));
  if (!previous) return;

  const hasNewCustomerArrival = threads.some((thread) => (
    Boolean(thread.lastArrivalEventId)
    && !thread.lastArrivalSessionId
    && previous[thread.id] !== snapshot[thread.id]
  ));
  if (!hasNewCustomerArrival || !getIncomingAlarmSettings().enabled) return;

  void playAirRaidSiren().catch((error) => {
    console.warn('Customer arrival alarm was blocked by the browser:', error);
  });
}

function toCustomerArrivalAlert(session: ArrivalSession): CustomerArrivalAlert {
  return {
    ...session,
    followupAlertActive: Boolean(session.followupAlertActive),
    followupReason: session.followupReason || null,
  };
}

const handledArrivalAlerts = new Map<string, string>();

export function getArrivalAlertSnapshotKey(
  session: Pick<
    ArrivalSession,
    'lastAlertAt' | 'activatedAt' | 'deferredLoudAlertAt' | 'followupAlertActive' | 'followupAlertAt'
  >,
  nowMs: number = Date.now(),
): string {
  const alertTimestamp = session.lastAlertAt || session.activatedAt || '';
  const isDeferred = isSessionDeferredNow(session, nowMs);
  if (isDeferred) {
    return `${alertTimestamp}|deferred|${session.deferredLoudAlertAt}`;
  }
  if (session.followupAlertActive) {
    return `${alertTimestamp}|followup|${session.followupAlertAt || ''}`;
  }
  return alertTimestamp;
}

export function markArrivalAlertHandled(
  session: Pick<
    ArrivalSession,
    'id' | 'lastAlertAt' | 'activatedAt' | 'deferredLoudAlertAt' | 'followupAlertActive' | 'followupAlertAt'
  >,
  nowMs: number = Date.now(),
): void {
  if (!session?.id) return;
  const key = getArrivalAlertSnapshotKey(session, nowMs);
  if (key) {
    handledArrivalAlerts.set(session.id, key);
  }
}

export function isArrivalAlertHandled(
  session: Pick<
    ArrivalSession,
    'id' | 'lastAlertAt' | 'activatedAt' | 'deferredLoudAlertAt' | 'followupAlertActive' | 'followupAlertAt'
  >,
  nowMs: number = Date.now(),
): boolean {
  if (!session?.id) return false;
  const handledKey = handledArrivalAlerts.get(session.id);
  if (!handledKey) return false;
  return handledKey === getArrivalAlertSnapshotKey(session, nowMs);
}

export function processArrivalSessionSnapshot(
  sessions: ArrivalSession[],
  nowMs: number = Date.now(),
): CustomerArrivalAlert[] {
  const snapshot: Record<string, string> = {};
  const pending = sessions.filter((session) => (
    session.status === 'active'
    && Boolean(session.activatedAt)
    && (!session.acknowledgedAt || Boolean(session.followupAlertActive))
  ));
  pending.forEach((session) => {
    snapshot[session.id] = getArrivalAlertSnapshotKey(session, nowMs);
  });

  let previous: Record<string, string> | null = null;
  try {
    const raw = localStorage.getItem(ARRIVAL_SESSION_SNAPSHOT_KEY);
    previous = raw ? JSON.parse(raw) as Record<string, string> : null;
  } catch {
    previous = null;
  }
  localStorage.setItem(ARRIVAL_SESSION_SNAPSHOT_KEY, JSON.stringify(snapshot));
  const allDue = pending
    .filter((session) => (
      Boolean(snapshot[session.id])
      && previous?.[session.id] !== snapshot[session.id]
      && !isArrivalAlertHandled(session, nowMs)
    ))
    .map(toCustomerArrivalAlert);
  if (allDue.length === 0) return [];

  const deferredDue = allDue.filter((session) => isSessionDeferredNow(session, nowMs));
  const loudDue = allDue.filter((session) => !isSessionDeferredNow(session, nowMs));

  if (getArrivalSoundEnabled() && !getUserNativeBridge()) {
    if (loudDue.length > 0) {
      const allDemo = loudDue.every((session) => session.id.startsWith('demo-sandbox-'));
      if (!allDemo && loudDue.some((session) => Boolean(session.followupAlertActive))) {
        startContinuousArrivalSiren();
      } else {
        const durationMs = allDemo ? 1800 : undefined;
        void playAirRaidSiren(undefined, durationMs).catch((error) => {
          console.warn('Arrival notification sound was blocked by the browser:', error);
        });
      }
    } else if (deferredDue.length > 0) {
      void playDeferredArrivalChime().catch((error) => {
        console.warn('Deferred arrival chime was blocked by the browser:', error);
      });
    }
  }
  return loudDue.sort((left, right) => (
    Date.parse(right.lastAlertAt || right.activatedAt || '')
    - Date.parse(left.lastAlertAt || left.activatedAt || '')
  ));
}

export function mergeArrivalAlertQueue(
  current: CustomerArrivalAlert[],
  sessions: ArrivalSession[],
  dueArrivals: CustomerArrivalAlert[],
  nowMs: number = Date.now(),
): CustomerArrivalAlert[] {
  const pendingById = new Map(
    sessions
      .filter((session) => (
        session.status === 'active'
        && (!session.acknowledgedAt || Boolean(session.followupAlertActive))
        && !isSessionDeferredNow(session, nowMs)
        && !isArrivalAlertHandled(session, nowMs)
      ))
      .map((session) => [session.id, toCustomerArrivalAlert(session)]),
  );
  const next = current.flatMap((session) => {
    const refreshed = pendingById.get(session.id);
    return refreshed ? [refreshed] : [];
  });
  const queuedIds = new Set(next.map((session) => session.id));
  dueArrivals.forEach((session) => {
    if (isSessionDeferredNow(session, nowMs) || isArrivalAlertHandled(session, nowMs)) return;
    const normalized = toCustomerArrivalAlert(session);
    if (!queuedIds.has(normalized.id)) {
      next.push(normalized);
      queuedIds.add(normalized.id);
    }
  });
  return next;
}
