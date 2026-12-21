import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const settingsSource = await readFile(new URL('../src/SettingsView.tsx', import.meta.url), 'utf8');
const apiSource = await readFile(new URL('../src/api.ts', import.meta.url), 'utf8');

test('Settings exposes a persisted default-off routine deployment pre-authorisation', () => {
  assert.match(settingsSource, /useState\(false\).*routineCodeDeploymentPreAuthorised|routineCodeDeploymentPreAuthorised.*useState\(false\)/s);
  assert.match(settingsSource, /updateSettings\(\{ routineCodeDeploymentPreAuthorised: nextValue \}\)/);
  assert.match(settingsSource, /Failed checks,[\s\S]*protected workflows,[\s\S]*infrastructure, runtime or credential changes/);
  assert.match(apiSource, /routineCodeDeploymentPreAuthorised\?: boolean/);
});
