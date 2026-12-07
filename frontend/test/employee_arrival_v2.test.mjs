import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

async function loadApiModule() {
  const raw = await readFile(new URL('../src/api.ts', import.meta.url), 'utf8');
  const patched = raw.replaceAll('import.meta.env', '({})');
  const transpiled = ts.transpileModule(patched, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  globalThis.fetch = async () => new Response('{}', { status: 200 });
  const dataUrl = `data:text/javascript;base64,${Buffer.from(transpiled).toString('base64')}`;
  return import(`${dataUrl}#${Math.random()}`);
}

async function loadPureClientHelpers() {
  const raw = await readFile(new URL('../src/ArrivalClientView.tsx', import.meta.url), 'utf8');
  const start = raw.indexOf('export const INVITE_TOKEN_STORAGE_KEY');
  const cutoff = raw.indexOf('function formatHobartDateTimeRange');
  assert.ok(start > 0 && cutoff > start, 'Expected pure helper section in ArrivalClientView.tsx');
  const snippet = raw.slice(start, cutoff);
  const transpiled = ts.transpileModule(snippet, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const dataUrl = `data:text/javascript;base64,${Buffer.from(transpiled).toString('base64')}`;
  return import(`${dataUrl}#${Math.random()}`);
}

async function loadVoiceHelpers() {
  const raw = await readFile(new URL('../src/useArrivalVoiceCall.ts', import.meta.url), 'utf8');
  const start = raw.indexOf('export const ICE_CONNECTION_WATCHDOG_MS');
  const cutoff = raw.indexOf('export type VoiceCallPhase');
  assert.ok(start > 0 && cutoff > start, 'Expected constants & formatCallDuration in useArrivalVoiceCall.ts');
  const snippet = raw.slice(start, cutoff);
  const transpiled = ts.transpileModule(snippet, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const dataUrl = `data:text/javascript;base64,${Buffer.from(transpiled).toString('base64')}`;
  return import(`${dataUrl}#${Math.random()}`);
}

class OrderedSessionStorage {
  values = new Map();
  events = [];

  getItem(key) {
    return this.values.has(key) ? this.values.get(key) : null;
  }

  setItem(key, value) {
    this.events.push(`set:${key}=${value}`);
    this.values.set(key, String(value));
  }

  removeItem(key) {
    this.events.push(`remove:${key}`);
    this.values.delete(key);
  }
}

test('employee PII scrubbing redacts AU/E.164 phone numbers while preserving timestamps, UUIDs, prices, and short links', async () => {
  const api = await loadApiModule();
  const text = [
    'Client +61 412 345 678 / 0412-345-678 / (03) 9123 4567 / +1 (555) 234-5678',
    'at 2026-11-26T14:30:00+11:00 id 123e4567-e89b-12d3-a456-426614174000',
    'price $240 link https://example.com/a/AbCdEf1234567890',
  ].join(' ');
  const scrubbed = api.redactPhoneText(text);

  assert.ok(!scrubbed.includes('412'));
  assert.ok(!scrubbed.includes('9123'));
  assert.ok(!scrubbed.includes('555'));
  assert.ok(scrubbed.includes('2026-11-26T14:30:00+11:00'));
  assert.ok(scrubbed.includes('123e4567-e89b-12d3-a456-426614174000'));
  assert.ok(scrubbed.includes('$240'));
  assert.ok(scrubbed.includes('/a/AbCdEf1234567890'));

  const parts = api.parseBookingSummaryParts('Sam 0412 345 678 - Relaxation 60m (Tori)');
  assert.ok(!parts.clientName.includes('0412'));
  assert.equal(parts.serviceName, 'Relaxation 60m');
});

test('arrival ±30m window state transitions cleanly across too_early, open, expired, active, and closed', async () => {
  const api = await loadApiModule();
  const startIso = '2026-11-26T04:00:00.000Z';
  const startMs = Date.parse(startIso);

  const early = api.computeArrivalWindow({
    startTime: startIso,
    beforeMinutes: 30,
    afterMinutes: 30,
    nowMs: startMs - 31 * 60_000,
    bookingStatus: 'scheduled',
    sessionStatus: 'invited',
  });
  assert.equal(early.windowState, 'too_early');
  assert.equal(Date.parse(early.windowOpensAt), startMs - 30 * 60_000);

  const atOpen = api.computeArrivalWindow({
    startTime: startIso,
    beforeMinutes: 30,
    afterMinutes: 30,
    nowMs: startMs - 30 * 60_000,
    bookingStatus: 'scheduled',
    sessionStatus: 'invited',
  });
  assert.equal(atOpen.windowState, 'open');

  const expired = api.computeArrivalWindow({
    startTime: startIso,
    beforeMinutes: 30,
    afterMinutes: 30,
    nowMs: startMs + 31 * 60_000,
    bookingStatus: 'scheduled',
    sessionStatus: 'invited',
  });
  assert.equal(expired.windowState, 'expired');

  const active = api.computeArrivalWindow({
    startTime: startIso,
    beforeMinutes: 30,
    afterMinutes: 30,
    nowMs: startMs + 35 * 60_000,
    bookingStatus: 'scheduled',
    sessionStatus: 'active',
  });
  assert.equal(active.windowState, 'open');

  const cancelled = api.computeArrivalWindow({
    startTime: startIso,
    beforeMinutes: 30,
    afterMinutes: 30,
    nowMs: startMs,
    bookingStatus: 'cancelled',
    sessionStatus: 'invited',
  });
  assert.equal(cancelled.windowState, 'closed');
});

test('ArrivalClientView persists inviteToken in sessionStorage strictly before history.replaceState and survives reloads', async () => {
  const helpers = await loadPureClientHelpers();
  const storage = new OrderedSessionStorage();
  storage.setItem(helpers.SESSION_ID_KEY, 'old-session-id');
  storage.setItem(helpers.SESSION_TOKEN_KEY, 'old-client-token');
  storage.events.length = 0;

  let currentHash = '#invite=TokenAbc123456789';
  const resolvedFirst = helpers.resolveAndPersistArrivalInviteToken(
    currentHash,
    storage,
    () => {
      storage.events.push('history.replaceState');
      currentHash = '';
    },
  );

  assert.equal(resolvedFirst, 'TokenAbc123456789');
  const setIdx = storage.events.indexOf('set:arrival.inviteToken=TokenAbc123456789');
  const replaceIdx = storage.events.indexOf('history.replaceState');
  assert.ok(setIdx >= 0 && replaceIdx > setIdx, 'sessionStorage.setItem must run strictly BEFORE history.replaceState');

  // Simulate full browser reload after hash was stripped to '/arrival'
  const resolvedAfterReload = helpers.resolveAndPersistArrivalInviteToken(currentHash, storage);
  assert.equal(resolvedAfterReload, 'TokenAbc123456789');

  // Opening a different invite clears stale session credentials before saving the new inviteToken
  storage.setItem(helpers.SESSION_ID_KEY, 'active-sess-1');
  storage.setItem(helpers.SESSION_TOKEN_KEY, 'TokenAbc123456789');
  const resolvedSecond = helpers.resolveAndPersistArrivalInviteToken('#invite=BrandNewInvite999', storage);
  assert.equal(resolvedSecond, 'BrandNewInvite999');
  assert.equal(storage.getItem(helpers.SESSION_ID_KEY), null);
  assert.equal(storage.getItem(helpers.SESSION_TOKEN_KEY), null);
  assert.equal(storage.getItem(helpers.INVITE_TOKEN_STORAGE_KEY), 'BrandNewInvite999');

  // Verify adaptive visibility polling intervals
  assert.equal(helpers.getArrivalPollingIntervalMs('open', false), 15_000);
  assert.equal(helpers.getArrivalPollingIntervalMs('expired', true), 2_000);
  assert.equal(helpers.getArrivalPollingIntervalMs('open', true), 2_000);
  assert.equal(helpers.getArrivalPollingIntervalMs('too_early', false), 15_000);
  assert.equal(helpers.getArrivalPollingIntervalMs('expired', false), null);
  assert.equal(helpers.getArrivalPollingIntervalMs('closed', false), null);
});

test('WebRTC voice call watchdog constants, duration formatting, and role-scoped UI surfaces are enforced', async () => {
  const voice = await loadVoiceHelpers();
  assert.equal(voice.ICE_CONNECTION_WATCHDOG_MS, 10_000);
  assert.equal(voice.ICE_CANDIDATE_MAX_BATCH, 64);
  assert.equal(voice.formatCallDuration(0), '00:00');
  assert.equal(voice.formatCallDuration(65), '01:05');
  assert.equal(voice.formatCallDuration(609), '10:09');

  const [appSrc, bookingsSrc, providerSrc, clientSrc, settingsSrc] = await Promise.all([
    readFile(new URL('../src/App.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/BookingsView.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/ArrivalProviderView.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/ArrivalClientView.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/SettingsView.tsx', import.meta.url), 'utf8'),
  ]);

  assert.match(appSrc, /employee/);
  assert.match(bookingsSrc, /isEmployee/);
  assert.match(providerSrc, /!isEmployee && <PwaControls/);

  assert.match(clientSrc, /data-testid="arrival-booking-service"/);
  assert.match(clientSrc, /data-testid="arrival-booking-datetime"/);
  assert.match(clientSrc, /data-testid="arrival-booking-price"/);
  assert.match(clientSrc, /data-testid="arrival-checkin-button"/);
  assert.match(clientSrc, /data-testid="arrival-confirm-modal"/);
  assert.match(clientSrc, /data-testid="arrival-confirm-submit"/);
  assert.doesNotMatch(clientSrc, /data-testid="arrival-checkin-locked"/);
  assert.match(clientSrc, /listArrivalRescheduleSlots/);
  assert.match(clientSrc, /rescheduleArrivalBooking/);
  assert.match(clientSrc, /cancelArrivalBooking/);
  assert.match(clientSrc, /<audio ref=\{voiceCall\.remoteAudioRef\} playsInline autoPlay/);
  assert.match(clientSrc, /document\.visibilityState === 'visible'/);

  assert.match(settingsSrc, /Outbound SMS Provider/);
  assert.match(settingsSrc, /Enable Android SMS Gateway Inbound/);
  assert.match(settingsSrc, /Enable MobileMessage Inbound/);
  assert.match(settingsSrc, /Employee App, Arrival Window &amp; Voice Calling/);
  assert.match(settingsSrc, /webrtcForceRelay/);
  assert.match(settingsSrc, /mask peer IP addresses/);
});
