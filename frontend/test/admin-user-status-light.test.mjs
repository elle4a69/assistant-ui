import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const appSource = await readFile(
  new URL('../src/App.tsx', import.meta.url),
  'utf8',
);
const apiSource = await readFile(
  new URL('../src/api.ts', import.meta.url),
  'utf8',
);
const settingsSource = await readFile(
  new URL('../src/SettingsView.tsx', import.meta.url),
  'utf8',
);

test('App.tsx renders Admin-only Red/Green User Online indicator light and running log popover', () => {
  assert.match(appSource, /getUserAppSettings/);
  assert.match(appSource, /data-testid="admin-user-status-light"/);
  assert.match(appSource, /data-testid="admin-user-session-log-popover"/);

  // Green when userOnline === true, red when offline
  assert.match(appSource, /bg-emerald-400 shadow-\[0_0_8px_rgba\(52,211,153,0\.8\)\]/);
  assert.match(appSource, /bg-rose-500 shadow-\[0_0_8px_rgba\(244,63,94,0\.7\)\]/);

  // Event pills for login/logout/online/offline and scrollable log
  assert.match(appSource, /Logged In/);
  assert.match(appSource, /Logged Out/);
  assert.match(appSource, /max-h-72 overflow-y-auto/);
  assert.match(appSource, /Australia\/Hobart/);

  // Polls only when visible and closes on outside click or Escape
  assert.match(appSource, /document\.visibilityState === 'visible'/);
  assert.match(appSource, /event\.key === 'Escape'/);
});

test('api.ts and SettingsView.tsx support session event badges and 50-entry history', () => {
  assert.match(apiSource, /export type UserSessionEventType = 'login' \| 'logout' \| 'online' \| 'offline'/);
  assert.match(apiSource, /lastUserLogoutAt\?: string \| null/);
  assert.match(apiSource, /\.slice\(0, 50\)/);
  assert.match(settingsSource, /Logged Out/);
  assert.match(settingsSource, /Logged In/);
});
