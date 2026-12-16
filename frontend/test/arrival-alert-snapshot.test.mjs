import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const sourceUrl = new URL('../src/incomingMessageAlarm.ts', import.meta.url);
const source = await readFile(sourceUrl, 'utf8');
const transpiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 },
}).outputText;
const moduleUrl = `data:text/javascript;base64,${Buffer.from(transpiled).toString('base64')}`;

class MemoryStorage {
  values = new Map();
  getItem(key) { return this.values.has(key) ? this.values.get(key) : null; }
  setItem(key, value) { this.values.set(key, String(value)); }
}

function arrival(overrides = {}) {
  return {
    id: 'arrival-session',
    threadId: 'secondary-thread',
    smsAccountKey: 'secondary',
    status: 'active',
    activatedAt: '2026-08-24T02:00:00Z',
    acknowledgedAt: null,
    lastAlertAt: '2026-08-24T02:00:00Z',
    followupAlertActive: false,
    followupReason: null,
    ...overrides,
  };
}

async function loadAlarmModule() {
  globalThis.localStorage = new MemoryStorage();
  globalThis.localStorage.setItem('assistant-ui-incoming-alarm-enabled', 'false');
  return import(`${moduleUrl}#${Math.random()}`);
}

test('arrival alert repeats only when the server advances its sixty-second alert cycle', async () => {
  const alarm = await loadAlarmModule();
  const first = arrival();
  assert.deepEqual(alarm.processArrivalSessionSnapshot([first]), [first]);
  assert.deepEqual(alarm.processArrivalSessionSnapshot([first]), []);

  const repeated = arrival({ lastAlertAt: '2026-08-24T02:01:00Z', alertCount: 2 });
  assert.deepEqual(alarm.processArrivalSessionSnapshot([repeated]), [repeated]);
  assert.deepEqual(alarm.processArrivalSessionSnapshot([repeated]), []);
});

test('acknowledgement removes the arrival from all later alert snapshots', async () => {
  const alarm = await loadAlarmModule();
  const pending = arrival();
  assert.deepEqual(alarm.processArrivalSessionSnapshot([pending]), [pending]);

  const acknowledged = arrival({ acknowledgedAt: '2026-08-24T02:00:20Z' });
  assert.deepEqual(alarm.processArrivalSessionSnapshot([acknowledged]), []);
  assert.deepEqual(
    alarm.processArrivalSessionSnapshot([arrival({ lastAlertAt: '2026-08-24T02:01:00Z', acknowledgedAt: '2026-08-24T02:00:20Z' })]),
    [],
  );
});

test('simultaneous arrivals stay queued and acknowledgement advances to the next customer', async () => {
  const alarm = await loadAlarmModule();
  const first = arrival({ id: 'arrival-one' });
  const second = arrival({ id: 'arrival-two', threadId: 'primary-thread' });
  const queued = alarm.mergeArrivalAlertQueue([], [first, second], [first, second]);
  assert.deepEqual(queued.map(item => item.id), ['arrival-one', 'arrival-two']);

  const acknowledgedFirst = { ...first, acknowledgedAt: '2026-08-24T02:00:20Z' };
  const advanced = alarm.mergeArrivalAlertQueue(queued, [acknowledgedFirst, second], []);
  assert.deepEqual(advanced.map(item => item.id), ['arrival-two']);
});

test('getArrivalSoundEnabled always returns true even when localStorage alarm setting is false', async () => {
  const alarm = await loadAlarmModule();
  assert.equal(alarm.getArrivalSoundEnabled(), true);
  alarm.setArrivalSoundEnabled(false);
  assert.equal(alarm.getArrivalSoundEnabled(), true);
});

test('processArrivalSessionSnapshot triggers for user sessions without threadId and handles followupAlertActive', async () => {
  const alarm = await loadAlarmModule();
  const userArrival = arrival({
    id: 'user-arrival-1',
    threadId: null,
    smsAccountKey: null,
  });
  const due = alarm.processArrivalSessionSnapshot([userArrival]);
  assert.equal(due.length, 1);
  assert.equal(due[0].id, 'user-arrival-1');
  assert.equal(due[0].followupAlertActive, false);
  assert.equal(due[0].followupReason, null);

  const acknowledged = { ...userArrival, acknowledgedAt: '2026-08-24T02:00:30Z' };
  assert.deepEqual(alarm.processArrivalSessionSnapshot([acknowledged]), []);

  const followup = {
    ...acknowledged,
    followupAlertActive: true,
    followupReason: 'Client arrived 2m ago without a reply.',
    followupAlertAt: '2026-08-24T02:02:00Z',
  };
  const followupDue = alarm.processArrivalSessionSnapshot([followup]);
  assert.equal(followupDue.length, 1);
  assert.equal(followupDue[0].followupAlertActive, true);
  assert.equal(followupDue[0].followupReason, 'Client arrived 2m ago without a reply.');

  // Queue retains acknowledged session while followupAlertActive is true, and drops it once cleared
  const queued = alarm.mergeArrivalAlertQueue([], [followup], followupDue);
  assert.equal(queued.length, 1);
  assert.equal(queued[0].followupAlertActive, true);

  const cleared = { ...followup, followupAlertActive: false, followupReason: null };
  assert.deepEqual(alarm.mergeArrivalAlertQueue(queued, [cleared], []), []);
});

test('deferred arrival triggers brief chime + vibration (not loud siren) and transitions to loud alert when cleared', async () => {
  const createdOscillators = [];
  const vibrateCalls = [];
  const originalWindow = globalThis.window;
  const originalNavigator = globalThis.navigator;

  class FakeAudioContext {
    state = 'running';
    currentTime = 0;
    destination = {};
    async resume() {
      this.state = 'running';
    }
    createGain() {
      return {
        gain: {
          setValueAtTime() {},
          linearRampToValueAtTime() {},
          exponentialRampToValueAtTime() {},
        },
        connect() {},
        disconnect() {},
      };
    }
    createOscillator() {
      const osc = {
        type: 'sine',
        detune: { value: 0 },
        frequency: {
          value: 0,
          setValueAtTime() {},
          exponentialRampToValueAtTime() {},
        },
        startedAt: null,
        stoppedAt: null,
        connect() {},
        disconnect() {},
        start(t) { this.startedAt = t; },
        stop(t) { this.stoppedAt = t; },
      };
      createdOscillators.push(osc);
      return osc;
    }
  }

  globalThis.window = {
    AudioContext: FakeAudioContext,
    setTimeout: globalThis.setTimeout.bind(globalThis),
    clearTimeout: globalThis.clearTimeout.bind(globalThis),
    setInterval: globalThis.setInterval.bind(globalThis),
    clearInterval: globalThis.clearInterval.bind(globalThis),
  };
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: {
      vibrate(pattern) {
        vibrateCalls.push(pattern);
        return true;
      },
    },
  });

  try {
    const alarm = await loadAlarmModule();
    const nowMs = Date.parse('2026-08-24T02:00:00Z');
    const deferredUntil = '2026-08-24T02:15:00Z';
    const deferredSession = arrival({
      id: 'client-b-deferred',
      activatedAt: '2026-08-24T02:00:00Z',
      lastAlertAt: '2026-08-24T02:00:00Z',
      deferredLoudAlertAt: deferredUntil,
    });

    assert.equal(alarm.isSessionDeferredNow(deferredSession, nowMs), true);
    assert.equal(alarm.isSessionDeferredNow({ deferredLoudAlertAt: null }, nowMs), false);
    assert.equal(alarm.isSessionDeferredNow({ deferredLoudAlertAt: '2026-08-24T01:59:00Z' }, nowMs), false);

    // 1. Deferred session triggers brief 2-tone sine chime + vibrate, NOT loud siren, and stays out of loud queue
    const dueWhileDeferred = alarm.processArrivalSessionSnapshot([deferredSession], nowMs);
    assert.deepEqual(dueWhileDeferred, []);
    assert.deepEqual(
      alarm.mergeArrivalAlertQueue([], [deferredSession], [deferredSession], nowMs),
      [],
    );

    const storedSnapshot = JSON.parse(
      globalThis.localStorage.getItem('assistant-ui-arrival-session-alarm-snapshot'),
    );
    assert.equal(storedSnapshot['client-b-deferred'], `2026-08-24T02:00:00Z|deferred|${deferredUntil}`);
    assert.deepEqual(vibrateCalls, [[200, 100, 200]]);
    assert.equal(createdOscillators.length, 2);
    assert.ok(createdOscillators.every((osc) => osc.type === 'sine'));
    assert.ok(createdOscillators.every((osc) => osc.stoppedAt <= 0.8));

    // Polling again while still deferred does not replay the chime
    createdOscillators.length = 0;
    vibrateCalls.length = 0;
    assert.deepEqual(alarm.processArrivalSessionSnapshot([deferredSession], nowMs + 5_000), []);
    assert.equal(createdOscillators.length, 0);
    assert.equal(vibrateCalls.length, 0);

    // 2. When deferredLoudAlertAt clears to null, snapshot key transitions and triggers loud siren + loud modal queue
    const releasedSession = { ...deferredSession, deferredLoudAlertAt: null };
    const dueAfterRelease = alarm.processArrivalSessionSnapshot([releasedSession], nowMs + 10_000);
    assert.equal(dueAfterRelease.length, 1);
    assert.equal(dueAfterRelease[0].id, 'client-b-deferred');
    assert.equal(dueAfterRelease[0].deferredLoudAlertAt, null);

    const releasedSnapshot = JSON.parse(
      globalThis.localStorage.getItem('assistant-ui-arrival-session-alarm-snapshot'),
    );
    assert.equal(releasedSnapshot['client-b-deferred'], '2026-08-24T02:00:00Z');
    assert.equal(createdOscillators.length, 2);
    assert.ok(createdOscillators.every((osc) => osc.type === 'sawtooth'));

    const loudQueue = alarm.mergeArrivalAlertQueue([], [releasedSession], dueAfterRelease, nowMs + 10_000);
    assert.deepEqual(loudQueue.map((item) => item.id), ['client-b-deferred']);

    alarm.stopIncomingAlarm();
  } finally {
    if (originalWindow === undefined) {
      delete globalThis.window;
    } else {
      globalThis.window = originalWindow;
    }
    if (originalNavigator === undefined) {
      delete globalThis.navigator;
    } else {
      Object.defineProperty(globalThis, 'navigator', {
        configurable: true,
        value: originalNavigator,
      });
    }
  }
});

test('markArrivalAlertHandled suppresses stale in-flight poll re-enqueue while allowing a genuinely new followup alert', async () => {
  const alarm = await loadAlarmModule();
  const nowMs = Date.parse('2026-08-24T02:00:10Z');
  const initial = arrival({
    id: 'arrival-open-loop',
    lastAlertAt: '2026-08-24T02:00:00Z',
    activatedAt: '2026-08-24T02:00:00Z',
    acknowledgedAt: null,
    followupAlertActive: false,
  });

  // Initial arrival triggers once
  const firstDue = alarm.processArrivalSessionSnapshot([initial], nowMs);
  assert.equal(firstDue.length, 1);

  // User taps "Open conversation" -> mark handled locally
  alarm.markArrivalAlertHandled(initial, nowMs);
  assert.equal(alarm.isArrivalAlertHandled(initial, nowMs), true);

  // Stale/in-flight poll with identical unacknowledged session must NOT re-enqueue or re-trigger
  assert.deepEqual(alarm.processArrivalSessionSnapshot([initial], nowMs + 1000), []);
  assert.deepEqual(alarm.mergeArrivalAlertQueue([], [initial], [initial], nowMs + 1000), []);
  assert.deepEqual(alarm.mergeArrivalAlertQueue([initial], [initial], [], nowMs + 1000), []);

  // A genuinely new follow-up alert later has a distinct key and MUST trigger
  const followup = arrival({
    id: 'arrival-open-loop',
    lastAlertAt: '2026-08-24T02:00:00Z',
    activatedAt: '2026-08-24T02:00:00Z',
    acknowledgedAt: '2026-08-24T02:00:10Z',
    followupAlertActive: true,
    followupAlertAt: '2026-08-24T02:02:10Z',
    followupReason: 'Client waiting 2m without a reply.',
  });
  assert.equal(alarm.isArrivalAlertHandled(followup, nowMs + 130_000), false);
  const followupDue = alarm.processArrivalSessionSnapshot([followup], nowMs + 130_000);
  assert.equal(followupDue.length, 1);
  assert.equal(followupDue[0].followupAlertActive, true);

  // Once user opens the follow-up alert, it must not re-enqueue on subsequent polls or tab switches
  alarm.markArrivalAlertHandled(followup, nowMs + 135_000);
  assert.deepEqual(alarm.mergeArrivalAlertQueue([], [followup], followupDue, nowMs + 136_000), []);
  assert.deepEqual(alarm.mergeArrivalAlertQueue(followupDue, [followup], [], nowMs + 136_000), []);
});

test('App.tsx openArrival acknowledges backend + stops siren + suppresses modal on /arrivals, and ArrivalProviderView preserves mobile composer layout', async () => {
  const [appSrc, providerSrc] = await Promise.all([
    readFile(new URL('../src/App.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/ArrivalProviderView.tsx', import.meta.url), 'utf8'),
  ]);

  assert.match(
    appSrc,
    /const showCustomerArrivalModal = Boolean\(\s*customerArrivalAlert\s*&& !isStandalone\s*&& view !== 'arrivals',\s*\);/,
  );

  const openArrivalBlock = appSrc.match(/const openArrival = \(\) => \{[\s\S]*?\n  \};/);
  assert.ok(openArrivalBlock, 'Expected openArrival handler in App.tsx');
  assert.match(openArrivalBlock[0], /stopIncomingAlarm\(\);/);
  assert.match(openArrivalBlock[0], /markArrivalAlertHandled\(arrival,/);
  assert.match(openArrivalBlock[0], /acknowledgeArrivalSession\(arrival\.id\)/);

  assert.match(providerSrc, /className="min-h-0 min-w-0 flex-1 space-y-3 overflow-y-auto bg-slate-50 p-4"/);
  assert.match(providerSrc, /className="min-w-0 shrink-0 border-t border-slate-200 bg-white"/);
});

test('startManualWakeupAlarm / stopManualWakeupAlarm layer air raid siren + high-pitched piezo squeal and are wired to admin_manual_alarm + alert_silenced in App.tsx', async () => {
  const createdOscillators = [];
  const createdGains = [];
  const vibrateCalls = [];
  let clearedIntervals = 0;
  const originalWindow = globalThis.window;
  const originalNavigator = globalThis.navigator;

  class FakeAudioContext {
    state = 'running';
    currentTime = 0;
    destination = {};
    async resume() {
      this.state = 'running';
    }
    createGain() {
      const gainNode = {
        disconnected: false,
        gain: {
          setValueAtTime() {},
          linearRampToValueAtTime() {},
          exponentialRampToValueAtTime() {},
        },
        connect() {},
        disconnect() {
          this.disconnected = true;
        },
      };
      createdGains.push(gainNode);
      return gainNode;
    }
    createOscillator() {
      const freqCalls = [];
      const osc = {
        type: 'sine',
        detune: { value: 0 },
        frequency: {
          value: 0,
          setValueAtTime(val, t) { freqCalls.push({ kind: 'set', val, t }); },
          exponentialRampToValueAtTime(val, t) { freqCalls.push({ kind: 'exp', val, t }); },
        },
        freqCalls,
        startedAt: null,
        stoppedCount: 0,
        disconnected: false,
        connect() {},
        disconnect() {
          this.disconnected = true;
        },
        start(t) { this.startedAt = t; },
        stop() { this.stoppedCount += 1; },
      };
      createdOscillators.push(osc);
      return osc;
    }
  }

  globalThis.window = {
    AudioContext: FakeAudioContext,
    setTimeout: globalThis.setTimeout.bind(globalThis),
    clearTimeout: globalThis.clearTimeout.bind(globalThis),
    setInterval: () => 4242,
    clearInterval: () => { clearedIntervals += 1; },
  };
  Object.defineProperty(globalThis, 'navigator', {
    configurable: true,
    value: {
      vibrate(pattern) {
        vibrateCalls.push(pattern);
        return true;
      },
    },
  });

  try {
    const alarm = await loadAlarmModule();
    assert.equal(typeof alarm.startManualWakeupAlarm, 'function');
    assert.equal(typeof alarm.stopManualWakeupAlarm, 'function');

    alarm.startManualWakeupAlarm();
    assert.equal(createdOscillators.length, 4);
    const sawtoothOscs = createdOscillators.filter((osc) => osc.type === 'sawtooth');
    const squareOscs = createdOscillators.filter((osc) => osc.type === 'square');
    const lfoOscs = createdOscillators.filter((osc) => osc.type === 'sine');
    assert.equal(sawtoothOscs.length, 2);
    assert.equal(squareOscs.length, 1);
    assert.equal(lfoOscs.length, 1);
    assert.ok(sawtoothOscs.every((osc) => osc.freqCalls.some((c) => c.val === 480) && osc.freqCalls.some((c) => c.val === 1450)));
    assert.ok(squareOscs[0].freqCalls.some((c) => c.val === 3475));
    assert.ok(lfoOscs[0].freqCalls.some((c) => c.val === 14));
    assert.equal(createdGains.length, 4);

    // Calling stopManualWakeupAlarm stops and disconnects every oscillator and gain node
    alarm.stopManualWakeupAlarm();
    assert.equal(clearedIntervals, 1);
    assert.ok(createdOscillators.every((osc) => osc.disconnected && osc.stoppedCount >= 2));
    assert.ok(createdGains.every((gain) => gain.disconnected));
    assert.equal(vibrateCalls.at(-1), 0);

    // Calling stopIncomingAlarm also stops an active manual wakeup alarm
    createdOscillators.length = 0;
    createdGains.length = 0;
    alarm.startManualWakeupAlarm();
    assert.equal(createdOscillators.length, 4);
    alarm.stopIncomingAlarm();
    assert.equal(clearedIntervals, 2);
    assert.ok(createdOscillators.every((osc) => osc.disconnected));
    assert.ok(createdGains.every((gain) => gain.disconnected));
  } finally {
    if (originalWindow === undefined) {
      delete globalThis.window;
    } else {
      globalThis.window = originalWindow;
    }
    if (originalNavigator === undefined) {
      delete globalThis.navigator;
    } else {
      Object.defineProperty(globalThis, 'navigator', {
        configurable: true,
        value: originalNavigator,
      });
    }
  }

  const appSrc = await readFile(new URL('../src/App.tsx', import.meta.url), 'utf8');
  assert.match(appSrc, /import\s*\{[\s\S]*startManualWakeupAlarm[\s\S]*stopManualWakeupAlarm[\s\S]*\}\s*from '\.\/incomingMessageAlarm'/);
  const nativeSseBlock = appSrc.match(/const handleNativeSse = \(event: Event\) => \{[\s\S]*?\n    \};/);
  assert.ok(nativeSseBlock, 'Expected handleNativeSse handler in App.tsx');
  assert.match(nativeSseBlock[0], /detail\?\.type === 'admin_manual_alarm'[\s\S]*startManualWakeupAlarm\(\);/);
  assert.match(nativeSseBlock[0], /detail\?\.type === 'alert_silenced'[\s\S]*stopManualWakeupAlarm\(\);/);
});
