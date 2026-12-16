import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

test('SettingsView exposes Check-In Opens Before Start and Stay Open After Start inputs (0..240, default 30)', async () => {
  const settingsSrc = await readFile(new URL('../src/SettingsView.tsx', import.meta.url), 'utf8');

  assert.match(settingsSrc, /Check-In Opens Before Start \(mins\)/);
  assert.match(settingsSrc, /data-testid="arrival-window-before-input"/);
  assert.match(settingsSrc, /Stay Open After Start \(mins\)/);
  assert.match(settingsSrc, /data-testid="arrival-window-after-input"/);
  assert.match(settingsSrc, /useState\(30\)/);
});

test('ArrivalClientView shows too-early modal on early check-in and places Reschedule & Cancel under Check-In with warning modals', async () => {
  const clientSrc = await readFile(new URL('../src/ArrivalClientView.tsx', import.meta.url), 'utf8');

  // Check-in button triggers too-early modal without a bypass
  assert.match(clientSrc, /data-testid="arrival-too-early-modal"/);
  assert.match(clientSrc, /Check-In Not Open Yet/);
  assert.match(clientSrc, /earliest check-in time is/);

  // Reschedule & Cancel buttons with exact labels and confirmation warning modals
  assert.match(clientSrc, /<span>Reschedule<\/span>/);
  assert.match(clientSrc, /<span>Cancel<\/span>/);
  assert.match(clientSrc, /data-testid="arrival-reschedule-warning-modal"/);
  assert.match(clientSrc, /Are you sure you want to reschedule your booking\?/);
  assert.match(clientSrc, /data-testid="arrival-reschedule-warning-confirm"/);
  assert.match(clientSrc, /data-testid="arrival-cancel-warning-modal"/);
  assert.match(clientSrc, /Are you sure you want to cancel your booking\?/);
  assert.match(clientSrc, /data-testid="arrival-cancel-confirm"/);

  // Ordering inside Stage 1: Check-In -> Reschedule & Cancel -> Parking Instructions
  const stage1Start = clientSrc.indexOf('{showStage1PreArrival && (');
  const stage1End = clientSrc.indexOf('{showWindowClosedCard && (');
  assert.ok(stage1Start > 0 && stage1End > stage1Start);
  const stage1Slice = clientSrc.slice(stage1Start, stage1End);

  const checkinIdx = stage1Slice.indexOf('data-testid="arrival-checkin-button"');
  const rescheduleIdx = stage1Slice.indexOf('data-testid="arrival-reschedule-toggle"');
  const cancelIdx = stage1Slice.indexOf('data-testid="arrival-cancel-toggle"');
  const parkingIdx = stage1Slice.indexOf('data-testid="arrival-parking-card"');

  assert.ok(
    checkinIdx > 0 && rescheduleIdx > checkinIdx && cancelIdx > rescheduleIdx && parkingIdx > cancelIdx,
    'Expected Reschedule and Cancel buttons immediately below Check-In and above Parking Instructions',
  );
});
