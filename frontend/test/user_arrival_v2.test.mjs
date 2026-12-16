import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

async function loadApiModule(fetchImpl = async () => new Response('{}', { status: 200 })) {
  const raw = await readFile(new URL('../src/api.ts', import.meta.url), 'utf8');
  const patched = raw.replaceAll('import.meta.env', '({})');
  const transpiled = ts.transpileModule(patched, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  globalThis.fetch = fetchImpl;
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

test('user PII scrubbing redacts AU/E.164 phone numbers while preserving timestamps, UUIDs, prices, and short links', async () => {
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

  assert.match(appSrc, /isUser/);
  assert.match(bookingsSrc, /isUser/);
  assert.match(providerSrc, /!isUser && [\s\S]*?<PwaControls/);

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
  assert.match(settingsSrc, /User App, Arrival Window &amp; Voice Calling/);
  assert.match(settingsSrc, /webrtcForceRelay/);
  assert.match(settingsSrc, /mask peer IP addresses/);
  assert.match(settingsSrc, /data-testid="parking-image-upload-btn"/);
  assert.match(settingsSrc, /data-testid="parking-image-delete-btn"/);
});

test('parking image URL helpers, status normalization, and streamlined Stage 1 layout ordering', async () => {
  const api = await loadApiModule();

  assert.equal(api.getParkingImageUrl(''), '');
  assert.equal(api.getParkingImageUrl('   '), '');
  assert.equal(api.getParkingImageUrl(undefined), '');
  assert.equal(api.getParkingImageUrl('/api/public/parking-image?v=1'), `${api.API_BASE}/api/public/parking-image?v=1`);
  assert.equal(api.getParkingImageUrl('https://cdn.example.com/parking.webp'), 'https://cdn.example.com/parking.webp');

  const emptyStatus = api.normalizeArrivalStatusResponse({ active: true });
  assert.equal(emptyStatus.parkingImageUrl, '');

  const populatedStatus = api.normalizeArrivalStatusResponse({
    active: true,
    parkingImageUrl: '/api/public/parking-image?v=42',
  });
  assert.equal(populatedStatus.parkingImageUrl, '/api/public/parking-image?v=42');

  const clientSrc = await readFile(new URL('../src/ArrivalClientView.tsx', import.meta.url), 'utf8');
  assert.match(clientSrc, /data-testid="arrival-parking-image"/);
  assert.match(clientSrc, /from-amber-200 via-yellow-400 to-amber-500/);
  assert.match(clientSrc, /Tap here for Google Maps navigation/);
  assert.match(clientSrc, /object-contain/);
  assert.match(clientSrc, /whitespace-nowrap/);
  assert.doesNotMatch(clientSrc, /Tap once when you arrive outside or downstairs/);

  const stage1Start = clientSrc.indexOf('{showStage1PreArrival && (');
  assert.ok(stage1Start > 0, 'Expected showStage1PreArrival block');
  const stage1Slice = clientSrc.slice(stage1Start, clientSrc.indexOf('{showWindowClosedCard && ('));

  const addressIdx = stage1Slice.indexOf('data-testid="arrival-address-card"');
  const mapsIdx = stage1Slice.indexOf('data-testid="arrival-maps-button"');
  const checkinIdx = stage1Slice.indexOf('data-testid="arrival-checkin-button"');
  const rescheduleIdx = stage1Slice.indexOf('data-testid="arrival-reschedule-toggle"');
  const cancelIdx = stage1Slice.indexOf('data-testid="arrival-cancel-toggle"');
  const parkingTextIdx = stage1Slice.indexOf('data-testid="arrival-parking-card"');
  const parkingImgIdx = stage1Slice.indexOf('data-testid="arrival-parking-image"');

  assert.ok(
    addressIdx > 0
      && mapsIdx > addressIdx
      && checkinIdx > mapsIdx
      && rescheduleIdx > checkinIdx
      && cancelIdx > rescheduleIdx
      && parkingTextIdx > cancelIdx
      && parkingImgIdx > parkingTextIdx,
    'Expected Stage 1 order: Address -> Google Maps -> Arrival Button -> Reschedule & Cancel -> Parking Instructions -> Parking Image',
  );
  assert.match(clientSrc, /Are you actually parked and ready now\?/);
  assert.match(clientSrc, /Yes, I'm here and ready/);
});

test('arrival check-in window settings, too-early modal, and Reschedule/Cancel warning modals are wired', async () => {
  const [settingsSrc, clientSrc] = await Promise.all([
    readFile(new URL('../src/SettingsView.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/ArrivalClientView.tsx', import.meta.url), 'utf8'),
  ]);

  // SettingsView exposes both arrivalWindowBeforeMinutes and arrivalWindowAfterMinutes (0..240, default 30)
  assert.match(settingsSrc, /Check-In Opens Before Start \(mins\)/);
  assert.match(settingsSrc, /data-testid="arrival-window-before-input"/);
  assert.match(settingsSrc, /Stay Open After Start \(mins\)/);
  assert.match(settingsSrc, /data-testid="arrival-window-after-input"/);

  // ArrivalClientView blocks too_early check-ins with a dedicated modal (no bypass button)
  assert.match(clientSrc, /data-testid="arrival-too-early-modal"/);
  assert.match(clientSrc, /Check-In Not Open Yet/);
  assert.match(clientSrc, /earliest check-in time is/);

  // Reschedule & Cancel buttons right under check-in with confirmation warning modals
  assert.match(clientSrc, /<span>Reschedule<\/span>/);
  assert.match(clientSrc, /<span>Cancel<\/span>/);
  assert.match(clientSrc, /data-testid="arrival-reschedule-warning-modal"/);
  assert.match(clientSrc, /Are you sure you want to reschedule your booking\?/);
  assert.match(clientSrc, /data-testid="arrival-reschedule-warning-confirm"/);
  assert.match(clientSrc, /data-testid="arrival-cancel-warning-modal"/);
  assert.match(clientSrc, /Are you sure you want to cancel your booking\?/);
  assert.match(clientSrc, /data-testid="arrival-cancel-confirm"/);
});

test('arrival quick-reply image upload helpers, asset URL resolution, and chat image rendering', async () => {
  const calls = [];
  const api = await loadApiModule(async (url, init = {}) => {
    calls.push({ url: String(url), method: init.method || 'GET', body: init.body });
    return new Response(JSON.stringify({ slot: 2, imageUrl: '/api/public/arrival-quick-replies/2/image?v=1' }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  });

  assert.equal(api.getArrivalAssetUrl(''), '');
  assert.equal(api.getArrivalAssetUrl('   '), '');
  assert.equal(api.getArrivalAssetUrl(undefined), '');
  assert.equal(api.getArrivalAssetUrl('/api/public/arrival-quick-replies/0/image?v=1'), `${api.API_BASE}/api/public/arrival-quick-replies/0/image?v=1`);
  assert.equal(api.getArrivalAssetUrl('https://cdn.example.com/door.webp'), 'https://cdn.example.com/door.webp');

  await api.sendAdminArrivalMessage('sess-1', 'Hello');
  await api.sendAdminArrivalMessage('sess-1', 'Wait 5 mins', { quickReplySlot: 2 });
  assert.deepEqual(JSON.parse(calls[0].body), { text: 'Hello' });
  assert.deepEqual(JSON.parse(calls[1].body), { text: 'Wait 5 mins', quickReplySlot: 2 });

  const file = new File(['abc'], 'door.png', { type: 'image/png' });
  const uploaded = await api.uploadArrivalQuickReplyImage(2, file);
  assert.equal(calls[2].method, 'POST');
  assert.ok(calls[2].url.endsWith('/api/arrival/admin/quick-replies/2/image'));
  assert.ok(calls[2].body instanceof FormData);
  assert.equal(uploaded.imageUrl, '/api/public/arrival-quick-replies/2/image?v=1');

  await api.deleteArrivalQuickReplyImage(2);
  assert.equal(calls[3].method, 'DELETE');
  assert.ok(calls[3].url.endsWith('/api/arrival/admin/quick-replies/2/image'));

  const [providerSrc, clientSrc] = await Promise.all([
    readFile(new URL('../src/ArrivalProviderView.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/ArrivalClientView.tsx', import.meta.url), 'utf8'),
  ]);

  assert.match(providerSrc, /data-testid="quick-reply-image-upload-btn"/);
  assert.match(providerSrc, /data-testid="quick-reply-image-delete-btn"/);
  assert.match(providerSrc, /quickReplySlot:\s*preset\.slot/);
  assert.match(providerSrc, /getArrivalAssetUrl\(message\.imageUrl\)/);
  assert.match(providerSrc, /const canSendQuickReply = Boolean\(selected && canMessageSelected && selected\.status === 'active'\);/);
  assert.match(providerSrc, /data-testid="arrival-quick-replies-edit-hint"/);
  assert.match(providerSrc, /if \(canSendQuickReply\) \{\s*void sendQuickReply\(preset\);\s*\} else \{\s*openQuickReplyEditor\(preset\.slot\);\s*\}/);
  assert.match(providerSrc, /userClearedSelectionRef/);
  assert.doesNotMatch(providerSrc, /next\[0\]\?\.id/);
  assert.match(clientSrc, /getArrivalAssetUrl\(message\.imageUrl\)/);
});

test('uploadArrivalQuickReplyImage formats FastAPI 422 array detail and sends a non-empty fallback filename', async () => {
  const calls = [];
  const api = await loadApiModule(async (url, init = {}) => {
    calls.push({ url: String(url), method: init.method || 'GET', body: init.body });
    return new Response(
      JSON.stringify({
        detail: [
          {
            type: 'value_error',
            loc: ['body', 'file'],
            msg: 'Expected UploadFile, received: <class \'str\'>',
          },
        ],
      }),
      {
        status: 422,
        headers: { 'Content-Type': 'application/json' },
      },
    );
  });

  const namelessFile = new File(['abc'], '', { type: 'image/jpeg' });
  await assert.rejects(
    () => api.uploadArrivalQuickReplyImage(3, namelessFile),
    (err) => {
      assert.ok(err instanceof Error);
      assert.ok(!err.message.includes('[object Object]'));
      assert.equal(err.message, "Expected UploadFile, received: <class 'str'>");
      return true;
    },
  );

  assert.equal(calls.length, 1);
  assert.ok(calls[0].body instanceof FormData);
  const appendedFile = calls[0].body.get('file');
  assert.ok(appendedFile instanceof File);
  assert.equal(appendedFile.name, 'upload.jpg');
});

test('formatArrivalExpiryLabel formats 1h/15m countdowns and roomDetailsSentAt state for active sessions only', async () => {
  const api = await loadApiModule();
  const baseMs = Date.parse('2026-12-08T00:00:00.000Z');

  assert.equal(
    api.formatArrivalExpiryLabel(
      {
        status: 'active',
        expiresAt: new Date(baseMs + 60 * 60_000).toISOString(),
        roomDetailsSentAt: null,
      },
      baseMs,
    ),
    'Auto-closes in 60m',
  );

  assert.equal(
    api.formatArrivalExpiryLabel(
      {
        status: 'active',
        expiresAt: new Date(baseMs + 15 * 60_000).toISOString(),
        roomDetailsSentAt: new Date(baseMs).toISOString(),
      },
      baseMs,
    ),
    'Room details sent · closes in 15m',
  );

  assert.equal(
    api.formatArrivalExpiryLabel(
      {
        status: 'active',
        expiresAt: new Date(baseMs + 45_000).toISOString(),
        roomDetailsSentAt: new Date(baseMs - 14 * 60_000).toISOString(),
      },
      baseMs,
    ),
    'Room details sent · closes in <1m',
  );

  assert.equal(
    api.formatArrivalExpiryLabel(
      {
        status: 'expired',
        expiresAt: new Date(baseMs + 10 * 60_000).toISOString(),
        roomDetailsSentAt: null,
      },
      baseMs,
    ),
    null,
  );
});

test('arrival siren is permanently on, triggers without threadId, and loops continuously for followupAlertActive', async () => {
  const rawAlarm = await readFile(new URL('../src/incomingMessageAlarm.ts', import.meta.url), 'utf8');
  const transpiledAlarm = ts.transpileModule(rawAlarm, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const alarmUrl = `data:text/javascript;base64,${Buffer.from(transpiledAlarm).toString('base64')}`;

  globalThis.localStorage = new OrderedSessionStorage();
  globalThis.localStorage.setItem('assistant-ui-incoming-alarm-enabled', 'false');
  const alarm = await import(`${alarmUrl}#${Math.random()}`);

  assert.equal(alarm.getArrivalSoundEnabled(), true);
  alarm.setArrivalSoundEnabled(false);
  assert.equal(alarm.getArrivalSoundEnabled(), true);

  const userSession = {
    id: 'user-sess-no-thread',
    bookingId: 'bk-1',
    threadId: null,
    arrivalEventId: null,
    status: 'active',
    activatedAt: '2026-12-08T01:00:00Z',
    acknowledgedAt: null,
    lastAlertAt: '2026-12-08T01:00:00Z',
    nextAlertAt: null,
    alertCount: 1,
    closedAt: null,
    lastActivityAt: '2026-12-08T01:00:00Z',
    booking: { summary: 'Relaxation 60m', customerPhone: '' },
  };
  const due = alarm.processArrivalSessionSnapshot([userSession]);
  assert.equal(due.length, 1);
  assert.equal(due[0].id, 'user-sess-no-thread');
  assert.equal(due[0].followupAlertActive, false);
  assert.equal(due[0].followupReason, null);

  const followupSession = {
    ...userSession,
    acknowledgedAt: '2026-12-08T01:00:20Z',
    followupAlertActive: true,
    followupReason: 'You have not messaged the client yet.',
    followupAlertAt: '2026-12-08T01:02:00Z',
  };
  const followupDue = alarm.processArrivalSessionSnapshot([followupSession]);
  assert.equal(followupDue.length, 1);
  assert.equal(followupDue[0].followupAlertActive, true);
  assert.equal(followupDue[0].followupReason, 'You have not messaged the client yet.');

  const [appSrc, providerSrc, clientSrc] = await Promise.all([
    readFile(new URL('../src/App.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/ArrivalProviderView.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/ArrivalClientView.tsx', import.meta.url), 'utf8'),
  ]);

  assert.match(appSrc, /startContinuousArrivalSiren\(\)/);
  assert.match(appSrc, /stopIncomingAlarm\(\)/);
  assert.match(appSrc, /if \(!arrival \|\| arrival\.followupAlertActive \|\| acknowledgingArrivalAlert\) return;/);
  assert.match(appSrc, /You must message the client/);
  assert.equal(alarm.getArrivalSoundEnabled(), true);
  assert.doesNotMatch(providerSrc, /Siren always on/);
  assert.doesNotMatch(providerSrc, /arrival-siren-always-on/);
  assert.match(providerSrc, /data-testid="arrival-refresh-button"/);
  assert.match(providerSrc, /<RefreshCw\b/);
  assert.match(providerSrc, /rounded-full/);
  assert.match(providerSrc, /selected\.booking\.amount/);
  assert.match(providerSrc, /durationMinutes/);
  assert.match(providerSrc, /message\.sender === 'system'/);
  assert.match(providerSrc, /Customer arrived/);
  assert.match(clientSrc, /msg\.sender !== 'system'/);
});

test('acknowledgeBookingEndWarning posts to ack-end-warning and surfaces API errors', async () => {
  const calls = [];
  const api = await loadApiModule(async (url, init) => {
    calls.push({ url, init });
    return new Response(JSON.stringify({
      id: 'sess-1',
      bookingId: 'bk-1',
      status: 'invited',
      bookingEndAlarmActive: false,
      bookingEndAlarmAckedAt: '2026-12-08T03:30:00Z',
    }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  });

  const updated = await api.acknowledgeBookingEndWarning('sess/1');
  assert.equal(calls.length, 1);
  assert.match(calls[0].url, /\/api\/arrival\/admin\/sessions\/sess%2F1\/ack-end-warning$/);
  assert.equal(calls[0].init.method, 'POST');
  assert.equal(updated.bookingEndAlarmActive, false);

  const failingApi = await loadApiModule(async () => new Response(
    JSON.stringify({ detail: 'Session not found' }),
    { status: 404, headers: { 'Content-Type': 'application/json' } },
  ));
  await assert.rejects(
    () => failingApi.acknowledgeBookingEndWarning('missing'),
    (err) => err instanceof Error && err.message === 'Session not found',
  );
});

test('startBookingEndRingtone auto-stops after durationMs, replaces prior ringtone, and does not collide with stopIncomingAlarm', async () => {
  const rawAlarm = await readFile(new URL('../src/incomingMessageAlarm.ts', import.meta.url), 'utf8');
  const transpiledAlarm = ts.transpileModule(rawAlarm, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const alarmUrl = `data:text/javascript;base64,${Buffer.from(transpiledAlarm).toString('base64')}`;

  const timers = new Map();
  const intervals = new Map();
  const clearedTimers = [];
  const clearedIntervals = [];
  let nextTimerId = 1;
  let nextIntervalId = 1;

  const prevWindow = globalThis.window;
  globalThis.window = {
    setTimeout: (fn, delay) => {
      const id = nextTimerId++;
      timers.set(id, { fn, delay });
      return id;
    },
    clearTimeout: (id) => {
      clearedTimers.push(id);
      timers.delete(id);
    },
    setInterval: (fn, delay) => {
      const id = nextIntervalId++;
      intervals.set(id, { fn, delay });
      return id;
    },
    clearInterval: (id) => {
      clearedIntervals.push(id);
      intervals.delete(id);
    },
  };

  try {
    const alarm = await import(`${alarmUrl}#${Math.random()}`);

    const stopFirst = alarm.startBookingEndRingtone();
    assert.equal(timers.size, 1);
    assert.equal(intervals.size, 1);
    const firstTimerEntry = Array.from(timers.entries())[0];
    assert.equal(firstTimerEntry[1].delay, 30_000);

    // stopIncomingAlarm() must not stop the booking-end ringtone.
    alarm.stopIncomingAlarm();
    assert.equal(timers.size, 1);
    assert.equal(intervals.size, 1);

    // Calling startBookingEndRingtone() again stops the prior ringtone first.
    alarm.startBookingEndRingtone(12_000);
    assert.ok(clearedTimers.includes(firstTimerEntry[0]));
    assert.equal(timers.size, 1);
    assert.equal(intervals.size, 1);
    const secondTimerEntry = Array.from(timers.entries())[0];
    assert.equal(secondTimerEntry[1].delay, 12_000);

    // Firing the timeout auto-stops the ringtone.
    secondTimerEntry[1].fn();
    assert.equal(timers.size, 0);
    assert.equal(intervals.size, 0);

    // Manual stopBookingEndRingtone() clears active ringtone immediately.
    alarm.startBookingEndRingtone(30_000);
    assert.equal(timers.size, 1);
    assert.equal(intervals.size, 1);
    alarm.stopBookingEndRingtone();
    assert.equal(timers.size, 0);
    assert.equal(intervals.size, 0);

    // Calling stopFirst after replacement is a safe no-op.
    stopFirst();
  } finally {
    globalThis.window = prevWindow;
  }
});

test('App.tsx and ArrivalProviderView.tsx wire booking-end 5m warning modal, cycle dedupe, and OK button', async () => {
  const [appSrc, providerSrc] = await Promise.all([
    readFile(new URL('../src/App.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/ArrivalProviderView.tsx', import.meta.url), 'utf8'),
  ]);

  assert.match(appSrc, /Boolean\(s\.bookingEndAlarmActive\) && !s\.bookingEndAlarmAckedAt/);
  assert.match(appSrc, /useRef<Set<string>>/);
  assert.match(appSrc, /\$\{session\.id\}:\$\{session\.bookingEndAlarmCount \?\? 0\}/);
  assert.match(appSrc, /startBookingEndRingtone\(30_000\)/);
  assert.match(appSrc, /stopBookingEndRingtone\(\)/);
  assert.match(appSrc, /Booking Ending Soon \(5m\)/);
  assert.match(appSrc, /acknowledgeBookingEndWarning\(warning\.id\)/);

  assert.match(providerSrc, /selected\.bookingEndAlarmActive/);
  assert.match(providerSrc, /data-testid="arrival-ack-end-warning-button"/);
  assert.match(providerSrc, /acknowledgeBookingEndWarning\(selected\.id\)/);
  assert.match(providerSrc, /stopBookingEndRingtone\(\)/);
});

test('getVoiceTriggerSettings and saveVoiceTriggerSettings call /api/user/voice-trigger-settings with defaults and error handling', async () => {
  const calls = [];
  const api = await loadApiModule(async (url, init) => {
    calls.push({ url, init });
    if (init?.method === 'PUT') {
      const body = JSON.parse(init.body);
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    return new Response(JSON.stringify({
      voiceTriggerEnabled: true,
    }), { status: 200, headers: { 'Content-Type': 'application/json' } });
  });

  const loaded = await api.getVoiceTriggerSettings();
  assert.equal(calls.length, 1);
  assert.match(calls[0].url, /\/api\/user\/voice-trigger-settings$/);
  assert.equal(loaded.voiceTriggerEnabled, true);
  assert.equal(loaded.voiceTriggerPhrase, 'emergency');
  assert.equal(loaded.voiceTriggerMessage1, 'Tori, your current location and request for assistance has been sent to Police.');
  assert.equal(loaded.voiceTriggerMessage2, 'Monitoring continues. Help is on the way Tori.');

  const saved = await api.saveVoiceTriggerSettings({
    voiceTriggerEnabled: false,
    voiceTriggerPhrase: 'code red',
    voiceTriggerMessage1: 'Alert 1',
    voiceTriggerMessage2: 'Alert 2',
  });
  assert.equal(calls.length, 2);
  assert.match(calls[1].url, /\/api\/user\/voice-trigger-settings$/);
  assert.equal(calls[1].init.method, 'PUT');
  assert.equal(saved.voiceTriggerEnabled, false);
  assert.equal(saved.voiceTriggerPhrase, 'code red');
  assert.equal(saved.voiceTriggerMessage1, 'Alert 1');
  assert.equal(saved.voiceTriggerMessage2, 'Alert 2');

  const failingApi = await loadApiModule(async () => new Response(
    JSON.stringify({ detail: 'Forbidden' }),
    { status: 403, headers: { 'Content-Type': 'application/json' } },
  ));
  await assert.rejects(
    () => failingApi.getVoiceTriggerSettings(),
    (err) => err instanceof Error && err.message === 'Forbidden',
  );
  await assert.rejects(
    () => failingApi.saveVoiceTriggerSettings(saved),
    (err) => err instanceof Error && err.message === 'Forbidden',
  );
});

test('SettingsView.tsx and App.tsx wire Voice-Activated Offline Deterrence Alert controls and user modal', async () => {
  const [settingsSrc, appSrc] = await Promise.all([
    readFile(new URL('../src/SettingsView.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/App.tsx', import.meta.url), 'utf8'),
  ]);

  assert.match(settingsSrc, /Voice-Activated Offline Deterrence Alert/);
  assert.match(settingsSrc, /data-testid="settings-voice-trigger-enabled"/);
  assert.match(settingsSrc, /data-testid="settings-voice-trigger-phrase"/);
  assert.match(settingsSrc, /data-testid="settings-voice-trigger-message-1"/);
  assert.match(settingsSrc, /data-testid="settings-voice-trigger-message-2"/);
  assert.match(settingsSrc, /voiceTriggerEnabled/);
  assert.match(settingsSrc, /voiceTriggerPhrase/);
  assert.match(settingsSrc, /voiceTriggerMessage1/);
  assert.match(settingsSrc, /voiceTriggerMessage2/);

  assert.match(appSrc, /if \(path !== '\/bookings' && path !== '\/availability' && path !== '\/arrivals' && path !== '\/assistant'\)/);
  assert.match(appSrc, /data-testid="user-voice-alert-button"/);
  assert.match(appSrc, /data-testid="user-voice-alert-modal"/);
  assert.match(appSrc, /Voice-Activated Alert Settings/);
  assert.match(appSrc, /getVoiceTriggerSettings\(\)/);
  assert.match(appSrc, /saveVoiceTriggerSettings\(/);
});

test('updateAiPhoto sends PATCH with credentials include, JSON body, and propagates errors', async () => {
  const calls = [];
  const updatedPhoto = {
    id: 'photo/1',
    label: 'Lounge & entrance',
    mediaType: 'image/jpeg',
    sizeBytes: 20480,
    createdAt: '2026-12-08T00:00:00Z',
    url: '/api/settings/ai-photos/photo%2F1',
    okToShare: false,
  };
  const api = await loadApiModule(async (url, init = {}) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify({ photo: updatedPhoto }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  });

  const result = await api.updateAiPhoto('photo/1', { label: 'Lounge & entrance', okToShare: false });
  assert.deepEqual(result, updatedPhoto);
  assert.equal(calls.length, 1);
  assert.match(calls[0].url, /\/api\/settings\/ai-photos\/photo%2F1$/);
  assert.equal(calls[0].init.method, 'PATCH');
  assert.equal(calls[0].init.credentials, 'include');
  assert.equal(calls[0].init.headers['Content-Type'], 'application/json');
  assert.deepEqual(JSON.parse(calls[0].init.body), { label: 'Lounge & entrance', okToShare: false });

  const directPhoto = { ...updatedPhoto, id: 'photo-2', okToShare: true };
  const directApi = await loadApiModule(async () => new Response(JSON.stringify(directPhoto), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  }));
  const directResult = await directApi.updateAiPhoto('photo-2', { okToShare: true });
  assert.deepEqual(directResult, directPhoto);

  const failingApi = await loadApiModule(async () => new Response(JSON.stringify({ detail: 'Photo not found' }), {
    status: 404,
    headers: { 'Content-Type': 'application/json' },
  }));
  await assert.rejects(
    () => failingApi.updateAiPhoto('missing', { label: 'New' }),
    (err) => err instanceof Error && err.message === 'Photo not found',
  );
});

test('SettingsView.tsx wires AI Photo Library inline description editing and OK to share controls', async () => {
  const settingsSrc = await readFile(new URL('../src/SettingsView.tsx', import.meta.url), 'utf8');

  assert.match(settingsSrc, /updateAiPhoto/);
  assert.match(settingsSrc, /aiPhotoDraftLabels/);
  assert.match(settingsSrc, /updatingAiPhotoId/);
  assert.match(settingsSrc, /maxLength=\{120\}/);
  assert.match(settingsSrc, /data-testid=\{`edit-ai-photo-label-\$\{photo\.id\}`\}/);
  assert.match(settingsSrc, /data-testid=\{`save-ai-photo-label-\$\{photo\.id\}`\}/);
  assert.match(settingsSrc, /data-testid=\{`ok-to-share-ai-photo-\$\{photo\.id\}`\}/);
  assert.match(settingsSrc, /OK to share/);
  assert.match(settingsSrc, /Library only/);
});

test('sendAdminArrivalMessage returns voiceGuardUntil and slot 3 quick reply triggers refreshVoiceTrigger', async () => {
  const expectedResponse = {
    message: {
      id: 'msg-ready-1',
      sender: 'admin',
      text: "I'm ready for you now! Please come in.",
      createdAt: '2026-12-08T08:00:00.000Z',
    },
    voiceGuardUntil: '2026-12-08T08:30:00.000Z',
  };
  const api = await loadApiModule(async () => new Response(JSON.stringify(expectedResponse), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  }));

  const result = await api.sendAdminArrivalMessage('sess-1', "I'm ready for you now! Please come in.", { quickReplySlot: 3 });
  assert.deepEqual(result, expectedResponse);
  assert.equal(result.voiceGuardUntil, '2026-12-08T08:30:00.000Z');

  const [providerSrc, voiceCallSrc] = await Promise.all([
    readFile(new URL('../src/ArrivalProviderView.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/useArrivalVoiceCall.ts', import.meta.url), 'utf8'),
  ]);

  assert.match(voiceCallSrc, /refreshVoiceTrigger\?:\s*\(voiceGuardUntilIso\?:\s*string\s*\|\s*null\)\s*=>\s*void;/);
  assert.match(providerSrc, /const result = await sendAdminArrivalMessage\(selected\.id,\s*preset\.message,\s*\{\s*quickReplySlot:\s*preset\.slot\s*\}\);/);
  assert.match(providerSrc, /if \(preset\.slot === 3\) \{\s*getUserNativeBridge\(\)\?\.refreshVoiceTrigger\?\.\(result\?\.voiceGuardUntil \?\? null\);\s*\}/);
});

test('BookingsView renders clamped post-booking buffer blackout blocks and bufferMinutes contract', async () => {
  const [apiSrc, bookingsSrc] = await Promise.all([
    readFile(new URL('../src/api.ts', import.meta.url), 'utf8'),
    readFile(new URL('../src/BookingsView.tsx', import.meta.url), 'utf8'),
  ]);

  assert.match(apiSrc, /export interface CalendarBooking[\s\S]*?bufferMinutes\?:\s*number\s*(?:\|\s*null)?;/);
  assert.match(bookingsSrc, /const bufferMins = booking\.bufferMinutes \?\? 0;/);
  assert.match(bookingsSrc, /const bufferStartPx = Math\.max\(0,\s*minutesToPx\(endMins\)\);/);
  assert.match(bookingsSrc, /const bufferEndPx = Math\.min\(totalGridHeight,\s*minutesToPx\(endMins \+ bufferMins\)\);/);
  assert.match(bookingsSrc, /const bufferHeightPx = bufferEndPx - bufferStartPx;/);
  assert.match(bookingsSrc, /data-testid=\{`booking-buffer-block-\$\{booking\.id\}`\}/);
  assert.match(bookingsSrc, /booking\.status !== 'cancelled' && bufferMins > 0 && bufferHeightPx > 0/);
  assert.match(bookingsSrc, /\+\{booking\.bufferMinutes\}m buffer/);
});

test('Booking Ending Soon (5m) modal surfaces acknowledgment errors and acknowledges on Open thread', async () => {
  const appSrc = await readFile(new URL('../src/App.tsx', import.meta.url), 'utf8');

  assert.match(appSrc, /const \[bookingEndWarningError, setBookingEndWarningError\] = useState<string \| null>\(null\);/);
  assert.match(appSrc, /useEffect\(\(\) => \{\s*setBookingEndWarningError\(null\);\s*\}, \[bookingEndWarning\?\.id\]\);/);

  const ackModalBlock = appSrc.match(/const acknowledgeBookingEndWarningModal = async \(\) => \{[\s\S]*?\n  \};/);
  assert.ok(ackModalBlock, 'Expected acknowledgeBookingEndWarningModal in App.tsx');
  assert.match(ackModalBlock[0], /setBookingEndWarningError\(null\);/);
  assert.match(ackModalBlock[0], /setBookingEndWarningError\(err instanceof Error \? err\.message : 'Failed to acknowledge warning\.'\);/);
  assert.doesNotMatch(ackModalBlock[0], /console\.warn/);

  const openThreadBlock = appSrc.match(/const openBookingEndWarningThread = async \(\) => \{[\s\S]*?\n  \};/);
  assert.ok(openThreadBlock, 'Expected async openBookingEndWarningThread in App.tsx');
  assert.match(openThreadBlock[0], /window\.history\.pushState/);
  assert.match(openThreadBlock[0], /await acknowledgeBookingEndWarning\(warning\.id\);/);
  assert.match(openThreadBlock[0], /setBookingEndWarningError\(null\);/);
  assert.match(openThreadBlock[0], /setBookingEndWarnings\(current => current\.filter\(item => item\.id !== warning\.id\)\);/);
  assert.match(openThreadBlock[0], /setBookingEndWarningError\(err instanceof Error \? err\.message : 'Failed to acknowledge warning\.'\);/);

  assert.match(appSrc, /data-testid="booking-end-warning-error"/);
  assert.match(appSrc, /\{bookingEndWarningError && \(/);
  assert.match(appSrc, /onClick=\{\(\) => void openBookingEndWarningThread\(\)\}/);
});

test('Appointment Assistant API client and UserAppSettings normalization defaults', async () => {
  const calls = [];
  const api = await loadApiModule(async (url, init = {}) => {
    calls.push({ url: String(url), method: init.method || 'GET', body: init.body ? JSON.parse(String(init.body)) : null });
    if (String(url).includes('/api/settings/user-app')) {
      return new Response(JSON.stringify({ userEnabled: true, userUsername: 'user' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    if (String(url).includes('/api/appointment-assistant/messages') && (init.method || 'GET') === 'GET') {
      return new Response(JSON.stringify({ messages: [], cases: [], activeAlerts: [], settings: {} }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    if (String(url).includes('/api/appointment-assistant/messages') && init.method === 'POST') {
      return new Response(JSON.stringify({
        userMessage: { id: 'u1', role: 'user', text: 'Have you heard from 11am?', createdAt: '2026-12-09T00:00:00Z' },
        assistantMessage: { id: 'a1', role: 'assistant', text: 'No reply yet.', createdAt: '2026-12-09T00:00:01Z' },
        cases: [],
        activeAlerts: [],
      }), { status: 200, headers: { 'Content-Type': 'application/json' } });
    }
    if (String(url).includes('/api/appointment-assistant/cases/')) {
      return new Response(JSON.stringify({
        ok: true,
        case: { id: 'case-1', bookingId: 'bk-1', state: 'resolved', followupCount: 1, updatedAt: '2026-12-09T00:00:02Z' },
        assistantMessage: { id: 'a2', role: 'assistant', text: 'Approved.', createdAt: '2026-12-09T00:00:02Z' },
      }), { status: 200, headers: { 'Content-Type': 'application/json' } });
    }
    if (String(url).includes('/api/appointment-assistant/alerts/ack')) {
      return new Response(JSON.stringify({ ok: true, ackedCount: 1 }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    if (String(url).includes('/audit')) {
      return new Response(JSON.stringify({ bookingId: 'bk/1', logs: [] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    return new Response('{}', { status: 200 });
  });

  const userSettings = await api.getUserAppSettings();
  assert.equal(userSettings.appointmentWorkflowEnabled, false);
  assert.equal(userSettings.appointmentGraceMinutes, 5);
  assert.equal(userSettings.appointmentFollowupIntervalMinutes, 10);
  assert.equal(userSettings.appointmentMaxFollowups, 2);
  assert.equal(userSettings.appointmentNoShowThresholdMinutes, 25);
  assert.equal(userSettings.appointmentIgnoreBufferOnLateReschedule, true);
  assert.equal(userSettings.appointmentAutoRescheduleEnabled, true);
  assert.equal(userSettings.appointmentEscalateOnConflict, true);

  await api.getAppointmentAssistantThread(20);
  await api.sendAppointmentAssistantMessage('Have you heard from 11am?', 'bk-1');
  await api.runAppointmentCaseAction('case/1', { action: 'approve_reschedule', proposedStartTime: '2026-12-09T11:30:00+11:00' });
  await api.acknowledgeAppointmentAssistantAlerts({ alertId: 'alert-1' });
  await api.getAppointmentAuditTrail('bk/1');

  assert.match(calls[1].url, /\/api\/appointment-assistant\/messages\?limit=20$/);
  assert.deepEqual(calls[2].body, { message: 'Have you heard from 11am?', bookingId: 'bk-1' });
  assert.match(calls[3].url, /\/api\/appointment-assistant\/cases\/case%2F1\/action$/);
  assert.deepEqual(calls[3].body, {
    action: 'approve_reschedule',
    proposedStartTime: '2026-12-09T11:30:00+11:00',
    note: null,
  });
  assert.match(calls[4].url, /\/api\/appointment-assistant\/alerts\/ack$/);
  assert.deepEqual(calls[4].body, { alertId: 'alert-1', caseId: null, ackAll: false });
  assert.match(calls[5].url, /\/api\/appointment-assistant\/bookings\/bk%2F1\/audit$/);
});

test('App.tsx wires /assistant user route guards, nav badge, popup modal, and playBookingAlarm alert', async () => {
  const [appSrc, assistantSrc] = await Promise.all([
    readFile(new URL('../src/App.tsx', import.meta.url), 'utf8'),
    readFile(new URL('../src/AppointmentAssistantView.tsx', import.meta.url), 'utf8'),
  ]);

  // Route union & resolveViewFromLocation for both user and admin
  assert.match(appSrc, /\|\s*'assistant'/);
  assert.match(appSrc, /if \(isUser\) \{[\s\S]*?if \(path === '\/assistant'\) return 'assistant';/);

  // Both user-role route guards include '/assistant'
  assert.match(appSrc, /if \(path !== '\/bookings' && path !== '\/availability' && path !== '\/arrivals' && path !== '\/assistant'\)/);
  assert.match(appSrc, /if \(isUser && path !== '\/arrival' && path !== '\/bookings' && path !== '\/availability' && path !== '\/arrivals' && path !== '\/assistant'\)/);

  // Assistant polling, SSE appointment_assistant_alert refresh, and playBookingAlarm()
  assert.match(appSrc, /getAppointmentAssistantThread\(20\)/);
  assert.match(appSrc, /detail\?\.type === 'appointment_assistant_alert'/);
  assert.match(appSrc, /seenAssistantAlertIdsRef[\s\S]*?playBookingAlarm\(\)/);

  // Popup modal + Open Assistant / Dismiss + acknowledgeAppointmentAssistantAlerts
  assert.match(appSrc, /data-testid="appointment-assistant-alert-modal"/);
  assert.match(appSrc, /data-testid="appointment-assistant-alert-open"/);
  assert.match(appSrc, /data-testid="appointment-assistant-alert-dismiss"/);
  assert.match(appSrc, /acknowledgeAppointmentAssistantAlerts\(\{ alertId: alert\.id \}\)/);
  assert.match(appSrc, /data-testid="nav-assistant-badge"/);

  // AppointmentAssistantView core capabilities & backend workflow states
  assert.match(assistantSrc, /data-testid="appointment-assistant-cases-strip"/);
  assert.match(assistantSrc, /data-testid="appointment-assistant-thread"/);
  assert.match(assistantSrc, /data-testid="appointment-audit-drawer"/);
  assert.match(assistantSrc, /resolved_arrived/);
  assert.match(assistantSrc, /resolved_no_show/);
  assert.match(assistantSrc, /resolved_cancelled/);
  assert.match(assistantSrc, /resolved_dismissed/);
  assert.match(assistantSrc, /negotiating_reschedule/);
  assert.match(assistantSrc, /eta_received/);
  assert.match(assistantSrc, /Approve Reschedule/);
  assert.match(assistantSrc, /Keep Slot/);
  assert.match(assistantSrc, /Send Follow-up/);
  assert.match(assistantSrc, /Audit Trail/);
  assert.match(assistantSrc, /user-native-sse/);
});

test('SettingsView.tsx exposes all 8 Autonomous Appointment Management business rules wired to saveUserAppSettings', async () => {
  const settingsSrc = await readFile(new URL('../src/SettingsView.tsx', import.meta.url), 'utf8');

  assert.match(settingsSrc, /Autonomous Appointment Management/);
  assert.match(settingsSrc, /data-testid="settings-appointment-workflow-enabled"/);
  assert.match(settingsSrc, /data-testid="settings-appointment-grace-minutes"/);
  assert.match(settingsSrc, /data-testid="settings-appointment-followup-interval"/);
  assert.match(settingsSrc, /data-testid="settings-appointment-max-followups"/);
  assert.match(settingsSrc, /data-testid="settings-appointment-noshow-threshold"/);
  assert.match(settingsSrc, /data-testid="settings-appointment-ignore-buffer"/);
  assert.match(settingsSrc, /data-testid="settings-appointment-auto-reschedule"/);
  assert.match(settingsSrc, /data-testid="settings-appointment-escalate-conflict"/);

  const saveBlock = settingsSrc.match(/const saved = await saveUserAppSettings\(\{[\s\S]*?\}\);/);
  assert.ok(saveBlock, 'Expected saveUserAppSettings call in SettingsView.tsx');
  assert.match(saveBlock[0], /appointmentWorkflowEnabled/);
  assert.match(saveBlock[0], /appointmentGraceMinutes:\s*Math\.max\(1,\s*Math\.min\(60,/);
  assert.match(saveBlock[0], /appointmentFollowupIntervalMinutes:\s*Math\.max\(2,\s*Math\.min\(60,/);
  assert.match(saveBlock[0], /appointmentMaxFollowups:\s*Math\.max\(1,\s*Math\.min\(5,/);
  assert.match(saveBlock[0], /appointmentNoShowThresholdMinutes:\s*Math\.max\(5,\s*Math\.min\(120,/);
  assert.match(saveBlock[0], /appointmentIgnoreBufferOnLateReschedule/);
  assert.match(saveBlock[0], /appointmentAutoRescheduleEnabled/);
  assert.match(saveBlock[0], /appointmentEscalateOnConflict/);
});

test('App.tsx suppresses duplicate newBookingAlert and rescheduledBookingAlert modals/sounds inside Android WebView', async () => {
  const appSrc = await readFile(new URL('../src/App.tsx', import.meta.url), 'utf8');

  const pollOnceMatch = appSrc.match(/const pollOnce = async \(\) => \{[\s\S]*?\n    \};/);
  assert.ok(pollOnceMatch, 'Expected pollOnce in App.tsx');
  const pollOnceSrc = pollOnceMatch[0];

  // Both isUser and non-user branches must check getUserNativeBridge(), keep snapshot sync,
  // and suppress setNewBookingAlert / setRescheduledBookingAlert + playBookingAlarm when bridged.
  const bridgeChecks = pollOnceSrc.match(/const hasNativeBridge = Boolean\(getUserNativeBridge\(\)\);/g) || [];
  assert.equal(bridgeChecks.length, 2, 'Expected hasNativeBridge check in both user and admin pollOnce branches');

  const newBookingGuards = pollOnceSrc.match(
    /const newBookings = processBookingSnapshot\(bookings\);\s*if \(!hasNativeBridge && newBookings\.length > 0\) \{[\s\S]*?setNewBookingAlert\(newestBooking\);[\s\S]*?playBookingAlarm\(\)/g,
  ) || [];
  assert.equal(newBookingGuards.length, 2, 'Expected !hasNativeBridge guard on newBookingAlert and playBookingAlarm in both branches');

  const rescheduledGuards = pollOnceSrc.match(
    /const rescheduledBookings = processBookingRescheduleSnapshot\(bookings\);\s*if \(!hasNativeBridge && rescheduledBookings\.length > 0\) \{[\s\S]*?setRescheduledBookingAlert\(rescheduledBookings\[0\]\);[\s\S]*?playBookingAlarm\(\)/g,
  ) || [];
  assert.equal(rescheduledGuards.length, 2, 'Expected !hasNativeBridge guard on rescheduledBookingAlert and playBookingAlarm in both branches');

  // Both modal render guards must include !nativeBridge while leaving desktop behavior intact.
  assert.match(appSrc, /\{newBookingAlert && !isStandalone && !nativeBridge && \(/);
  assert.match(appSrc, /\{rescheduledBookingAlert && !isStandalone && !nativeBridge && \(/);
});
